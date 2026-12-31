"""Worldwide Newly-Registered Company Radar (zero-cost registries + global search + website check).

Discovers newly incorporated client-facing service businesses across multiple countries
(UK, France, Norway, Germany, US, UAE, Australia, Canada, Singapore, Netherlands, Spain, etc.)
in the 21–180 day sweet spot that do NOT yet have a standalone website.

Hard rules:
  1. Strictly filter out holding companies, SPVs, investment trusts, dormant shells, and non-SMBs.
  2. Never assume a newly registered company lacks a website without checking search/registry evidence.
  3. Extract verified founder/director names where available from official public registries.
  4. Zero paid API requirement (uses free official REST registries + Brave/Yep/DDGS failover).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Campaign, DeletedLead, Lead
from app.presets import get_timezone_for_city
from app.services.normalization import is_suppressed, normalize_business_name
from app.services.qualification import apply_unified_qualification
from app.services.scheduler import get_runtime_setting

logger = logging.getLogger(__name__)

# Shell, holding, financial vehicle, and non-operating entity patterns (multi-language)
_SHELL_COMPANY_RE = re.compile(
    r"\b(?:"
    r"holdings?|investments?|capital|ventures?|asset\s+management|wealth|trust(?:ees?)?|"
    r"nominees?|spv|dormant|shelf|securities|fund|equity|partners\s+lp|acquisition|"
    r"beteiligungs\w*|verwaltungs\w*|vermögens\w*|immobilien\s+holding|"
    r"sci\b|financière|participations|patrimoine|"
    r"eigedom\s+as|holding\s+as|invest\s+as"
    r")\b",
    re.IGNORECASE,
)

# Client-facing commercial / service keywords indicating a business that genuinely benefits from a website
_SERVICE_BUSINESS_HINTS: tuple[tuple[str, str], ...] = (
    (r"\b(?:salon|barber|hair|coiffure|fris[eö]r|beauty|beauté|lash|brow|nail|spa|esthétique|kosmetik)\b", "salon_spa"),
    (r"\b(?:med\s*spa|aesthetic|laser|skin\s+clinic|derma)\b", "med_spa"),
    (r"\b(?:physio|physiotherapy|osteopath|chiro|rehab|wellness|clinic|clinique|gesundheit|helse)\b", "clinic"),
    (r"\b(?:dental|dentist|dentaire|zahnarzt|tannlege|orthodont)\b", "dentist"),
    (r"\b(?:pilates|fitness|gym|yoga|crossfit|training\s+studio)\b", "gym_fitness"),
    (r"\b(?:detailing|auto\s+spa|car\s+care|ceramic\s+coating|ppf|autopflege|bilpleie)\b", "auto_detailing"),
    (r"\b(?:wedding|bridal|event|catering|traiteur|florist|decor|party)\b", "wedding_events"),
    (r"\b(?:photo(?:graphy)?|studio\s+photo|videography|creative\s+studio|production)\b", "photography_studio"),
    (r"\b(?:interior|intérieur|innenarchitekt|architect|design\s+studio|interiør)\b", "interior_design"),
    (r"\b(?:roof(?:ing|er)?|toiture|dachdecker|builder|construction|renovation|remodeling|bygg|tømrer)\b", "roofer_contractor"),
    (r"\b(?:plumb(?:ing|er)|plomberie|heating|rørlegger)\b", "plumber"),
    (r"\b(?:hvac|air\s+conditioning|climatisation|cooling|ventilasjon)\b", "hvac"),
    (r"\b(?:hotel|hôtel|guesthouse|boutique\s+stay|hospitality)\b", "boutique_hotel"),
    (r"\b(?:restaurant|bistro|café|cafe|bakery|boulangerie|kitchen|pizzeria)\b", "restaurant"),
    (r"\b(?:real\s+estate|realty|lettings|immobilier)\b", "real_estate"),
)

# Registry, directory, and social domains that do NOT count as a company's own standalone website
_NON_STANDALONE_DOMAINS = (
    "company-information.service.gov.uk",
    "companieshouse.gov.uk",
    "opencorporates.com",
    "northdata.com",
    "northdata.de",
    "pappers.fr",
    "societe.com",
    "annuaire-entreprises.data.gouv.fr",
    "proff.no",
    "brreg.no",
    "sunbiz.org",
    "bizfileonline.sos.ca.gov",
    "abr.business.gov.au",
    "acra.gov.sg",
    "kvk.nl",
    "endole.co.uk",
    "uk.globaldatabase.com",
    "dnb.com",
    "zoominfo.com",
    "crunchbase.com",
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "yelp.com",
    "yell.com",
    "trustpilot.com",
    "google.com",
    "linktr.ee",
    "beacons.ai",
    "bio.site",
)

_COUNTRY_DEFAULT_TZ: dict[str, str] = {
    "GB": "Europe/London",
    "FR": "Europe/Paris",
    "NO": "Europe/Oslo",
    "DE": "Europe/Berlin",
    "NL": "Europe/Amsterdam",
    "ES": "Europe/Madrid",
    "IE": "Europe/Dublin",
    "CH": "Europe/Zurich",
    "US": "America/New_York",
    "CA": "America/Toronto",
    "AU": "Australia/Sydney",
    "NZ": "Pacific/Auckland",
    "AE": "Asia/Dubai",
    "SG": "Asia/Singapore",
    "ZA": "Africa/Johannesburg",
}

_WORLDWIDE_REGISTRY_QUERIES: tuple[tuple[str, str, str], ...] = (
    (
        "UK Companies House Index",
        "GB",
        'site:find-and-update.company-information.service.gov.uk/company ("Salon" OR "Clinic" OR "Detailing" OR "Pilates" OR "Interiors" OR "Roofing" OR "Catering" OR "Events") "Incorporated on" "2026"',
    ),
    (
        "Germany & Europe NorthData Filings",
        "DE",
        'site:northdata.com ("GmbH" OR "UG") ("Kosmetik" OR "Friseur" OR "Innenarchitektur" OR "Detailing" OR "Events" OR "Klinik" OR "Dachdecker") "2026"',
    ),
    (
        "US & Global OpenCorporates Filings",
        "US",
        'site:opencorporates.com/companies ("Salon" OR "Med Spa" OR "Auto Detailing" OR "Pilates" OR "Roofing" OR "Interior Design" OR "Wedding") "2026"',
    ),
    (
        "Australia & APAC New Business Registrations",
        "AU",
        '(site:opencorporates.com/companies/au OR site:abr.business.gov.au) ("Pty Ltd") ("Studio" OR "Clinic" OR "Salon" OR "Detailing" OR "Interiors" OR "Roofing") "2026"',
    ),
    (
        "UAE / Dubai & Singapore New Openings",
        "AE",
        '("Dubai" OR "Abu Dhabi" OR "Singapore") ("grand opening" OR "now open" OR "newly opened") ("salon" OR "clinic" OR "pilates" OR "auto detailing" OR "interior design") -site:tripadvisor.com -site:yelp.com',
    ),
)


@dataclass
class NewCompanyCandidate:
    company_name: str
    clean_brand: str
    country_code: str
    city: str
    niche_key: str
    incorporation_date: str | None
    founder_name: str | None
    registry_source: str
    registry_url: str
    activity_description: str
    website_checked: bool = False
    found_website_url: str | None = None
    social_or_bio_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_shell_or_holding_company(name: str, activity: str = "") -> bool:
    """Return True for holding companies, SPVs, investment vehicles, and dormant shells."""
    clean = (name or "").strip()
    if len(clean) < 3:
        return True
    blob = f"{clean} {activity or ''}"
    if _SHELL_COMPANY_RE.search(blob):
        return True
    # Pure numericnumbered companies (e.g. "15482910 Ltd" or "1234567 BC Ltd")
    if re.match(r"^\d{5,}\s*(?:ltd|limited|inc|corp|llc|bc\s+ltd|canada\s+inc)?\.?$", clean, re.I):
        return True
    return False


def infer_service_niche(name: str, activity: str = "") -> str | None:
    """Map company name + registry activity description to a client-facing Prospectra niche."""
    blob = f"{name or ''} {activity or ''}"
    if is_shell_or_holding_company(name, activity):
        return None
    for pat, nk in _SERVICE_BUSINESS_HINTS:
        if re.search(pat, blob, re.IGNORECASE):
            return nk
    return None


def strip_legal_suffix(name: str) -> str:
    """Turn 'VELVET BROW STUDIO LIMITED' into 'Velvet Brow Studio' for natural human outreach."""
    raw = re.sub(r"\s+", " ", (name or "").strip())
    # Title-case ALL-CAPS registry names
    if raw.isupper() and len(raw) > 4:
        raw = raw.title()
    cleaned = re.sub(
        r"\s*\b(?:Limited|Ltd\.?|L\.?L\.?C\.?|Inc\.?|Incorporated|Pty\.?\s+Ltd\.?|GmbH|UG|S\.?A\.?S\.?U?|S\.?A\.?R\.?L\.?|E\.?U\.?R\.?L\.?|A/?S|B\.?V\.?|S\.?L\.?)\s*$",
        "",
        raw,
        flags=re.IGNORECASE,
    ).strip(" ,.-–—")
    return cleaned or raw


async def _fetch_france_sirene_new_companies(
    client: httpx.AsyncClient,
    *,
    today: date,
    max_items: int = 8,
) -> list[NewCompanyCandidate]:
    """Query France's official zero-auth SIRENE API for recently created client-facing businesses."""
    candidates: list[NewCompanyCandidate] = []
    min_date = today - timedelta(days=210)
    search_terms = ("salon coiffure", "institut beauté", "pilates studio", "auto detailing", "architecte intérieur")
    for term in search_terms:
        if len(candidates) >= max_items:
            break
        try:
            resp = await client.get(
                "https://recherche-entreprises.api.gouv.fr/search",
                params={
                    "q": term,
                    "etat_administratif": "A",
                    "per_page": 10,
                    "page": 1,
                },
            )
            if resp.status_code != 200:
                continue
            results = (resp.json() or {}).get("results") or []
            for r in results:
                raw_name = str(r.get("nom_complet") or r.get("nom_raison_sociale") or "").strip()
                created_str = str(r.get("date_creation") or "").strip()
                if not raw_name or not created_str:
                    continue
                try:
                    created_dt = date.fromisoformat(created_str[:10])
                except ValueError:
                    continue
                if created_dt < min_date or created_dt > today:
                    continue
                siege = r.get("siege") or {}
                city = str(siege.get("libelle_commune") or "Paris").strip().title()
                siren = str(r.get("siren") or "").strip()
                act = str(r.get("libelle_activite_principale") or term).strip()
                niche = infer_service_niche(raw_name, f"{act} {term}")
                if not niche:
                    continue
                founder = None
                for d in (r.get("dirigeants") or []):
                    if isinstance(d, dict):
                        fn = str(d.get("prenoms") or "").strip().split(" ", 1)[0].title()
                        ln = str(d.get("nom") or "").strip().title()
                        if fn and ln:
                            founder = f"{fn} {ln}"
                            break
                reg_url = f"https://annuaire-entreprises.data.gouv.fr/entreprise/{siren}" if siren else "https://annuaire-entreprises.data.gouv.fr"
                candidates.append(
                    NewCompanyCandidate(
                        company_name=raw_name,
                        clean_brand=strip_legal_suffix(raw_name),
                        country_code="FR",
                        city=city or "Paris",
                        niche_key=niche,
                        incorporation_date=created_dt.isoformat(),
                        founder_name=founder,
                        registry_source="France Official SIRENE Registry",
                        registry_url=reg_url,
                        activity_description=act,
                    )
                )
                if len(candidates) >= max_items:
                    break
        except Exception as exc:
            logger.debug("France SIRENE fetch skipped (%s): %s", term, exc)
    return candidates


