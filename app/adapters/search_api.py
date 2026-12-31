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
_PROVIDER_COOLDOWN: dict[str, float] = {}
_SEARCH_CACHE: dict[tuple[str, str, int], tuple[float, list[dict[str, str]]]] = {}
_SEARCH_CACHE_TTL_SECONDS: float = 7200.0
_LAST_PROVIDER_STATUS: dict[str, dict[str, Any]] = {}
_RUNTIME_CREDS_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_RUNTIME_CREDS_TTL_SECONDS: float = 12.0


def reset_search_runtime_cache() -> None:
    """Clear cached DB search keys and quota cooldowns immediately when keys are updated."""
    global _SEARCH_QUOTA_COOL_UNTIL
    _SEARCH_QUOTA_COOL_UNTIL = 0.0
    _PROVIDER_COOLDOWN.clear()
    _RUNTIME_CREDS_CACHE["ts"] = 0.0
    _RUNTIME_CREDS_CACHE["data"] = None
    _SEARCH_CACHE.clear()


def _load_live_runtime_search_config(cfg: Settings) -> dict[str, str]:
    """Read live search_api_provider, brave_api_key, yep_api_key from Neon/SQLite app_settings."""
    now = time.time()
    cached = _RUNTIME_CREDS_CACHE.get("data")
    if cached is not None and (now - float(_RUNTIME_CREDS_CACHE.get("ts") or 0.0)) < _RUNTIME_CREDS_TTL_SECONDS:
        return dict(cached)

    db_provider = ""
    db_brave = ""
    db_yep = ""
    if cfg.app_env != "test":
        try:
            from app.db import SessionLocal
            from app.models import AppSetting

            with SessionLocal() as db:
                rows = (
                    db.query(AppSetting)
                    .filter(AppSetting.key.in_(("search_api_provider", "brave_api_key", "yep_api_key")))
                    .all()
                )
                for row in rows:
                    val = str(row.value_json or "").strip()
                    if row.key == "search_api_provider":
                        db_provider = val.lower()
                    elif row.key == "brave_api_key":
                        db_brave = val
                    elif row.key == "yep_api_key":
                        db_yep = val
        except Exception as exc:
            logger.debug("Could not load runtime search credentials from DB: %s", exc)

    brave_key = (db_brave or cfg.search_api_key or "").strip()
    yep_key = (db_yep or cfg.yep_api_key or "").strip()
    provider = (db_provider or cfg.search_api_provider or "").strip().lower()
    if provider in ("", "none"):
        if yep_key:
            provider = "yep"
        elif brave_key:
            provider = "brave"
        else:
            provider = "ddgs"

    resolved = {
        "provider": provider,
        "brave_key": brave_key,
        "yep_key": yep_key,
    }
    _RUNTIME_CREDS_CACHE["ts"] = now
    _RUNTIME_CREDS_CACHE["data"] = resolved
    return dict(resolved)


