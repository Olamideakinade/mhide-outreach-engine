"""OpenStreetMap Overpass API lead discovery adapter with mirror failover and caching."""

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
from app.presets import get_niche_preset
from app.services.normalization import normalize_email, split_website_and_social

logger = logging.getLogger(__name__)

DEFAULT_OVERPASS_MIRRORS: tuple[str, ...] = (
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://z.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


def build_overpass_query(
    *,
    bbox: tuple[float, float, float, float],
    osm_tags: tuple[tuple[str, str], ...],
    limit: int = 50,
    timeout_seconds: int = 25,
    prefer_contactable: bool = True,
) -> str:
    """Build an Overpass QL query returning named POIs within a bounding box.

    When prefer_contactable=True, queries businesses with a website or email tag
    first so scans yield higher-signal, auditable prospects.
    """
    south, west, north, east = bbox
    bbox_str = f"{south},{west},{north},{east}"
    safe_limit = max(1, min(int(limit), 500))
    query_limit = min(safe_limit * 2, 500)

    selectors: list[str] = []
    if prefer_contactable:
        for key, value in osm_tags:
            selectors.append(f'  nwr["{key}"="{value}"]["name"]["website"]({bbox_str});')
            selectors.append(f'  nwr["{key}"="{value}"]["name"]["contact:website"]({bbox_str});')
            selectors.append(f'  nwr["{key}"="{value}"]["name"]["email"]({bbox_str});')
            selectors.append(f'  nwr["{key}"="{value}"]["name"]["contact:email"]({bbox_str});')
    else:
        for key, value in osm_tags:
            selectors.append(f'  nwr["{key}"="{value}"]["name"]({bbox_str});')

    body = "\n".join(selectors)
    return (
        f"[out:json][timeout:{timeout_seconds}];\n"
        "(\n"
        f"{body}\n"
        ");\n"
        f"out center tags {query_limit};"
    )


def _format_address(tags: dict[str, str]) -> str | None:
    street_parts = [tags.get("addr:housenumber", "").strip(), tags.get("addr:street", "").strip()]
    street = " ".join(p for p in street_parts if p)
    locality = ", ".join(
        p
        for p in (
            tags.get("addr:city", "").strip(),
            tags.get("addr:state", "").strip(),
            tags.get("addr:postcode", "").strip(),
        )
        if p
    )
    combined = ", ".join(p for p in (street, locality) if p)
    return combined or None


def _extract_social_raw(tags: dict[str, str]) -> str | None:
    for key in ("contact:instagram", "instagram", "contact:facebook", "facebook"):
        val = tags.get(key)
        if not val:
            continue
        cleaned = val.strip()
        if not cleaned:
            continue
        if cleaned.startswith(("http://", "https://")):
            return cleaned
        if "instagram" in key:
            handle = cleaned.lstrip("@").strip("/")
            return f"https://instagram.com/{handle}"
        if "facebook" in key:
            handle = cleaned.lstrip("@").strip("/")
            return f"https://facebook.com/{handle}"
    return None


_LIFECYCLE_PREFIXES = (
    "disused:",
    "abandoned:",
    "demolished:",
    "removed:",
    "razed:",
    "was:",
    "construction:",
    "proposed:",
)

_NON_PROSPECT_AMENITIES = {
    "school",
    "university",
    "college",
    "kindergarten",
    "hospital",
    "police",
    "fire_station",
    "townhall",
    "courthouse",
    "library",
    "place_of_worship",
    "prison",
    "embassy",
    "post_office",
}


def _is_closed_or_unsuitable_osm_poi(tags: dict[str, str]) -> bool:
    """Return True if OSM tags indicate a closed, abandoned, or public/government facility."""
    for k, v in tags.items():
        kl = str(k).lower()
        vl = str(v).strip().lower()
        if kl.startswith(_LIFECYCLE_PREFIXES) and vl not in ("no", "false", "0"):
            return True
        if kl in ("disused", "abandoned", "demolished", "closed", "ruins") and vl in (
            "yes",
            "true",
            "1",
        ):
            return True
    if tags.get("end_date"):
        return True
    oh = str(tags.get("opening_hours") or "").strip().lower()
    if oh in ("closed", "off", "permanently closed"):
        return True
    op_type = str(tags.get("operator:type") or "").strip().lower()
    if op_type in ("public", "government", "municipal", "military"):
        return True
    amenity = str(tags.get("amenity") or "").strip().lower()
    if amenity in _NON_PROSPECT_AMENITIES:
        return True
    return False


def parse_overpass_elements(
    elements: list[dict[str, Any]],
    *,
    niche_key: str,
    city: str,
    country_code: str,
    timezone: str,
    limit: int = 50,
) -> list[RawLead]:
    """Convert raw Overpass JSON elements into normalized RawLead objects."""
    leads: list[RawLead] = []
    for el in elements:
        if len(leads) >= limit:
            break
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name:
            continue
        if _is_closed_or_unsuitable_osm_poi(tags):
            continue

        addr_cc = str(tags.get("addr:country") or "").strip().upper()
        if addr_cc and len(addr_cc) == 2 and country_code and addr_cc != country_code.strip().upper():
            continue

        osm_type = str(el.get("type") or "node")
        osm_id = el.get("id")
        if osm_id is None:
            continue

        raw_website = (
            tags.get("website")
            or tags.get("contact:website")
            or tags.get("url")
            or tags.get("brand:website")
        )
        raw_social = _extract_social_raw(tags)
        website_url, _root_domain, social_url = split_website_and_social(raw_website, raw_social)

        raw_email = tags.get("email") or tags.get("contact:email") or tags.get("operator:email")
        email = normalize_email(raw_email)

        phone = (
            tags.get("phone")
            or tags.get("contact:phone")
            or tags.get("telephone")
            or None
        )
        region = tags.get("addr:state") or tags.get("addr:province") or None

        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")

        metadata: dict[str, Any] = {
            "osm_type": osm_type,
            "osm_id": osm_id,
            "has_brand_tag": bool(tags.get("brand") or tags.get("brand:wikidata")),
            "has_brand_wikidata": bool(tags.get("brand:wikidata")),
        }
        for meta_key in (
            "opening_hours",
            "cuisine",
            "description",
            "brand",
            "operator",
            "wheelchair",
            "whatsapp",
            "contact:whatsapp",
        ):
            if tags.get(meta_key):
                metadata[meta_key] = tags[meta_key]
        if lat is not None and lon is not None:
            metadata["lat"] = lat
            metadata["lon"] = lon

        leads.append(
            RawLead(
                source="overpass",
                source_ref=f"{osm_type}/{osm_id}",
                business_name=name,
                niche_key=niche_key,
                city=city,
                country_code=country_code.upper(),
                timezone=timezone,
                region=region,
                address=_format_address(tags),
                phone=phone.strip() if isinstance(phone, str) and phone.strip() else None,
                website_url=website_url,
                social_url=social_url,
                email=email,
                metadata=metadata,
            )
        )

    return leads


class OverpassAdapter(LeadSourceAdapter):
    """Free worldwide lead discovery using OpenStreetMap Overpass API."""

    name = "overpass"

    def __init__(
        self,
        *,
        mirrors: tuple[str, ...] = DEFAULT_OVERPASS_MIRRORS,
        user_agent: str | None = None,
        cache_dir: Path | None = None,
        cache_ttl_seconds: int = 86400,
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        cfg = get_settings()
        self.mirrors = mirrors
        self.user_agent = user_agent or cfg.overpass_user_agent
        self.cache_dir = cache_dir if cache_dir is not None else Path("data/cache/overpass")
        self.cache_ttl_seconds = cache_ttl_seconds
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def _cache_path(self, query: str) -> Path:
        digest = hashlib.sha256(query.encode("utf-8")).hexdigest()[:24]
        return self.cache_dir / f"{digest}.json"

    def _read_cache(self, query: str) -> list[dict[str, Any]] | None:
        path = self._cache_path(query)
        if not path.exists():
            return None
        age = time.time() - path.stat().st_mtime
        if age > self.cache_ttl_seconds:
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            elements = payload.get("elements")
            if isinstance(elements, list):
                return elements
        except (OSError, json.JSONDecodeError):
            return None
        return None

    def _write_cache(self, query: str, payload: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._cache_path(query).write_text(
                json.dumps(payload), encoding="utf-8"
            )
        except OSError as exc:
            logger.warning("Could not write Overpass cache: %s", exc)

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
            raise ValueError(
                f"Overpass discovery requires a bounding box for city '{city}'."
            )
        niche = get_niche_preset(niche_key)
        if niche is None:
            raise ValueError(f"Unknown niche preset key: '{niche_key}'.")

        query = build_overpass_query(
            bbox=bbox, osm_tags=niche.osm_tags, limit=limit, prefer_contactable=True
        )
        elements: list[dict[str, Any]] | None = self._read_cache(query) if use_cache else None

        if elements is None:
            payload = await self._fetch_with_failover(query)
            elements = payload.get("elements") or []
            if use_cache:
                self._write_cache(query, payload)

        # If fewer than half requested had website/email tags, widen to all named POIs
        if len(elements) < max(5, limit // 2):
            broad_query = build_overpass_query(
                bbox=bbox, osm_tags=niche.osm_tags, limit=limit, prefer_contactable=False
            )
            broad_elements = self._read_cache(broad_query) if use_cache else None
            if broad_elements is None:
                try:
                    broad_payload = await self._fetch_with_failover(broad_query)
                    broad_elements = broad_payload.get("elements") or []
                    if use_cache:
                        self._write_cache(broad_query, broad_payload)
                except RuntimeError:
                    broad_elements = []
            seen_ids = {(e.get("type"), e.get("id")) for e in elements}
            for el in broad_elements:
                key = (el.get("type"), el.get("id"))
                if key not in seen_ids:
                    elements.append(el)
                    seen_ids.add(key)

        return parse_overpass_elements(
            elements,
            niche_key=niche_key,
            city=city,
            country_code=country_code,
            timezone=timezone,
            limit=limit,
        )

    async def _fetch_with_failover(self, query: str) -> dict[str, Any]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "application/json",
        }
        errors: list[str] = []

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds,
            headers=headers,
            transport=self._transport,
        ) as client:
            for mirror in self.mirrors:
                max_attempts = 1 if self._transport is not None else 2
                for attempt in range(max_attempts):
                    try:
                        response = await client.post(mirror, data={"data": query})
                        if response.status_code in (429, 500, 502, 503, 504):
                            if attempt + 1 < max_attempts and response.status_code in (502, 503, 504):
                                await asyncio.sleep(0.35)
                                continue
                            errors.append(f"{mirror}: HTTP {response.status_code}")
                            break
                        response.raise_for_status()
                        data = response.json()
                        if not isinstance(data, dict) or "elements" not in data:
                            errors.append(f"{mirror}: unexpected JSON payload")
                            break
                        return data
                    except (httpx.TransportError, httpx.TimeoutException) as exc:
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.35)
                            continue
                        errors.append(f"{mirror}: {exc}")
                        break
                    except (httpx.HTTPError, ValueError) as exc:
                        errors.append(f"{mirror}: {exc}")
                        break

        raise RuntimeError(
            "All Overpass mirrors failed. Details: " + "; ".join(errors)
        )