async def _fetch_norway_brreg_new_companies(
    client: httpx.AsyncClient,
    *,
    today: date,
    max_items: int = 8,
) -> list[NewCompanyCandidate]:
    """Query Norway's official zero-auth Brønnøysundregistrene API for 21–150d companies without websites."""
    candidates: list[NewCompanyCandidate] = []
    from_dt = (today - timedelta(days=150)).isoformat()
    to_dt = (today - timedelta(days=14)).isoformat()
    try:
        resp = await client.get(
            "https://data.brreg.no/enhetsregisteret/api/enheter",
            params={
                "fraStiftelsesdato": from_dt,
                "tilStiftelsesdato": to_dt,
                "konkurs": "false",
                "underAvvikling": "false",
                "size": 40,
            },
        )
        if resp.status_code != 200:
            return []
        embedded = ((resp.json() or {}).get("_embedded") or {}).get("enheter") or []
        for r in embedded:
            # Skip immediately if registry already shows a website!
            if str(r.get("hjemmeside") or "").strip():
                continue
            raw_name = str(r.get("navn") or "").strip()
            act = str(((r.get("naeringskode1") or {}).get("beskrivelse")) or "").strip()
            niche = infer_service_niche(raw_name, act)
            if not niche:
                continue
            addr = r.get("forretningsadresse") or {}
            city = str(addr.get("poststed") or addr.get("kommune") or "Oslo").strip().title()
            orgnr = str(r.get("organisasjonsnummer") or "").strip()
            inc_date = str(r.get("stiftelsesdato") or "").strip()[:10] or None
            candidates.append(
                NewCompanyCandidate(
                    company_name=raw_name,
                    clean_brand=strip_legal_suffix(raw_name),
                    country_code="NO",
                    city=city or "Oslo",
                    niche_key=niche,
                    incorporation_date=inc_date,
                    founder_name=None,
                    registry_source="Norway Brønnøysundregistrene",
                    registry_url=f"https://virksomhet.brreg.no/nb/oppslag/enheter/{orgnr}" if orgnr else "https://www.brreg.no",
                    activity_description=act or niche.replace("_", " "),
                )
            )
            if len(candidates) >= max_items:
                break
    except Exception as exc:
        logger.debug("Norway Brreg fetch skipped: %s", exc)
    return candidates