def get_search_provider_health() -> dict[str, Any]:
    """Return honest live search-provider status (never hiding quota exhaustion)."""
    now = time.time()
    cfg = get_settings()
    rt = _load_live_runtime_search_config(cfg) if cfg.app_env != "test" else {"provider": cfg.search_api_provider}
    active_prov = rt.get("provider") or "ddgs"
    prov_cool = max(0, int(_PROVIDER_COOLDOWN.get(active_prov, 0.0) - now))
    legacy_cool = max(0, int(_SEARCH_QUOTA_COOL_UNTIL - now))
    cool_remaining = max(prov_cool, legacy_cool) if active_prov != "ddgs" else 0
    return {
        "active_provider": active_prov,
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
    "de": {"dentist": "Zahnarzt", "med_spa": "Kosmetikstudio", "law_firm": "Rechtsanwalt", "accountant": "Steuerberater", "roofer_contractor": "Dachdecker", "plumber": "Klempner", "salon_spa": "Friseur", "interior_design": "Innenarchitekt", "boutique_hotel": "Boutique Hotel", "restaurant": "Restaurant", "gym_fitness": "Fitnessstudio", "auto_detailing": "Autoaufbereitung Keramikversiegelung", "wedding_events": "Hochzeitsplaner Catering", "photography_studio": "Fotostudio Fotograf"},
    "es": {"dentist": "clínica dental", "med_spa": "clínica estética", "law_firm": "abogados", "accountant": "contabilidad", "roofer_contractor": "reformas construcción", "plumber": "fontanero", "salon_spa": "peluquería spa", "interior_design": "diseño de interiores", "boutique_hotel": "hotel boutique", "restaurant": "restaurante", "gym_fitness": "gimnasio pilates", "auto_detailing": "detallado automotriz recubrimiento cerámico", "wedding_events": "organización de bodas catering", "photography_studio": "estudio fotográfico"},
    "fr": {"dentist": "cabinet dentaire", "med_spa": "institut esthétique", "law_firm": "cabinet avocat", "accountant": "expert comptable", "salon_spa": "salon coiffure spa", "interior_design": "architecte intérieur", "boutique_hotel": "hôtel boutique", "restaurant": "restaurant", "auto_detailing": "detailing automobile protection céramique", "wedding_events": "wedding planner traiteur événementiel", "photography_studio": "studio photo photographe"},
    "it": {"dentist": "studio dentistico", "med_spa": "centro estetico", "law_firm": "studio legale", "accountant": "commercialista", "salon_spa": "parrucchiere spa", "interior_design": "interior design", "boutique_hotel": "boutique hotel", "restaurant": "ristorante", "auto_detailing": "car detailing", "wedding_events": "wedding planner catering", "photography_studio": "studio fotografico"},
    "pt": {"dentist": "clínica odontológica", "med_spa": "clínica estética", "law_firm": "escritório advocacia", "accountant": "contabilidade", "salon_spa": "salão de beleza", "interior_design": "design de interiores", "boutique_hotel": "hotel boutique", "restaurant": "restaurante", "auto_detailing": "estética automotiva vitrificação", "wedding_events": "assessoria de casamento buffet", "photography_studio": "estúdio fotográfico"},
    "zh": {"dentist": "牙科诊所", "med_spa": "医美诊所", "law_firm": "律师事务所", "accountant": "会计师事务所", "interior_design": "室内设计公司", "boutique_hotel": "精品酒店", "restaurant": "餐厅", "gym_fitness": "健身房", "auto_detailing": "汽车精洗镀晶", "wedding_events": "婚礼策划宴会", "photography_studio": "摄影工作室"},
    "ja": {"dentist": "歯科クリニック", "med_spa": "美容クリニック", "law_firm": "法律事務所", "interior_design": "インテリアデザイン", "boutique_hotel": "ブティックホテル", "auto_detailing": "カーディテイリング コーティング", "wedding_events": "ウェディングプランナー ケータリング", "photography_studio": "フォトスタジオ"},
    "ko": {"dentist": "치과", "med_spa": "피부과 에스테틱", "law_firm": "법률사무소", "interior_design": "인테리어 디자인", "salon_spa": "미용실", "auto_detailing": "디테일링 세차 유리막코팅", "wedding_events": "웨딩플래너 케이터링", "photography_studio": "사진관 스튜디오"},
    "nl": {"dentist": "tandarts", "med_spa": "schoonheidssalon", "law_firm": "advocatenkantoor", "accountant": "accountantskantoor", "interior_design": "interieurontwerper", "auto_detailing": "car detailing glascoating", "wedding_events": "weddingplanner catering", "photography_studio": "fotostudio"},
    "tr": {"dentist": "diş kliniği", "med_spa": "estetik kliniği", "law_firm": "hukuk bürosu", "interior_design": "iç mimarlık", "auto_detailing": "oto detailing seramik kaplama", "wedding_events": "düğün organizasyon catering", "photography_studio": "fotoğraf stüdyosu"},
    "pl": {"dentist": "dentysta klinika", "med_spa": "klinika medycyny estetycznej", "law_firm": "kancelaria prawna", "interior_design": "projektowanie wnętrz", "auto_detailing": "auto detailing powłoka ceramiczna", "wedding_events": "organizacja wesel catering", "photography_studio": "studio fotograficzne"},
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
    "sitecity.org",
    "transparencycertified.com",
    "hairsalonsaustin.com",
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
    "medspa", "beauty", "salon", "hair", "nails", "nail", "barber", "barbershop",
    "bar", "lounge", "club", "shop", "store", "place", "spot", "house", "room",
    "lab", "labs", "smile", "smiles", "glow", "touch", "elite", "prime", "royal",
    "urban", "classic", "luxury", "premier", "modern", "aesthetic", "aesthetics",
    "wellness", "fitness",
    "gym", "pilates", "yoga", "roofing", "roofer", "plumbing", "plumber", "hvac",
    "heating", "accounting", "accountant", "tax", "law", "legal", "attorney",
    "hotel", "boutique", "restaurant", "cafe", "interior", "design", "architects",
    "official", "website", "home", "contact", "book", "online", "best", "top",
}


