"""Optional search API adapter (Brave Search API / Google Custom Search JSON API)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.adapters.base import LeadSourceAdapter, RawLead
from app.config import Settings, get_settings
from app.services.normalization import (
    normalize_business_name,
    normalize_email,
    split_website_and_social,
)

logger = logging.getLogger(__name__)

_SEARCH_QUOTA_COOL_UNTIL: float = 0.0
_SEARCH_CACHE: dict[tuple[str, str, int], tuple[float, list[dict[str, str]]]] = {}
_SEARCH_CACHE_TTL_SECONDS: float = 7200.0
_LAST_PROVIDER_STATUS: dict[str, dict[str, Any]] = {}


def get_search_provider_health() -> dict[str, Any]:
    """Return honest live search-provider status (never hiding quota exhaustion)."""
    now = time.time()
    cool_remaining = max(0, int(_SEARCH_QUOTA_COOL_UNTIL - now))
    return {
        "quota_cooldown_seconds": cool_remaining,
        "quota_exhausted": cool_remaining > 0,
        "providers": dict(_LAST_PROVIDER_STATUS),
    }

_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24})\b")
_PHONE_SNIPPET_RE = re.compile(r"(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?)\d{3,4}[\s.-]?\d{3,4}")

# Native-language niche search terms so global non-English markets yield rich local businesses
_COUNTRY_LANG_MAP: dict[str, str] = {
    "DE": "de", "AT": "de", "CH": "de",
    "ES": "es", "MX": "es", "CO": "es", "CL": "es", "AR": "es",
    "FR": "fr", "BE": "fr",
    "IT": "it",
    "BR": "pt", "PT": "pt",
    "CN": "zh", "TW": "zh", "HK": "zh",
    "JP": "ja",
    "KR": "ko",
    "NL": "nl",
    "TR": "tr",
    "PL": "pl",
}

_LOCALIZED_NICHE_TERMS: dict[str, dict[str, str]] = {
    "de": {"dentist": "Zahnarzt", "med_spa": "Kosmetikstudio", "law_firm": "Rechtsanwalt", "accountant": "Steuerberater", "roofer_contractor": "Dachdecker", "plumber": "Klempner", "salon_spa": "Friseur", "interior_design": "Innenarchitekt", "boutique_hotel": "Boutique Hotel", "restaurant": "Restaurant", "gym_fitness": "Fitnessstudio"},
    "es": {"dentist": "clínica dental", "med_spa": "clínica estética", "law_firm": "abogados", "accountant": "contabilidad", "roofer_contractor": "reformas construcción", "plumber": "fontanero", "salon_spa": "peluquería spa", "interior_design": "diseño de interiores", "boutique_hotel": "hotel boutique", "restaurant": "restaurante", "gym_fitness": "gimnasio pilates"},
    "fr": {"dentist": "cabinet dentaire", "med_spa": "institut esthétique", "law_firm": "cabinet avocat", "accountant": "expert comptable", "salon_spa": "salon coiffure spa", "interior_design": "architecte intérieur", "boutique_hotel": "hôtel boutique", "restaurant": "restaurant"},
    "it": {"dentist": "studio dentistico", "med_spa": "centro estetico", "law_firm": "studio legale", "accountant": "commercialista", "salon_spa": "parrucchiere spa", "interior_design": "interior design", "boutique_hotel": "boutique hotel", "restaurant": "ristorante"},
    "pt": {"dentist": "clínica odontológica", "med_spa": "clínica estética", "law_firm": "escritório advocacia", "accountant": "contabilidade", "salon_spa": "salão de beleza", "interior_design": "design de interiores", "boutique_hotel": "hotel boutique", "restaurant": "restaurante"},
    "zh": {"dentist": "牙科诊所", "med_spa": "医美诊所", "law_firm": "律师事务所", "accountant": "会计师事务所", "interior_design": "室内设计公司", "boutique_hotel": "精品酒店", "restaurant": "餐厅", "gym_fitness": "健身房"},
    "ja": {"dentist": "歯科クリニック", "med_spa": "美容クリニック", "law_firm": "法律事務所", "interior_design": "インテリアデザイン", "boutique_hotel": "ブティックホテル"},
    "ko": {"dentist": "치과", "med_spa": "피부과 에스테틱", "law_firm": "법률사무소", "interior_design": "인테리어 디자인", "salon_spa": "미용실"},
    "nl": {"dentist": "tandarts", "med_spa": "schoonheidssalon", "law_firm": "advocatenkantoor", "accountant": "accountantskantoor", "interior_design": "interieurontwerper"},
    "tr": {"dentist": "diş kliniği", "med_spa": "estetik kliniği", "law_firm": "hukuk bürosu", "interior_design": "iç mimarlık"},
    "pl": {"dentist": "dentysta klinika", "med_spa": "klinika medycyny estetycznej", "law_firm": "kancelaria prawna", "interior_design": "projektowanie wnętrz"},
}

# Directory, booking marketplace, review, and aggregator domains never treated as a brand's own website.
_DIRECTORY_SKIP = {
    "yelp.com",
    "yellowpages.com",
    "yell.com",
    "tripadvisor.com",
    "tripadvisor.co.uk",
    "bbb.org",
    "angieslist.com",
    "angi.com",
    "homeadvisor.com",
    "thumbtack.com",
    "healthgrades.com",
    "zocdoc.com",
    "doctify.com",
    "vitals.com",
    "webmd.com",
    "practo.com",
    "vezeeta.com",
    "medarabia.com",
    "fresha.com",
    "treatwell.co.uk",
    "vagaro.com",
    "booksy.com",
    "styleseat.com",
    "mindbodyonline.com",
    "classpass.com",
    "groupon.com",
    "trustpilot.com",
    "checkatrade.com",
    "bark.com",
    "houzz.com",
    "birdeye.com",
    "nextdoor.com",
    "avvo.com",
    "justia.com",
    "findlaw.com",
    "martindale.com",
    "lawyers.com",
    "cylex.us.com",
    "cylex-uk.co.uk",
    "hotfrog.com",
    "kompass.com",
    "brownbook.net",
    "opentable.com",
    "resy.com",
    "ubereats.com",
    "doordash.com",
    "deliveroo.co.uk",
    "just-eat.co.uk",
    "grubhub.com",
    "booking.com",
    "expedia.com",
    "hotels.com",
    "agoda.com",
    "trivago.com",
    "airbnb.com",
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
    "gov.uk",
    "nhs.uk",
}

_MATCH_STOPWORDS = {
    "the", "and", "of", "in", "at", "for", "with", "inc", "llc", "ltd", "pc", "plc",
    "corp", "co", "company", "group", "services", "service", "solutions", "clinic",
    "clinics", "studio", "center", "centre", "dental", "dentist", "dentistry",
    "orthodontics", "medical", "health", "care", "family", "cosmetic", "spa",
    "medspa", "beauty", "salon", "hair", "nails", "nail", "barber", "fitness",
    "gym", "pilates", "yoga", "roofing", "roofer", "plumbing", "plumber", "hvac",
    "heating", "accounting", "accountant", "tax", "law", "legal", "attorney",
    "hotel", "boutique", "restaurant", "cafe", "interior", "design", "architects",
    "official", "website", "home", "contact", "book", "online", "best", "top",
}


def _extract_business_name_from_title(title: str) -> str:
    clean = re.split(r"\s*[|\-–—:]\s*", (title or "").strip(), maxsplit=1)[0].strip()
    return clean[:120] if clean else (title or "").strip()[:120]


def _host_is_directory(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower().removeprefix("www.")
        if not host:
            return True
        return any(host == d or host.endswith(f".{d}") for d in _DIRECTORY_SKIP)
    except Exception:
        return True


def _candidate_site_matches_business(
    business_name: str,
    city: str,
    title: str,
    root_domain: str,
    *,
    country_code: str = "",
) -> bool:
    """Verify that a search result URL/title genuinely belongs to `business_name`."""
    from app.services.scanner import (
        CORPORATE_CHAIN_DOMAINS,
        is_domain_country_compatible,
        is_listicle_or_directory_name,
    )

    if not root_domain:
        return False
    root_lower = root_domain.lower().removeprefix("www.")
    if root_lower in CORPORATE_CHAIN_DOMAINS or any(
        root_lower.endswith(f".{d}") for d in CORPORATE_CHAIN_DOMAINS
    ):
        return False
    if country_code and not is_domain_country_compatible(root_lower, country_code):
        return False
    if title and is_listicle_or_directory_name(title):
        return False

    norm_target = normalize_business_name(business_name)
    norm_city = normalize_business_name(city)
    city_tokens = set(norm_city.split()) if norm_city else set()

    all_target_tokens = [
        t for t in norm_target.split()
        if len(t) >= 3 and t not in {"the", "and", "of", "in", "at", "for", "inc", "llc", "ltd", "pc"}
    ]
    if not all_target_tokens:
        return False

    distinctive_tokens = [
        t for t in all_target_tokens
        if t not in _MATCH_STOPWORDS and t not in city_tokens
    ]

    root_label = re.sub(r"[^a-z0-9]", "", root_lower.split(".", 1)[0])
    norm_title = normalize_business_name(title)
    title_tokens = set(norm_title.split())

    # 1. Compact full brand name matches domain label directly (e.g. "austinsmilestudio" in domain)
    compact_target = "".join(all_target_tokens)
    if len(compact_target) >= 6 and compact_target in root_label:
        return True

    # 2. If the brand has distinctive non-generic tokens, at least one MUST appear in the domain or title
    if distinctive_tokens:
        domain_hit = any(tok in root_label for tok in distinctive_tokens if len(tok) >= 4)
        title_distinct_hits = sum(1 for tok in distinctive_tokens if tok in title_tokens)
        total_title_hits = sum(1 for tok in all_target_tokens if tok in title_tokens)
        if domain_hit and (not title_tokens or total_title_hits >= 1):
            return True
        if title_distinct_hits >= 1 and total_title_hits >= min(2, len(all_target_tokens)):
            # Also require domain label to share at least one brand token or acronym so random blog posts don't match
            acronym = "".join(t[0] for t in all_target_tokens if t)
            if any(tok in root_label for tok in all_target_tokens) or (
                len(acronym) >= 3 and acronym in root_label
            ):
                return True
        return False

    # 3. Purely generic/geographic brand name (e.g. "Austin Orthodontics"): require exact phrase in domain or title+domain
    return (
        all(tok in root_label for tok in all_target_tokens)
        or (norm_target in norm_title and sum(1 for tok in all_target_tokens if tok in root_label) >= min(2, len(all_target_tokens)))
    )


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
        if self.provider == "ddgs":
            return True
        return False

    async def search_with_status(
        self, query: str, *, count: int = 10
    ) -> tuple[list[dict[str, str]], str, str | None]:
        """Execute a search query returning (results, status, error_detail).

        Statuses: 'ok' | 'empty' | 'disabled' | 'quota_exhausted' | 'auth_error'
                  | 'rate_limited' | 'timeout' | 'error'
        """
        global _SEARCH_QUOTA_COOL_UNTIL
        clean_q = (query or "").strip()
        if not clean_q:
            return [], "empty", None
        if not self.is_configured:
            _LAST_PROVIDER_STATUS[self.provider or "none"] = {
                "status": "disabled",
                "detail": f"Search provider '{self.provider}' is not configured.",
                "updated_at": time.time(),
            }
            if self._transport is None:
                results = await self._ddgs_fallback(clean_q, safe_count)
                if results:
                    _SEARCH_CACHE[cache_key] = (time.time(), results)
                    return results, "ok", "ddgs_fallback"
            return [], "disabled", f"Search provider '{self.provider}' is not configured."

        safe_count = max(1, min(count, 20))
        cache_key = (self.provider, clean_q.lower(), safe_count)
        # Only use process cache on real network calls (never leak across mock transport tests)
        if self._transport is None:
            cached = _SEARCH_CACHE.get(cache_key)
            if cached and (time.time() - cached[0]) < _SEARCH_CACHE_TTL_SECONDS:
                res = cached[1]
                return res, ("ok" if res else "empty"), "cached"
            if time.time() < _SEARCH_QUOTA_COOL_UNTIL and self.provider != "ddgs":
                rem = int(_SEARCH_QUOTA_COOL_UNTIL - time.time())
                _LAST_PROVIDER_STATUS[self.provider] = {
                    "status": "quota_exhausted",
                    "detail": f"Quota cooldown active ({rem}s remaining).",
                    "updated_at": time.time(),
                }
                results = await self._ddgs_fallback(clean_q, safe_count)
                if results:
                    _SEARCH_CACHE[cache_key] = (time.time(), results)
                    return results, "ok", "ddgs_fallback"
                return [], "quota_exhausted", f"Quota cooldown active ({rem}s remaining)."

        results: list[dict[str, str]] = []
        max_attempts = 1 if self._transport is not None else 2
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            for attempt in range(max_attempts):
                try:
                    if self.provider == "brave":
                        resp = await client.get(
                            "https://api.search.brave.com/res/v1/web/search",
                            params={"q": clean_q, "count": safe_count},
                            headers={
                                "X-Subscription-Token": self.api_key,
                                "Accept": "application/json",
                            },
                        )
                        if resp.status_code == 401:
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "auth_error",
                                "detail": "HTTP 401 Unauthorized",
                                "updated_at": time.time(),
                            }
                            break
                        if resp.status_code in (402, 403):
                            if self._transport is None:
                                _SEARCH_QUOTA_COOL_UNTIL = time.time() + 6 * 3600
                                logger.warning(
                                    "Brave Search API quota exhausted (HTTP %s); pausing Search API calls for 6h and falling back to free DDGS.",
                                    resp.status_code,
                                )
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "quota_exhausted",
                                "detail": f"HTTP {resp.status_code}",
                                "updated_at": time.time(),
                            }
                            break
                        if resp.status_code == 429:
                            if attempt + 1 < max_attempts:
                                await asyncio.sleep(0.6 * (attempt + 1))
                                continue
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "rate_limited",
                                "detail": "HTTP 429",
                                "updated_at": time.time(),
                            }
                            return [], "rate_limited", "HTTP 429"
                        if resp.status_code in (500, 502, 503, 504):
                            if attempt + 1 < max_attempts:
                                await asyncio.sleep(0.5 * (attempt + 1))
                                continue
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "error",
                                "detail": f"HTTP {resp.status_code}",
                                "updated_at": time.time(),
                            }
                            return [], "error", f"HTTP {resp.status_code}"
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
                                "q": clean_q,
                                "num": min(safe_count, 10),
                            },
                        )
                        if resp.status_code == 401:
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "auth_error",
                                "detail": "HTTP 401 Unauthorized",
                                "updated_at": time.time(),
                            }
                            return [], "auth_error", "HTTP 401 Unauthorized"
                        if resp.status_code in (402, 403):
                            if self._transport is None:
                                _SEARCH_QUOTA_COOL_UNTIL = time.time() + 6 * 3600
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "quota_exhausted",
                                "detail": f"HTTP {resp.status_code}",
                                "updated_at": time.time(),
                            }
                            return [], "quota_exhausted", f"HTTP {resp.status_code}"
                        if resp.status_code == 429:
                            if attempt + 1 < max_attempts:
                                await asyncio.sleep(0.6 * (attempt + 1))
                                continue
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "rate_limited",
                                "detail": "HTTP 429",
                                "updated_at": time.time(),
                            }
                            return [], "rate_limited", "HTTP 429"
                        if resp.status_code in (500, 502, 503, 504):
                            if attempt + 1 < max_attempts:
                                await asyncio.sleep(0.5 * (attempt + 1))
                                continue
                            _LAST_PROVIDER_STATUS[self.provider] = {
                                "status": "error",
                                "detail": f"HTTP {resp.status_code}",
                                "updated_at": time.time(),
                            }
                            return [], "error", f"HTTP {resp.status_code}"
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
                    break
                except (httpx.TimeoutException, TimeoutError) as exc:
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(0.4)
                        continue
                    _LAST_PROVIDER_STATUS[self.provider] = {
                        "status": "timeout",
                        "detail": str(exc)[:120],
                        "updated_at": time.time(),
                    }
                    return [], "timeout", str(exc)[:120]
                except httpx.HTTPError as exc:
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(0.4)
                        continue
                    _LAST_PROVIDER_STATUS[self.provider] = {
                        "status": "error",
                        "detail": str(exc)[:120],
                        "updated_at": time.time(),
                    }
                    return [], "error", str(exc)[:120]

        if not results and self._transport is None:
            results = await self._ddgs_fallback(clean_q, safe_count)

        if self._transport is None:
            _SEARCH_CACHE[cache_key] = (time.time(), results)
        status = "ok" if results else "empty"
        _LAST_PROVIDER_STATUS[self.provider] = {
            "status": status,
            "detail": f"{len(results)} result(s)",
            "updated_at": time.time(),
        }
        return results, status, None

    async def _ddgs_fallback(self, query: str, max_results: int) -> list[dict[str, str]]:
        """Free zero-API-key metasearch fallback via ddgs."""
        out: list[dict[str, str]] = []
        try:
            from ddgs import DDGS

            raw_ddgs = await asyncio.to_thread(
                lambda: DDGS().text(query, max_results=max_results) or []
            )
            for item in raw_ddgs:
                u = str(item.get("href") or item.get("url") or "").strip()
                t = str(item.get("title") or "").strip()
                s = str(item.get("body") or item.get("description") or "").strip()
                if u and t:
                    out.append({"title": t, "url": u, "snippet": s})
        except Exception as exc:
            logger.debug("DDGS fallback failed in SearchAPIAdapter: %s", exc)
        return out

    async def _search_raw(self, query: str, *, count: int = 10) -> list[dict[str, str]]:
        results, _status, _err = await self.search_with_status(query, count=count)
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

        from app.services.places_enricher import (
            extract_rating_from_text,
            extract_review_pain_signals,
        )
        from app.services.scanner import (
            is_domain_country_compatible,
            is_generic_facility_name,
            is_listicle_or_directory_name,
        )

        niche_term = niche_key.replace("_", " ")
        cc = (country_code or "").strip().upper()
        lang_code = _COUNTRY_LANG_MAP.get(cc)
        local_term = (_LOCALIZED_NICHE_TERMS.get(lang_code or "") or {}).get(niche_key)

        # Multi-angle global pain-first search: native local-language query + independent contact/appointment pages + link-in-bio/social businesses
        queries: list[str] = []
        if local_term:
            queries.append(f"{local_term} {city} -yelp -tripadvisor".strip())
        queries.append(f'{niche_term} {city} ("contact" OR "appointment" OR "book") -yelp -tripadvisor -yellowpages'.strip())
        queries.append(f'{niche_term} {city} (site:linktr.ee OR "http://" OR "coming soon") -yelp'.strip())
        queries.append(f"{niche_term} {city} {cc}".strip())
        per_query = min(max(limit, 10), 20)
        raw_items: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        for q in queries:
            batch = await self._search_raw(q, count=per_query)
            for it in batch:
                u = (it.get("url") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    raw_items.append(it)
            if len(raw_items) >= limit * 2:
                break

        leads: list[RawLead] = []
        seen_roots: set[str] = set()

        for item in raw_items:
            url = item.get("url", "").strip()
            title = item.get("title", "").strip()
            snippet = item.get("snippet", "").strip()
            if not url or not title or _host_is_directory(url):
                continue
            if is_listicle_or_directory_name(title):
                continue

            website_url, root, social_url = split_website_and_social(url)
            dedupe_key = root or (social_url.lower() if social_url else "")
            if not dedupe_key or (not website_url and not social_url):
                continue
            if dedupe_key in seen_roots:
                continue
            if root and country_code and not is_domain_country_compatible(root, country_code):
                continue

            name = _extract_business_name_from_title(title)
            if len(name) < 2 or is_generic_facility_name(name) or is_listicle_or_directory_name(name):
                continue

            seen_roots.add(dedupe_key)
            email_matches = _EMAIL_RE.findall(snippet)
            email = normalize_email(email_matches[0]) if email_matches else None
            phone_matches = _PHONE_SNIPPET_RE.findall(snippet)
            phone = phone_matches[0].strip() if phone_matches and len(re.sub(r"\D", "", phone_matches[0])) >= 8 else None
            ref = hashlib.sha256((website_url or social_url or url).encode("utf-8")).hexdigest()[:16]

            meta_payload: dict[str, Any] = {"search_snippet": snippet[:300]}
            snip_rating, snip_reviews = extract_rating_from_text(f"{title} {snippet}")
            if snip_rating is not None and snip_reviews is not None:
                meta_payload["google_rating"] = snip_rating
                meta_payload["google_review_count"] = snip_reviews
            pain_hits = extract_review_pain_signals(snippet)
            if pain_hits:
                meta_payload["review_pain_signals"] = pain_hits

            leads.append(
                RawLead(
                    source=f"search_{self.provider}",
                    source_ref=ref,
                    business_name=name,
                    niche_key=niche_key,
                    city=city,
                    country_code=country_code.upper(),
                    timezone=timezone,
                    phone=phone,
                    website_url=website_url,
                    social_url=social_url,
                    email=email,
                    metadata=meta_payload,
                )
            )
            if len(leads) >= limit:
                break

        return leads

    async def find_public_emails_for_business(
        self, business_name: str, city: str, *, country_code: str = ""
    ) -> tuple[list[str], str | None]:
        """Lookup public contact emails and verified official website URL for a business."""
        if not self.is_configured:
            return [], None

        query = f'"{business_name}" {city} contact email'
        try:
            items = await self._search_raw(query, count=8)
        except Exception as exc:
            logger.info("Search API enrichment skipped for %s: %s", business_name, exc)
            return [], None

        norm_target = normalize_business_name(business_name)
        norm_city = normalize_business_name(city)
        city_toks = set(norm_city.split()) if norm_city else set()
        brand_toks = [
            t for t in norm_target.split()
            if len(t) >= 3 and t not in _MATCH_STOPWORDS and t not in city_toks
        ] or [t for t in norm_target.split() if len(t) >= 3]

        emails: list[str] = []
        discovered_site: str | None = None
        for item in items:
            snippet = item.get("snippet") or ""
            title = item.get("title") or ""
            url = (item.get("url") or "").strip()
            site, root, _soc = split_website_and_social(url) if (url and not _host_is_directory(url)) else (None, None, None)
            site_matches = bool(
                site
                and root
                and _candidate_site_matches_business(
                    business_name, city, title, root, country_code=country_code
                )
            )
            if discovered_site is None and site_matches:
                discovered_site = site

            # Only harvest snippet emails if the result actually mentions this business
            hay = normalize_business_name(f"{title} {snippet}")
            mentions_brand = site_matches or (
                bool(brand_toks) and any(tok in hay.split() for tok in brand_toks)
            )
            if not mentions_brand:
                continue
            for match in _EMAIL_RE.findall(snippet):
                clean = normalize_email(match)
                if clean and clean not in emails:
                    emails.append(clean)
        return emails, discovered_site

    async def find_business_website(
        self, business_name: str, city: str, *, country_code: str = ""
    ) -> tuple[str | None, str | None]:
        """Search specifically for a business's official website URL with strict identity verification."""
        if not self.is_configured:
            return None, None

        query = f'"{business_name}" {city} official website'
        try:
            items = await self._search_raw(query, count=6)
        except Exception as exc:
            logger.info("Search API website lookup skipped for %s: %s", business_name, exc)
            return None, None

        for item in items:
            url = (item.get("url") or "").strip()
            title = (item.get("title") or "").strip()
            if not url or _host_is_directory(url):
                continue
            site, root, _soc = split_website_and_social(url)
            if not site or not root:
                continue
            if _candidate_site_matches_business(
                business_name, city, title, root, country_code=country_code
            ):
                return site, root
        return None, None