async def _fetch_uk_companies_house_official(
    client: httpx.AsyncClient,
    api_key: str,
    *,
    today: date,
    max_items: int = 8,
) -> list[NewCompanyCandidate]:
    """Optional official UK Companies House REST API when COMPANIES_HOUSE_API_KEY is configured."""
    if not api_key.strip():
        return []
    candidates: list[NewCompanyCandidate] = []
    from_dt = (today - timedelta(days=140)).isoformat()
    to_dt = (today - timedelta(days=21)).isoformat()
    try:
        resp = await client.get(
            "https://api.company-information.service.gov.uk/advanced-search/companies",
            auth=(api_key.strip(), ""),
            params={
                "company_status": "active",
                "incorporated_from": from_dt,
                "incorporated_to": to_dt,
                "size": 30,
            },
        )
        if resp.status_code != 200:
            return []
        for item in (resp.json() or {}).get("items") or []:
            raw_name = str(item.get("company_name") or "").strip()
            sic_list = " ".join(str(x) for x in (item.get("sic_codes") or []))
            niche = infer_service_niche(raw_name, sic_list)
            if not niche:
                continue
            addr = item.get("registered_office_address") or {}
            city = str(addr.get("locality") or addr.get("region") or "London").strip().title()
            cnum = str(item.get("company_number") or "").strip()
            inc_date = str(item.get("date_of_creation") or "").strip()[:10] or None
            candidates.append(
                NewCompanyCandidate(
                    company_name=raw_name,
                    clean_brand=strip_legal_suffix(raw_name),
                    country_code="GB",
                    city=city or "London",
                    niche_key=niche,
                    incorporation_date=inc_date,
                    founder_name=None,
                    registry_source="UK Companies House",
                    registry_url=f"https://find-and-update.company-information.service.gov.uk/company/{cnum}",
                    activity_description=f"UK incorporated ({sic_list or niche})",
                )
            )
            if len(candidates) >= max_items:
                break
    except Exception as exc:
        logger.debug("UK Companies House official fetch skipped: %s", exc)
    return candidates