_ENGLISH_NICHE_SEARCH_TERMS: dict[str, tuple[str, ...]] = {
    "dentist": ("dental clinic", "dentist"),
    "med_spa": ("med spa", "aesthetic clinic"),
    "law_firm": ("law firm", "solicitors"),
    "accountant": ("accountants", "tax advisor"),
    "roofer_contractor": ("roofing contractor", "roofing company"),
    "plumber": ("plumbing company", "plumber"),
    "hvac": ("air conditioning company", "heating cooling"),
    "real_estate": ("estate agents", "real estate agency"),
    "boutique_hotel": ("boutique hotel", "independent hotel"),
    "salon_spa": ("hair salon", "beauty salon"),
    "interior_design": ("interior design studio", "interior designer"),
    "clinic": ("physiotherapy clinic", "chiropractor clinic"),
    "restaurant": ("independent restaurant", "bistro restaurant"),
    "gym_fitness": ("pilates studio", "fitness studio"),
}


def _extract_marketplace_profile(url: str, title: str, city: str = "", snippet: str = "") -> tuple[str, str] | None:
    """Detect individual business booking profiles on high-commission marketplaces (not category listicles).

    Returns (platform_name, clean_business_name) when a URL is a single-merchant profile on
    Treatwell, Fresha, Booksy, Vagaro, StyleSeat, or Linktree.
    """
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().removeprefix("www.")
        path = (parsed.path or "").strip("/")
    except Exception:
        return None
    if not host or not path:
        return None
    path_low = path.lower()
    # Reject category/search/location listing pages
    if any(
        seg in path_low
        for seg in ("/lp/", "places/", "treatment-", "offer-type-", "hair-salons/in/", "/search", "/s/", "/cities/")
    ):
        return None

    # Ensure marketplace profile actually matches the target city when city is provided (prevents foreign Fresha hits)
    if city and host != "linktr.ee":
        city_low = city.strip().lower()
        city_slug = re.sub(r"[^a-z0-9]+", "-", city_low).strip("-")
        hay_low = f"{title} {path_low} {snippet}".lower()
        if city_low not in hay_low and (not city_slug or city_slug not in hay_low):
            return None

    platform: str | None = None
    if (host == "treatwell.co.uk" or host.startswith("treatwell.")) and path_low.startswith("place/"):
        platform = "Treatwell"
    elif host == "fresha.com" and (path_low.startswith("a/") or path_low.startswith("lvp/")):
        platform = "Fresha"
    elif host.startswith("booksy.com") and re.search(r"/\d+_", path_low):
        platform = "Booksy"
    elif host == "vagaro.com" and "/" not in path_low and path_low not in ("pro", "users", "login", "pricing"):
        platform = "Vagaro"
    elif host == "styleseat.com" and path_low.startswith("m/v/"):
        platform = "StyleSeat"
    elif host == "linktr.ee" and "/" not in path_low and len(path_low) >= 3:
        platform = "Linktree"

    if not platform:
        return None
    # Marketplace titles always put the merchant name FIRST before '|' or ' - Platform' or ' - 123 Street'
    first_seg = re.split(r"\s*\|\s*", (title or "").strip(), maxsplit=1)[0].strip()
    clean_name = re.sub(
        r"\s*(?:[-–—:]\s*)?(?:on\s+)?(?:Treatwell|Fresha|Booksy|Vagaro|StyleSeat|Linktree)\b.*$",
        "",
        first_seg,
        flags=re.I,
    ).strip(" -|–—:")
    # Strip trailing street address appended by Fresha ("ULALA Med Spa - 1722 W Anderson Ln., Austin, TX")
    clean_name = re.split(r"\s+[-–—]\s+\d+\s+", clean_name, maxsplit=1)[0].strip(" -|–—:")
    if re.search(r"\b(?:hair\s+salon|beauty\s+salon|barber|spa|clinic)\s+in\s+", clean_name, re.I):
        slug = path.rsplit("/", 1)[-1]
        slug = re.sub(r"^\d+_", "", slug)
        clean_name = " ".join(w.capitalize() for w in slug.split("-") if w)
    if len(clean_name) < 2:
        return None
    return platform, clean_name


