"""Optional search API adapter (Brave Search API / Google Custom Search JSON API)."""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

import httpx

from app.adapters.base import LeadSourceAdapter, RawLead
from app.config import Settings, get_settings
from app.services.normalization import normalize_email, split_website_and_social

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24})\b")

# Directory domains we ignore when treating search results as brand websites.
_DIRECTORY_SKIP = {
    "yelp.com",
    "yellowpages.com",
    "yell.com",
    "tripadvisor.com",
    "tripadvisor.co.uk",
    "bbb.org",
    "angieslist.com",
    "angi.com",
    "thumbtack.com",
    "healthgrades.com",
    "zocdoc.com",
    "wikipedia.org",
    "mapquest.com",
    "foursquare.com",
    "glassdoor.com",
    "indeed.com",
    "zoominfo.com",
    "apollo.io",
    "rocketreach.co",
    "crunchbase.com",
    "bloomberg.com",
    "dnb.com",
    "chamberofcommerce.com",
    "manta.com",
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "twitter.com",
    "x.com",
    "tiktok.com",
    "youtube.com",
    "reddit.com",
    "google.com",
    "bing.com",
}


def _extract_business_name_from_title(title: str) -> str:
    clean = re.split(r"\s*[|\-–—:]\s*", (title or "").strip(), maxsplit=1)[0].strip()
    return clean[:120] if clean else (title or "").strip()[:120]


def _host_is_directory(url: str) -> bool:
    try:
        from urllib.parse import urlparse

        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        return any(host == d or host.endswith(f".{d}") for d in _DIRECTORY_SKIP)
    except Exception:
        return True


class SearchAPIAdapter(LeadSourceAdapter):
    """Plug-in adapter for documented free-tier search APIs (Brave / Google CSE)."""

    name = "search_api"

    def __init__(
        self,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        search_engine_id: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.provider = (provider or cfg.search_api_provider or "none").strip().lower()
        self.api_key = (api_key if api_key is not None else cfg.search_api_key).strip()
        self.search_engine_id = (
            search_engine_id if search_engine_id is not None else cfg.search_engine_id
        ).strip()
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        if self.provider == "brave":
            return bool(self.api_key)
        if self.provider == "google_cse":
            return bool(self.api_key and self.search_engine_id)
        return False

    async def _search_raw(self, query: str, *, count: int = 10) -> list[dict[str, str]]:
        if not self.is_configured:
            return []
        safe_count = max(1, min(count, 20))
        results: list[dict[str, str]] = []

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            if self.provider == "brave":
                resp = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    params={"q": query, "count": safe_count},
                    headers={
                        "X-Subscription-Token": self.api_key,
                        "Accept": "application/json",
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                for item in (data.get("web") or {}).get("results") or []:
                    results.append(
                        {
                            "title": str(item.get("title") or ""),
                            "url": str(item.get("url") or ""),
                            "snippet": str(item.get("description") or ""),
                        }
                    )
            elif self.provider == "google_cse":
                resp = await client.get(
                    "https://www.googleapis.com/customsearch/v1",
                    params={
                        "key": self.api_key,
                        "cx": self.search_engine_id,
                        "q": query,
                        "num": min(safe_count, 10),
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                for item in data.get("items") or []:
                    results.append(
                        {
                            "title": str(item.get("title") or ""),
                            "url": str(item.get("link") or ""),
                            "snippet": str(item.get("snippet") or ""),
                        }
                    )
        return results

    async def discover(
        self,
        *,
        city: str,
        country_code: str,
        timezone: str,
        niche_key: str,
        bbox: tuple[float, float, float, float] | None = None,
        limit: int = 20,
    ) -> list[RawLead]:
        if not self.is_configured:
            logger.info(
                "SearchAPIAdapter skipped (provider=%s, configured=False).",
                self.provider,
            )
            return []

        niche_term = niche_key.replace("_", " ")
        query = f"{niche_term} {city} website"
        items = await self._search_raw(query, count=min(limit, 10))
        leads: list[RawLead] = []

        for item in items:
            url = item.get("url", "").strip()
            title = item.get("title", "").strip()
            snippet = item.get("snippet", "").strip()
            if not url or not title or _host_is_directory(url):
                continue

            website_url, _root, social_url = split_website_and_social(url)
            if not website_url:
                continue

            name = _extract_business_name_from_title(title)
            if len(name) < 2:
                continue

            email_matches = _EMAIL_RE.findall(snippet)
            email = normalize_email(email_matches[0]) if email_matches else None
            ref = hashlib.sha256(website_url.encode("utf-8")).hexdigest()[:16]

            leads.append(
                RawLead(
                    source=f"search_{self.provider}",
                    source_ref=ref,
                    business_name=name,
                    niche_key=niche_key,
                    city=city,
                    country_code=country_code.upper(),
                    timezone=timezone,
                    website_url=website_url,
                    social_url=social_url,
                    email=email,
                    metadata={"search_snippet": snippet[:300]},
                )
            )
            if len(leads) >= limit:
                break

        return leads

    async def find_public_emails_for_business(
        self, business_name: str, city: str
    ) -> tuple[list[str], str | None]:
        """Lookup public contact emails and website URL for a no-website business."""
        if not self.is_configured:
            return [], None

        query = f"{business_name} {city} contact email"
        try:
            items = await self._search_raw(query, count=8)
        except Exception as exc:
            logger.info("Search API enrichment skipped for %s: %s", business_name, exc)
            return [], None

        emails: list[str] = []
        discovered_site: str | None = None
        for item in items:
            snippet = item.get("snippet") or ""
            url = item.get("url") or ""
            for match in _EMAIL_RE.findall(snippet):
                clean = normalize_email(match)
                if clean and clean not in emails:
                    emails.append(clean)
            if discovered_site is None and url and not _host_is_directory(url):
                site, _root, _soc = split_website_and_social(url)
                if site:
                    discovered_site = site
        return emails, discovered_site

    async def find_business_website(
        self, business_name: str, city: str
    ) -> tuple[str | None, str | None]:
        """Search specifically for a business's official website URL."""
        if not self.is_configured:
            return None, None

        query = f"{business_name} {city} official website"
        try:
            items = await self._search_raw(query, count=6)
        except Exception as exc:
            logger.info("Search API website lookup skipped for %s: %s", business_name, exc)
            return None, None

        from app.services.normalization import normalize_business_name

        norm_target = normalize_business_name(business_name)
        stop = {"the", "and", "of", "in", "at", "for", "inc", "llc", "ltd", "pc", "clinic", "studio", "center", "centre", "group"}
        target_tokens = {t for t in norm_target.split() if len(t) >= 3 and t not in stop}

        for item in items:
            url = (item.get("url") or "").strip()
            title = (item.get("title") or "").strip()
            if not url or _host_is_directory(url):
                continue
            site, root, _soc = split_website_and_social(url)
            if not site or not root:
                continue
            # Match hostname or title tokens against the business name
            root_base = root.split(".", 1)[0].replace("-", "").replace("_", "")
            norm_title = normalize_business_name(title)
            if target_tokens and any(tok in root_base for tok in target_tokens if len(tok) >= 4):
                return site, root
            title_tokens = {t for t in norm_title.split() if len(t) >= 3 and t not in stop}
            if target_tokens and len(target_tokens & title_tokens) >= min(2, len(target_tokens)):
                return site, root
        return None, None