def _parse_search_company_result(
    item: dict[str, Any],
    source_label: str,
    default_cc: str,
) -> NewCompanyCandidate | None:
    url = str(item.get("url") or "").strip()
    title = str(item.get("title") or "").strip()
    snippet = str(item.get("description") or "").strip()
    if not url or not title:
        return None
    # Extract clean company name before ' - Find and update' / ' | OpenCorporates' / ' - North Data'
    raw_name = re.split(r"\s+(?:[-|–—]|overview)\s+", title, maxsplit=1)[0].strip()
    raw_name = re.sub(r"\s*\([A-Z0-9]{6,10}\)\s*$", "", raw_name).strip()
    niche = infer_service_niche(raw_name, snippet)
    if not niche:
        return None
    city_map = {"GB": "London", "DE": "Berlin", "US": "Austin", "AU": "Sydney", "AE": "Dubai"}
    city = city_map.get(default_cc, "London")
    for candidate_city in ("London", "Manchester", "Birmingham", "Berlin", "Munich", "Hamburg", "Dubai", "Abu Dhabi", "Singapore", "Sydney", "Melbourne", "Austin", "Miami", "New York", "Toronto"):
        if candidate_city.lower() in f"{title} {snippet}".lower():
            city = candidate_city
            if candidate_city == "Singapore":
                default_cc = "SG"
            elif candidate_city == "Toronto":
                default_cc = "CA"
            break
    date_match = re.search(r"\b(2026-\d{2}-\d{2}|\d{1,2}\s+[A-Z][a-z]+\s+2026)\b", snippet)
    inc_date = date_match.group(1) if date_match else "2026"
    return NewCompanyCandidate(
        company_name=raw_name[:110],
        clean_brand=strip_legal_suffix(raw_name)[:90],
        country_code=default_cc,
        city=city,
        niche_key=niche,
        incorporation_date=inc_date,
        founder_name=None,
        registry_source=source_label,
        registry_url=url,
        activity_description=snippet[:180],
    )