_COUNTRY_QUERY_HINT: dict[str, str] = {
    "GB": "UK",
    "US": "USA",
    "AE": "UAE",
    "CA": "Canada",
    "AU": "Australia",
    "IE": "Ireland",
    "NL": "Netherlands",
    "DE": "Germany",
    "FR": "France",
    "ES": "Spain",
    "IT": "Italy",
    "CH": "Switzerland",
    "SG": "Singapore",
}


def _extract_business_name_from_title(title: str, url: str = "", city: str = "") -> str:
    parts = [p.strip() for p in re.split(r"\s*[|\-–—:]\s*", (title or "").strip()) if p.strip()]
    if not parts:
        return (title or "").strip()[:120]
    if len(parts) == 1:
        return parts[0][:120]

    # When SEO titles put generic keywords first ("Hair Salon Birmingham | Cocking & Baker Hair"),
    # prefer the segment that shares tokens with the domain label!
    host_label = ""
    if url:
        try:
            host = (urlparse(url).hostname or "").lower().removeprefix("www.")
            host_label = re.sub(r"[^a-z0-9]", "", host.split(".", 1)[0])
        except Exception:
            host_label = ""

    city_toks = set(normalize_business_name(city).split()) if city else set()

    def _segment_brand_score(seg: str, idx: int) -> int:
        norm = normalize_business_name(seg)
        toks = [t for t in norm.split() if len(t) >= 3]
        if not toks:
            return -10
        distinctive = [t for t in toks if t not in _MATCH_STOPWORDS and t not in city_toks]
        score = len(distinctive) * 3 - (1 if idx > 0 else 0)
        if host_label:
            compact = "".join(toks)
            if len(compact) >= 5 and (compact in host_label or host_label in compact):
                score += 20
            elif any(t in host_label for t in distinctive if len(t) >= 4):
                score += 14
        if not distinctive:
            score -= 6
        return score

    best = max(enumerate(parts), key=lambda pair: _segment_brand_score(pair[1], pair[0]))[1]
    return best[:120] if best else parts[0][:120]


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
    snippet: str = "",
) -> bool:
    """Verify that a search result URL/title genuinely belongs to `business_name` in `city`."""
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
        if len(t) >= 4 and t not in _MATCH_STOPWORDS and t not in city_tokens
    ]

    root_label = re.sub(r"[^a-z0-9]", "", root_lower.split(".", 1)[0])
    norm_title = normalize_business_name(title)
    norm_snippet = normalize_business_name(snippet)
    title_tokens = set(norm_title.split())
    combined_context = f"{norm_title} {norm_snippet} {root_label}"
    city_confirmed = (not norm_city) or (norm_city in combined_context) or any(
        ct in combined_context for ct in city_tokens if len(ct) >= 4
    )

    # 1. Compact full brand name matches domain label directly:
    # If the brand name has NO truly distinctive token (e.g. 'The Beauty Bar Salon' -> 'beautybar'),
    # REQUIRE city confirmation so Michigan's 'thebeautybarmi.com' never attaches to Austin!
    compact_target = "".join(all_target_tokens)
    if len(compact_target) >= 6 and compact_target in root_label:
        if distinctive_tokens or city_confirmed:
            return True
        return False

    # 2. If the brand has distinctive non-generic tokens, at least one MUST appear in the domain or title
    if distinctive_tokens:
        domain_hit = any(tok in root_label for tok in distinctive_tokens if len(tok) >= 4)
        title_distinct_hits = sum(1 for tok in distinctive_tokens if tok in title_tokens)
        total_title_hits = sum(1 for tok in all_target_tokens if tok in title_tokens)
        if domain_hit and (not title_tokens or total_title_hits >= 1):
            return True
        if title_distinct_hits >= 1 and total_title_hits >= min(2, len(all_target_tokens)) and city_confirmed:
            acronym = "".join(t[0] for t in all_target_tokens if t)
            if any(tok in root_label for tok in all_target_tokens) or (
                len(acronym) >= 3 and acronym in root_label
            ):
                return True
        return False

    # 3. Purely generic/geographic brand name (e.g. "The Beauty Bar Salon", "Austin Orthodontics"):
    # MUST confirm target city AND match full phrase!
    if not city_confirmed:
        return False
    return (
        all(tok in root_label for tok in all_target_tokens)
        or (norm_target in norm_title and sum(1 for tok in all_target_tokens if tok in root_label) >= min(2, len(all_target_tokens)))
    )


