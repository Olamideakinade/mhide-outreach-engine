"""OpenStreetMap Nominatim adapter (free, worldwide, fast fallback to Overpass)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from app.adapters.base import LeadSourceAdapter, RawLead
from app.config import get_settings
from app.services.normalization import normalize_email, split_website_and_social

logger = logging.getLogger(__name__)

NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"

# Clean search terms per curated niche (also avoids generic unnamed POI hits).
NICHE_SEARCH_TERMS: dict[str, tuple[str, ...]] = {
    "dentist": ("dentist", "dental"),
    "med_spa": ("med spa", "beauty salon", "day spa"),
    "law_firm": ("law firm", "attorney", "solicitor"),
    "accountant": ("accountant", "accounting", "tax advisor"),
    "roofer_contractor": ("roofing", "contractor"),
    "plumber": ("plumber", "plumbing"),
    "hvac": ("hvac", "air conditioning", "heating"),
    "real_estate": ("real estate", "estate agent"),
    "boutique_hotel": ("hotel", "boutique hotel"),
    "salon_spa": ("hair salon", "day spa"),
    "interior_design": ("interior design", "architect"),
    "clinic": ("clinic", "physiotherapy", "chiropractor"),
    "restaurant": ("restaurant",),
    "gym_fitness": ("fitness", "pilates", "gym"),
}

# Skip overly generic POI names that aren't real brand names.
_GENERIC_NAMES = {
    "dentist",
    "dental",
    "hotel",
    "restaurant",
    "salon",
    "spa",
    "clinic",
    "lawyer",
    "attorney",
    "plumber",
    "gym",
    "fitness",
    "real estate",
    "accountant",
}


def _format_nominatim_address(addr: dict[str, Any]) -> str | None:
    street = " ".join(
        str(p).strip()
        for p in (addr.get("house_number"), addr.get("road"))
        if p
    )
    city = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("suburb")
    parts = [
        street,
        str(city).strip() if city else "",
        str(addr.get("state") or "").strip(),
        str(addr.get("postcode") or "").strip(),
    ]
    joined = ", ".join(p for p in parts if p)
    return joined or None


def parse_nominatim_items(
    items: list[dict[str, Any]],
    *,
    niche_key: str,
    city: str,
    country_code: str,
    timezone: str,
    limit: int = 50,
) -> list[RawLead]:
    """Convert Nominatim JSONv2 search items into RawLead objects."""
    leads: list[RawLead] = []
    seen_refs: set[str] = set()

    for item in items:
        if len(leads) >= limit:
            break
        name = str(item.get("name") or "").strip()
        if not name or name.lower() in _GENERIC_NAMES:
            continue

        osm_type = str(item.get("osm_type") or "node")
        osm_id = item.get("osm_id")
        if osm_id is None:
            continue
        source_ref = f"{osm_type}/{osm_id}"
        if source_ref in seen_refs:
            continue
        seen_refs.add(source_ref)

        extratags = item.get("extratags") or {}
        address_dict = item.get("address") or {}

        # Filter closed / disused POIs and country mismatches
        if any(
            str(extratags.get(k) or "").strip().lower() in ("yes", "true", "1")
            for k in ("disused", "abandoned", "demolished", "closed")
        ) or extratags.get("end_date"):
            continue
        if str(extratags.get("opening_hours") or "").strip().lower() in ("closed", "off"):
            continue
        item_cc = str(address_dict.get("country_code") or "").strip().upper()
        if item_cc and len(item_cc) == 2 and country_code and item_cc != country_code.strip().upper():
            continue
        item_type = str(item.get("type") or "").strip().lower()
        if item_type in ("school", "university", "college", "hospital", "police", "townhall", "courthouse", "library"):
            continue

        raw_website = (
            extratags.get("website")
            or extratags.get("contact:website")
            or extratags.get("url")
            or extratags.get("brand:website")
        )
        raw_social = (
            extratags.get("contact:instagram")
            or extratags.get("instagram")
            or extratags.get("contact:facebook")
            or extratags.get("facebook")
        )
        website_url, _root, social_url = split_website_and_social(raw_website, raw_social)

        raw_email = (
            extratags.get("email")
            or extratags.get("contact:email")
            or extratags.get("operator:email")
        )
        email = normalize_email(raw_email)

        phone = (
            extratags.get("phone")
            or extratags.get("contact:phone")
            or extratags.get("telephone")
            or None
        )
        region = address_dict.get("state") or address_dict.get("county") or None

        metadata: dict[str, Any] = {
            "osm_type": osm_type,
            "osm_id": osm_id,
            "category": item.get("category"),
            "type": item.get("type"),
            "has_brand_tag": bool(extratags.get("brand") or extratags.get("brand:wikidata")),
            "has_brand_wikidata": bool(extratags.get("brand:wikidata")),
        }
        if item.get("lat") and item.get("lon"):
            metadata["lat"] = item["lat"]
            metadata["lon"] = item["lon"]
        if extratags.get("opening_hours"):
            metadata["opening_hours"] = extratags["opening_hours"]

        leads.append(
            RawLead(
                source="nominatim",
                source_ref=source_ref,
                business_name=name,
                niche_key=niche_key,
                city=city,
                country_code=country_code.upper(),
                timezone=timezone,
                region=str(region) if region else None,
                address=_format_nominatim_address(address_dict),
                phone=str(phone).strip() if phone else None,
                website_url=website_url,
                social_url=social_url,
                email=email,
                metadata=metadata,
            )
        )

    return leads


class NominatimAdapter(LeadSourceAdapter):
    """Polite OpenStreetMap Nominatim adapter (1 req/sec fair use + disk cache)."""

    name = "nominatim"

    def __init__(
        self,
        *,
        endpoint: str = NOMINATIM_SEARCH_URL,
        user_agent: str | None = None,
        cache_dir: Path | None = None,
        cache_ttl_seconds: int = 86400,
        timeout_seconds: float = 20.0,
        min_request_interval_seconds: float = 1.1,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cfg = get_settings()
        self.endpoint = endpoint
        self.user_agent = user_agent or cfg.overpass_user_agent
        self.cache_dir = cache_dir if cache_dir is not None else Path("data/cache/nominatim")
        self.cache_ttl_seconds = cache_ttl_seconds
        self.timeout_seconds = timeout_seconds
        self.min_request_interval_seconds = min_request_interval_seconds
        self._transport = transport

    def _cache_path(self, key: str) -> Path:
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, key: str) -> list[dict[str, Any]] | None:
        path = self._cache_path(key)
        if not path.exists():
            return None
        if time.time() - path.stat().st_mtime > self.cache_ttl_seconds:
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else None
        except (OSError, json.JSONDecodeError):
            return None

    def _write_cache(self, key: str, items: list[dict[str, Any]]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_path(key).write_text(json.dumps(items), encoding="utf-8")
        except OSError as exc:
            logger.warning("Could not write Nominatim cache: %s", exc)

    async def discover(
        self,
        *,
        city: str,
        country_code: str,
        timezone: str,
        niche_key: str,
        bbox: tuple[float, float, float, float] | None = None,
        limit: int = 50,
        use_cache: bool = True,
    ) -> list[RawLead]:
        if bbox is None:
            raise ValueError(f"Nominatim discovery requires a bounding box for '{city}'.")

        south, west, north, east = bbox
        # Nominatim expects viewbox = left,top,right,bottom (west,north,east,south)
        viewbox = f"{west},{north},{east},{south}"
        terms = NICHE_SEARCH_TERMS.get(niche_key, (niche_key.replace("_", " "),))
        per_term_limit = max(10, min(int(limit), 50))

        headers = {"User-Agent": self.user_agent, "Accept": "application/json"}
        collected: list[dict[str, Any]] = []
        made_http_call = False

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            headers=headers,
            transport=self._transport,
        ) as client:
            for term in terms:
                cache_key = f"{viewbox}|{term}|{per_term_limit}"
                items = self._read_cache(cache_key) if use_cache else None
                if items is None:
                    if made_http_call and self.min_request_interval_seconds > 0:
                        await asyncio.sleep(self.min_request_interval_seconds)
                    resp: httpx.Response | None = None
                    max_attempts = 1 if self._transport is not None else 2
                    for attempt in range(max_attempts):
                        try:
                            resp = await client.get(
                                self.endpoint,
                                params={
                                    "q": term,
                                    "format": "jsonv2",
                                    "extratags": 1,
                                    "addressdetails": 1,
                                    "viewbox": viewbox,
                                    "bounded": 1,
                                    "limit": per_term_limit,
                                },
                            )
                            made_http_call = True
                            if resp.status_code in (429, 502, 503, 504) and attempt + 1 < max_attempts:
                                await asyncio.sleep(0.8)
                                continue
                            resp.raise_for_status()
                            break
                        except (httpx.TransportError, httpx.TimeoutException):
                            made_http_call = True
                            if attempt + 1 < max_attempts:
                                await asyncio.sleep(0.6)
                                continue
                            raise
                    data = resp.json() if resp is not None else []
                    items = data if isinstance(data, list) else []
                    if use_cache:
                        self._write_cache(cache_key, items)
                collected.extend(items)
                if len(collected) >= limit * 2:
                    break

        return parse_nominatim_items(
            collected,
            niche_key=niche_key,
            city=city,
            country_code=country_code,
            timezone=timezone,
            limit=limit,
        )