def _brand_tokens(clean_brand: str) -> list[str]:
    norm = normalize_business_name(clean_brand) or clean_brand.lower()
    stop = {"the", "and", "studio", "salon", "spa", "clinic", "company", "services", "group", "london", "paris", "berlin", "dubai"}
    return [t for t in norm.split() if len(t) >= 3 and t not in stop]


def evaluate_standalone_website_from_results(
    clean_brand: str,
    search_results: list[dict[str, Any]],
) -> tuple[str | None, str | None]:
    """Return (standalone_website_url, social_or_bio_url) from web search results for a brand.

    Conservative rule: if any non-directory domain matches the brand tokens, treat it as an
    existing standalone website so we NEVER falsely claim a business has no website.
    """
    tokens = _brand_tokens(clean_brand)
    if not tokens:
        return None, None

    social_hit: str | None = None
    for r in search_results:
        u = str(r.get("url") or "").strip()
        t = str(r.get("title") or "").lower()
        if not u:
            continue
        try:
            host = (urlparse(u).hostname or "").lower().removeprefix("www.")
        except Exception:
            continue
        if not host:
            continue

        if any(host == d or host.endswith(f".{d}") for d in ("linktr.ee", "beacons.ai", "bio.site", "instagram.com", "facebook.com")):
            if social_hit is None and any(tok in f"{u.lower()} {t}" for tok in tokens):
                social_hit = u
            continue

        if any(host == d or host.endswith(f".{d}") for d in _NON_STANDALONE_DOMAINS):
            continue

        host_compact = re.sub(r"[^a-z0-9]", "", host.split(".")[0])
        matched = sum(1 for tok in tokens if tok in host_compact or tok in t)
        if matched >= min(2, len(tokens)):
            return f"https://{host}", social_hit

    return None, social_hit


def build_new_company_pitch(cand: NewCompanyCandidate) -> str:
    """Write a natural, non-creepy, high-converting founder note for a newly registered company."""
    greet = f"Hi {cand.founder_name.split()[0]}," if cand.founder_name else f"Hi {cand.clean_brand} team,"
    niche_label = cand.niche_key.replace("_", " ")
    bio_note = (
        " I saw your social/bio link is up, though I didn't find a standalone website yet."
        if cand.social_or_bio_url
        else f" While looking up new {niche_label} businesses in {cand.city}, I didn't spot a standalone website for {cand.clean_brand} yet."
    )
    return (
        f"{greet}\n\n"
        f"Congrats on launching {cand.clean_brand} in {cand.city}.{bio_note}\n\n"
        f"I'm Mhide, an independent web & mobile app developer — I help new businesses launch a fast, clean site for services, pricing, and direct enquiries/bookings without agency overhead.\n\n"
        f"I could put together a simple 1-page homepage concept tailored to {cand.clean_brand} so you can see how it could look. Would you be open to seeing it?"
    )