class SearchAPIAdapter(LeadSourceAdapter):
    """Multi-engine search adapter supporting Yep, Brave, Google CSE, and Free DDGS failover."""

    name = "search_api"

    def __init__(
        self,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        yep_api_key: str | None = None,
        search_engine_id: str | None = None,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self._explicit_mode = any(
            x is not None for x in (provider, api_key, yep_api_key, transport, settings)
        ) or (cfg.app_env == "test")

        if self._explicit_mode:
            self.provider = (provider or cfg.search_api_provider or "none").strip().lower()
            self.api_key = (api_key if api_key is not None else cfg.search_api_key).strip()
            self.yep_key = (yep_api_key if yep_api_key is not None else cfg.yep_api_key).strip()
            self.brave_key = self.api_key if self.provider == "brave" else cfg.search_api_key.strip()
            if self.provider == "yep" and not self.yep_key and self.api_key:
                self.yep_key = self.api_key
        else:
            rt = _load_live_runtime_search_config(cfg)
            self.provider = rt["provider"]
            self.brave_key = rt["brave_key"]
            self.yep_key = rt["yep_key"]
            self.api_key = self.yep_key if self.provider == "yep" else self.brave_key

        self.search_engine_id = (
            search_engine_id if search_engine_id is not None else cfg.search_engine_id
        ).strip()
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        if not self._explicit_mode:
            # Live runtime always has Yep, Brave, or free DDGS available
            return True
        if self.provider == "brave":
            return bool(self.api_key)
        if self.provider == "yep":
            return bool(self.yep_key or self.api_key)
        if self.provider == "google_cse":
            return bool(self.api_key and self.search_engine_id)
        if self.provider == "ddgs":
            return True
        return False

    def _provider_chain(self) -> list[str]:
        """Return ordered providers to try (strict single-provider in explicit/test mode, full failover live)."""
        if self._explicit_mode:
            return [self.provider]
        chain: list[str] = []
        if self.provider == "yep" and self.yep_key:
            chain.append("yep")
        elif self.provider == "brave" and self.brave_key:
            chain.append("brave")
        elif self.provider == "google_cse" and self.api_key and self.search_engine_id:
            chain.append("google_cse")
        elif self.provider == "ddgs":
            chain.append("ddgs")

        # Automatic live failover across saved keys, then free DDGS
        if self.yep_key and "yep" not in chain:
            chain.append("yep")
        if self.brave_key and "brave" not in chain:
            chain.append("brave")
        if "ddgs" not in chain:
            chain.append("ddgs")
        return chain

    async def _query_single_provider(
        self,
        client: httpx.AsyncClient,
        prov: str,
        clean_q: str,
        safe_count: int,
    ) -> tuple[list[dict[str, str]], str, str | None]:
        """Query one specific provider ('yep', 'brave', 'google_cse', or 'ddgs')."""
        global _SEARCH_QUOTA_COOL_UNTIL
        if prov == "ddgs":
            items = await self._ddgs_fallback(clean_q, safe_count)
            st = "ok" if items else "empty"
            _LAST_PROVIDER_STATUS["ddgs"] = {
                "status": st,
                "detail": f"{len(items)} result(s)",
                "updated_at": time.time(),
            }
            return items, st, None

        if self._transport is None:
            cool_until = _PROVIDER_COOLDOWN.get(prov, 0.0)
            if time.time() < cool_until:
                rem = int(cool_until - time.time())
                _LAST_PROVIDER_STATUS[prov] = {
                    "status": "quota_exhausted",
                    "detail": f"Quota cooldown active ({rem}s remaining).",
                    "updated_at": time.time(),
                }
                return [], "quota_exhausted", f"Quota cooldown active ({rem}s remaining)."

        results: list[dict[str, str]] = []
        max_attempts = 1 if self._transport is not None else 2
        for attempt in range(max_attempts):
            try:
                if prov == "yep":
                    key = self.yep_key or self.api_key
                    if not key:
                        return [], "disabled", "Yep API key missing."
                    resp = await client.post(
                        "https://platform.yep.com/api/search",
                        headers={
                            "Authorization": f"Bearer {key}",
                            "Content-Type": "application/json",
                            "Accept": "application/json",
                        },
                        json={"query": clean_q, "limit": safe_count},
                    )
                    if resp.status_code == 401:
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "auth_error",
                            "detail": "HTTP 401 Unauthorized",
                            "updated_at": time.time(),
                        }
                        return [], "auth_error", "HTTP 401 Unauthorized"
                    if resp.status_code in (402, 403):
                        if self._transport is None:
                            _PROVIDER_COOLDOWN[prov] = time.time() + 1800
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "quota_exhausted",
                            "detail": f"HTTP {resp.status_code}",
                            "updated_at": time.time(),
                        }
                        return [], "quota_exhausted", f"HTTP {resp.status_code}"
                    if resp.status_code == 429:
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.5 * (attempt + 1))
                            continue
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "rate_limited",
                            "detail": "HTTP 429",
                            "updated_at": time.time(),
                        }
                        return [], "rate_limited", "HTTP 429"
                    if resp.status_code in (500, 502, 503, 504):
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.4 * (attempt + 1))
                            continue
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "error",
                            "detail": f"HTTP {resp.status_code}",
                            "updated_at": time.time(),
                        }
                        return [], "error", f"HTTP {resp.status_code}"
                    resp.raise_for_status()
                    data = resp.json()
                    for item in (data.get("results") or data.get("data") or []):
                        results.append(
                            {
                                "title": str(item.get("title") or ""),
                                "url": str(item.get("url") or item.get("href") or ""),
                                "snippet": str(item.get("snippet") or item.get("description") or ""),
                            }
                        )
                elif prov == "brave":
                    key = self.brave_key or self.api_key
                    if not key:
                        return [], "disabled", "Brave API key missing."
                    resp = await client.get(
                        "https://api.search.brave.com/res/v1/web/search",
                        params={"q": clean_q, "count": safe_count},
                        headers={
                            "X-Subscription-Token": key,
                            "Accept": "application/json",
                        },
                    )
                    if resp.status_code == 401:
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "auth_error",
                            "detail": "HTTP 401 Unauthorized",
                            "updated_at": time.time(),
                        }
                        return [], "auth_error", "HTTP 401 Unauthorized"
                    if resp.status_code in (402, 403):
                        if self._transport is None:
                            _PROVIDER_COOLDOWN[prov] = time.time() + 1800
                            _SEARCH_QUOTA_COOL_UNTIL = _PROVIDER_COOLDOWN[prov]
                            logger.warning(
                                "Brave Search API returned HTTP %s; cooling Brave for 30m and failing over.",
                                resp.status_code,
                            )
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "quota_exhausted",
                            "detail": f"HTTP {resp.status_code}",
                            "updated_at": time.time(),
                        }
                        return [], "quota_exhausted", f"HTTP {resp.status_code}"
                    if resp.status_code == 429:
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.5 * (attempt + 1))
                            continue
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "rate_limited",
                            "detail": "HTTP 429",
                            "updated_at": time.time(),
                        }
                        return [], "rate_limited", "HTTP 429"
                    if resp.status_code in (500, 502, 503, 504):
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.4 * (attempt + 1))
                            continue
                        _LAST_PROVIDER_STATUS[prov] = {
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
                elif prov == "google_cse":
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
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "auth_error",
                            "detail": "HTTP 401 Unauthorized",
                            "updated_at": time.time(),
                        }
                        return [], "auth_error", "HTTP 401 Unauthorized"
                    if resp.status_code in (402, 403):
                        if self._transport is None:
                            _PROVIDER_COOLDOWN[prov] = time.time() + 1800
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "quota_exhausted",
                            "detail": f"HTTP {resp.status_code}",
                            "updated_at": time.time(),
                        }
                        return [], "quota_exhausted", f"HTTP {resp.status_code}"
                    if resp.status_code == 429:
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.5 * (attempt + 1))
                            continue
                        _LAST_PROVIDER_STATUS[prov] = {
                            "status": "rate_limited",
                            "detail": "HTTP 429",
                            "updated_at": time.time(),
                        }
                        return [], "rate_limited", "HTTP 429"
                    if resp.status_code in (500, 502, 503, 504):
                        if attempt + 1 < max_attempts:
                            await asyncio.sleep(0.4 * (attempt + 1))
                            continue
                        _LAST_PROVIDER_STATUS[prov] = {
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
                    await asyncio.sleep(0.35)
                    continue
                _LAST_PROVIDER_STATUS[prov] = {
                    "status": "timeout",
                    "detail": str(exc)[:120],
                    "updated_at": time.time(),
                }
                return [], "timeout", str(exc)[:120]
            except httpx.HTTPError as exc:
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.35)
                    continue
                _LAST_PROVIDER_STATUS[prov] = {
                    "status": "error",
                    "detail": str(exc)[:120],
                    "updated_at": time.time(),
                }
                return [], "error", str(exc)[:120]

        st = "ok" if results else "empty"
        _LAST_PROVIDER_STATUS[prov] = {
            "status": st,
            "detail": f"{len(results)} result(s)",
            "updated_at": time.time(),
        }
        return results, st, None

    async def search_with_status(
        self, query: str, *, count: int = 10
    ) -> tuple[list[dict[str, str]], str, str | None]:
        """Execute a search query returning (results, status, error_detail).

        Statuses: 'ok' | 'empty' | 'disabled' | 'quota_exhausted' | 'auth_error'
                  | 'rate_limited' | 'timeout' | 'error'
        """
        clean_q = (query or "").strip()
        if not clean_q:
            return [], "empty", None

        safe_count = max(1, min(count, 20))
        if not self.is_configured:
            _LAST_PROVIDER_STATUS[self.provider or "none"] = {
                "status": "disabled",
                "detail": f"Search provider '{self.provider}' is not configured.",
                "updated_at": time.time(),
            }
            return [], "disabled", f"Search provider '{self.provider}' is not configured."

        cache_key = (self.provider, clean_q.lower(), safe_count)
        if self._transport is None:
            cached = _SEARCH_CACHE.get(cache_key)
            if cached and (time.time() - cached[0]) < _SEARCH_CACHE_TTL_SECONDS:
                res = cached[1]
                return res, ("ok" if res else "empty"), "cached"

        chain = self._provider_chain()
        last_status = "empty"
        last_err: str | None = None
        results: list[dict[str, str]] = []

        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            for prov in chain:
                batch, st, err = await self._query_single_provider(
                    client, prov, clean_q, safe_count
                )
                last_status = st
                last_err = err
                if batch:
                    results = batch
                    self._last_used_provider = prov
                    break

        if self._transport is None and results:
            _SEARCH_CACHE[cache_key] = (time.time(), results)
        if results:
            return results, "ok", None
        return [], last_status, last_err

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

        eng_terms = _ENGLISH_NICHE_SEARCH_TERMS.get(
            niche_key, (niche_key.replace("_", " "),)
        )
        primary_term = eng_terms[0]
        secondary_term = eng_terms[1] if len(eng_terms) > 1 else eng_terms[0]
        cc = (country_code or "").strip().upper()
        lang_code = _COUNTRY_LANG_MAP.get(cc)
        local_term = (_LOCALIZED_NICHE_TERMS.get(lang_code or "") or {}).get(niche_key)

        country_hint = _COUNTRY_QUERY_HINT.get(cc, cc)
        # Pain-first & high-conversion query mix across Yep, Brave, Google CSE & DDGS:
        # 1) Direct owner Gmail/Outlook businesses & free-builder/Linktree/Marketplace-trapped prospects (HIGHEST reply rate!)
        # 2) Established local businesses for Website fixes & Branded Mobile App pitches
        queries: list[str] = []
        if local_term:
            queries.append(f'{local_term} {city} ("@gmail.com" OR "linktr.ee" OR "kontakt" OR "contacto")'.strip())
            queries.append(f"{local_term} {city}".strip())
        if niche_key in ("salon_spa", "med_spa", "clinic", "gym_fitness"):
            mp_site = "treatwell.co.uk/place" if cc == "GB" else "fresha.com/a"
            queries.append(f"site:{mp_site} {city} {primary_term}".strip())
        queries.append(f'{primary_term} {city} {country_hint} ("@gmail.com" OR "@hotmail.com" OR "@outlook.com" OR "@icloud.com")'.strip())
        queries.append(f'{primary_term} {city} ("linktr.ee" OR "wixsite.com" OR "square.site" OR "godaddysites.com" OR "weebly.com")'.strip())
        queries.append(f'{primary_term} {city} ("2019" OR "2020" OR "2021") contact'.strip())
        queries.append(f"{primary_term} {city} {country_hint} contact".strip())
        queries.append(f"{secondary_term} {city} {country_hint}".strip())

        per_query = min(max(limit, 12), 20)
        raw_items: list[dict[str, str]] = []
        seen_urls: set[str] = set()
        usable_candidates = 0
        for q in queries:
            batch = await self._search_raw(q, count=per_query)
            for it in batch:
                u = (it.get("url") or "").strip()
                t = (it.get("title") or "").strip()
                s = (it.get("snippet") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    raw_items.append(it)
                    if not _host_is_directory(u) or _extract_marketplace_profile(u, t, city=city, snippet=s) is not None:
                        usable_candidates += 1
            if usable_candidates >= limit + 8:
                break

        leads: list[RawLead] = []
        seen_roots: set[str] = set()
        active_src = getattr(self, "_last_used_provider", None) or self.provider

        for item in raw_items:
            url = item.get("url", "").strip()
            title = item.get("title", "").strip()
            snippet = item.get("snippet", "").strip()
            if not url or not title:
                continue
            from app.services.data_quality import (
                detect_invalid_business_name,
                is_non_business_document_url,
            )

            is_doc_url, _doc_reason = is_non_business_document_url(url)
            if is_doc_url:
                continue
            if is_listicle_or_directory_name(title):
                continue

            mp_profile = _extract_marketplace_profile(url, title, city=city, snippet=snippet)
            if _host_is_directory(url) and mp_profile is None:
                continue

            meta_payload: dict[str, Any] = {"search_snippet": snippet[:300]}
            if mp_profile is not None:
                mp_platform, mp_name = mp_profile
                website_url, root, social_url = None, None, url
                dedupe_key = f"mp::{mp_platform.lower()}::{normalize_business_name(mp_name)}"
                name = mp_name
                meta_payload["marketplace_platform"] = mp_platform
                meta_payload["marketplace_commission_trap"] = True
            else:
                website_url, root, social_url = split_website_and_social(url)
                dedupe_key = root or (social_url.lower() if social_url else "")
                name = _extract_business_name_from_title(title, url=url, city=city)

            if not dedupe_key or (not website_url and not social_url):
                continue
            if dedupe_key in seen_roots:
                continue
            if root and country_code and not is_domain_country_compatible(root, country_code):
                continue
            if (
                len(name) < 2
                or is_generic_facility_name(name)
                or is_listicle_or_directory_name(name)
                or detect_invalid_business_name(name, city=city, website_url=website_url) is not None
            ):
                continue

            seen_roots.add(dedupe_key)
            email_matches = _EMAIL_RE.findall(snippet)
            email = normalize_email(email_matches[0]) if email_matches else None
            phone_matches = _PHONE_SNIPPET_RE.findall(snippet)
            phone = phone_matches[0].strip() if phone_matches and len(re.sub(r"\D", "", phone_matches[0])) >= 8 else None
            ref = hashlib.sha256((website_url or social_url or url).encode("utf-8")).hexdigest()[:16]

            snip_rating, snip_reviews = extract_rating_from_text(f"{title} {snippet}")
            if snip_rating is not None and snip_reviews is not None:
                meta_payload["google_rating"] = snip_rating
                meta_payload["google_review_count"] = snip_reviews
            pain_hits = extract_review_pain_signals(snippet)
            if pain_hits:
                meta_payload["review_pain_signals"] = pain_hits

            leads.append(
                RawLead(
                    source=f"search_{active_src}",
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

        def _harvest(result_items: list[dict[str, Any]]) -> None:
            nonlocal discovered_site
            for item in result_items:
                snippet = item.get("snippet") or ""
                title = item.get("title") or ""
                url = (item.get("url") or "").strip()
                site, root, _soc = (
                    split_website_and_social(url)
                    if (url and not _host_is_directory(url))
                    else (None, None, None)
                )
                site_matches = bool(
                    site
                    and root
                    and _candidate_site_matches_business(
                        business_name,
                        city,
                        title,
                        root,
                        country_code=country_code,
                        snippet=snippet,
                    )
                )
                if discovered_site is None and site_matches:
                    discovered_site = site

                hay = normalize_business_name(f"{title} {snippet}")
                mentions_brand = site_matches or (
                    bool(brand_toks) and any(tok in hay.split() for tok in brand_toks)
                )
                if not mentions_brand:
                    continue
                for match in _EMAIL_RE.findall(f"{title} {snippet}"):
                    clean = normalize_email(match)
                    if clean and clean not in emails:
                        emails.append(clean)

        _harvest(items)

        # Second targeted owner-inbox pass for no-website / social-only / small owner-operated businesses
        if not emails:
            owner_query = (
                f'"{business_name}" {city} '
                '("@gmail.com" OR "@outlook.com" OR "@hotmail.com" OR "@icloud.com" OR "@yahoo.com")'
            )
            try:
                owner_items = await self._search_raw(owner_query, count=6)
                _harvest(owner_items)
            except Exception as exc:
                logger.debug("Owner-webmail fallback skipped for %s: %s", business_name, exc)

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