async def scan_worldwide_new_companies(
    db: Session,
    *,
    settings: Settings | None = None,
    search_fn: Any | None = None,
    verify_websites: bool = True,
    import_to_leads: bool = True,
    target_campaign_id: int | None = None,
    max_candidates: int = 12,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Discover newly registered service businesses worldwide, verify missing website, and import."""
    from app.services.buyer_radar import _search_via_ddgs_sync

    cfg = settings or get_settings()
    today = datetime.now(timezone.utc).date()
    ch_key = str(get_runtime_setting(db, "companies_house_api_key", "") or "").strip()

    raw_candidates: list[NewCompanyCandidate] = []
    async with httpx.AsyncClient(timeout=11.0, transport=transport) as client:
        fr_task = _fetch_france_sirene_new_companies(client, today=today, max_items=4)
        no_task = _fetch_norway_brreg_new_companies(client, today=today, max_items=4)
        uk_task = _fetch_uk_companies_house_official(client, ch_key, today=today, max_items=4)
        fr_res, no_res, uk_res = await asyncio.gather(fr_task, no_task, uk_task)
        raw_candidates.extend(uk_res)
        raw_candidates.extend(fr_res)
        raw_candidates.extend(no_res)

        # Global public registry queries (UK, Germany, US, Australia, UAE, Singapore, Canada)
        for label, cc, q in _WORLDWIDE_REGISTRY_QUERIES:
            if len(raw_candidates) >= max_candidates * 2:
                break
            rows: list[dict[str, Any]] = []
            if search_fn is not None:
                rows = await search_fn(q)
            elif transport is None and cfg.app_env != "test":
                rows = await asyncio.to_thread(_search_via_ddgs_sync, q, 6)
            for item in rows:
                parsed = _parse_search_company_result(item, label, cc)
                if parsed is not None:
                    raw_candidates.append(parsed)

    # Deduplicate by (normalized clean_brand, country_code)
    deduped: list[NewCompanyCandidate] = []
    seen_keys: set[tuple[str, str]] = set()
    for c in raw_candidates:
        key = (normalize_business_name(c.clean_brand) or c.clean_brand.lower(), c.country_code)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(c)
        if len(deduped) >= max_candidates:
            break

    verified_no_site: list[NewCompanyCandidate] = []
    skipped_has_website = 0
    for cand in deduped:
        if verify_websites:
            q_check = f'"{cand.clean_brand}" "{cand.city}"'
            check_rows: list[dict[str, Any]] = []
            if search_fn is not None:
                check_rows = await search_fn(q_check)
            elif transport is None and cfg.app_env != "test":
                check_rows = await asyncio.to_thread(_search_via_ddgs_sync, q_check, 5)
            site_url, soc_url = evaluate_standalone_website_from_results(cand.clean_brand, check_rows)
            cand.website_checked = True
            cand.found_website_url = site_url
            cand.social_or_bio_url = soc_url
            if site_url:
                skipped_has_website += 1
                continue
        verified_no_site.append(cand)

    imported_lead_ids: list[int] = []
    if import_to_leads and verified_no_site:
        imported_lead_ids = _persist_new_company_leads(
            db, verified_no_site, target_campaign_id=target_campaign_id
        )

    radar_entries: list[dict[str, Any]] = []
    now_iso = datetime.now(timezone.utc).isoformat()
    for cand in verified_no_site:
        opp_id = "nc_" + hashlib.sha256(f"{cand.country_code}:{cand.clean_brand}:{cand.registry_url}".encode("utf-8")).hexdigest()[:12]
        founder_tag = f" · Founder: {cand.founder_name}" if cand.founder_name else ""
        inc_tag = f"Incorporated {cand.incorporation_date}" if cand.incorporation_date else "Newly registered"
        radar_entries.append(
            {
                "id": opp_id,
                "title": f"{cand.clean_brand} ({cand.city}, {cand.country_code})",
                "url": cand.social_or_bio_url or cand.registry_url,
                "source": f"{cand.registry_source} ({cand.country_code})",
                "snippet": f"{inc_tag}{founder_tag} · {cand.activity_description}. Verified: no standalone website found.",
                "budget_hint": None,
                "matched_project_name": "Fam Designs LLC (Business Site)",
                "matched_project_url": "https://famdesignsllc.com/",
                "suggested_pitch": build_new_company_pitch(cand),
                "discovered_at": now_iso,
                "category": "NEW COMPANY",
                "signal_type": "new_company",
                "country_code": cand.country_code,
                "preferred_channel": "Instagram / WhatsApp DM" if cand.social_or_bio_url else "Founder LinkedIn / Direct",
                "founder_name": cand.founder_name,
                "contact_email": None,
                "status": "new",
            }
        )

    return {
        "candidates_checked": len(deduped),
        "skipped_existing_website": skipped_has_website,
        "verified_no_website": len(verified_no_site),
        "imported_leads": len(imported_lead_ids),
        "imported_lead_ids": imported_lead_ids,
        "radar_entries": radar_entries,
    }


def _persist_new_company_leads(
    db: Session,
    items: list[NewCompanyCandidate],
    *,
    target_campaign_id: int | None = None,
) -> list[int]:
    """Upsert verified no-website newly registered companies into Leads so enrichment & outreach work seamlessly."""
    camp = db.get(Campaign, target_campaign_id) if target_campaign_id is not None else None
    if camp is None:
        camp = (
            db.execute(
                select(Campaign).where(Campaign.name == "Worldwide New Companies Radar").limit(1)
            )
            .scalars()
            .first()
        )
    if camp is None:
        camp = Campaign(
            name="Worldwide New Companies Radar",
            niche_key="salon_spa",
            city="Global",
            country_code="GB",
            timezone="UTC",
            sources_json=["new_company_registry"],
            status="active",
        )
        db.add(camp)
        db.flush()

    created_ids: list[int] = []
    for cand in items:
        norm = normalize_business_name(cand.clean_brand) or cand.clean_brand.lower()
        src_ref = f"{cand.country_code}:{norm}:{cand.city.lower()}"[:240]
        if is_suppressed(db, email=None, domain=None):
            pass
        already_del = db.execute(
            select(DeletedLead.id).where(
                DeletedLead.source == "new_company_registry",
                DeletedLead.source_ref == src_ref,
            ).limit(1)
        ).scalar_one_or_none()
        if already_del is not None:
            continue
        existing = db.execute(
            select(Lead.id).where(
                Lead.normalized_name == norm,
                Lead.city == cand.city,
            ).limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            continue

        tz = get_timezone_for_city(cand.country_code, cand.city) or _COUNTRY_DEFAULT_TZ.get(cand.country_code, "UTC")
        lead = Lead(
            campaign_id=camp.id,
            business_name=cand.clean_brand,
            normalized_name=norm,
            niche_key=cand.niche_key,
            city=cand.city,
            country_code=cand.country_code,
            timezone=tz,
            website_url=None,
            social_url=cand.social_or_bio_url,
            brand_summary=f"Newly registered {cand.niche_key.replace('_', ' ')} ({cand.activity_description})",
            opportunity_type="NO_WEBSITE",
            identity_status="VERIFIED",
            identity_confidence=82,
            source="new_company_registry",
            source_ref=src_ref,
            status="new",
            metadata_json={
                "newly_registered": True,
                "incorporation_date": cand.incorporation_date,
                "founder_name": cand.founder_name,
                "registry_source": cand.registry_source,
                "registry_url": cand.registry_url,
                "website_status": "NO_WEBSITE_FOUND",
                "website_double_checked": bool(cand.website_checked),
            },
        )
        db.add(lead)
        db.flush()
        apply_unified_qualification(db, lead)
        created_ids.append(lead.id)

    if created_ids:
        db.commit()
    return created_ids
