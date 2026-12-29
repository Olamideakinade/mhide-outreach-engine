"""Automatic public contact enrichment (zero-key Clearbit suggest + optional Brave/Google CSE)."""

from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

import httpx

from app.adapters.search_api import SearchAPIAdapter
from app.services.normalization import (
    extract_root_domain,
    normalize_business_name,
    split_website_and_social,
)
from app.services.scanner import (
    CORPORATE_CHAIN_DOMAINS,
    is_domain_country_compatible,
    is_generic_facility_name,
)

logger = logging.getLogger(__name__)

CLEARBIT_SUGGEST_URL = "https://autocomplete.clearbit.com/v1/companies/suggest"

_FREE_AND_ISP_EMAIL_DOMAINS: set[str] = {
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "yahoo.co.uk",
    "outlook.com",
    "hotmail.com",
    "hotmail.co.uk",
    "live.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "proton.me",
    "protonmail.com",
    "btconnect.com",
    "btinternet.com",
    "sky.com",
    "virginmedia.com",
    "comcast.net",
    "att.net",
    "verizon.net",
    "sbcglobal.net",
    "cox.net",
    "bellsouth.net",
    "earthlink.net",
    "ymail.com",
    "msn.com",
    "optusnet.com.au",
    "bigpond.com",
    "bigpond.net.au",
    "tpg.com.au",
    "iinet.net.au",
    "internode.on.net",
    "shaw.ca",
    "rogers.com",
    "bell.net",
    "telus.net",
    "sympatico.ca",
    "gmx.de",
    "web.de",
    "t-online.de",
    "orange.fr",
    "wanadoo.fr",
    "free.fr",
    "libero.it",
    "virgilio.it",
    "qq.com",
    "163.com",
    "126.com",
    "naver.com",
    "daum.net",
}


def infer_website_from_email(
    email: str | None, country_code: str = ""
) -> tuple[str | None, str | None]:
    """Infer a candidate brand website from a custom non-free email domain."""
    if not email or "@" not in email:
        return None, None
    domain = email.strip().lower().rsplit("@", 1)[-1]
    if not domain or "." not in domain:
        return None, None
    root = extract_root_domain(domain)
    if not root:
        return None, None
    if root in _FREE_AND_ISP_EMAIL_DOMAINS or domain in _FREE_AND_ISP_EMAIL_DOMAINS:
        return None, None
    if _is_chain_domain(root):
        return None, None
    if country_code and not is_domain_country_compatible(root, country_code):
        return None, None
    return f"https://{root}", root


async def _is_candidate_website_live(
    url: str,
    *,
    timeout_seconds: float = 6.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> bool:
    """Quickly check whether an inferred website domain responds to HTTP."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MhideSiteAudit/0.1)"}
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=True,
            headers=headers,
            transport=transport,
        ) as client:
            resp = await client.get(url)
            return resp.status_code < 500
    except httpx.HTTPError:
        # Try HTTP fallback if HTTPS handshake failed
        if url.startswith("https://"):
            http_url = "http://" + url[len("https://") :]
            try:
                async with httpx.AsyncClient(
                    timeout=timeout_seconds,
                    follow_redirects=True,
                    headers=headers,
                    verify=False,
                    transport=transport,
                ) as client:
                    resp = await client.get(http_url)
                    return resp.status_code < 500
            except httpx.HTTPError:
                return False
        return False


async def discover_verified_website(
    business_name: str,
    city: str,
    country_code: str = "",
    *,
    existing_emails: list[str] | None = None,
    search_adapter: SearchAPIAdapter | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    verify_live: bool = True,
) -> tuple[str | None, str | None, str | None]:
    """Multi-strategy website discovery before ever assuming a business has no site.

    Strategy order:
      1. Custom non-free email domain inference (e.g. info@brand.com -> https://brand.com)
      2. Configured Search API (Brave / Google CSE) official website lookup
      3. Free zero-key Clearbit domain suggestion

    Returns (website_url, root_domain, discovery_source).
    """
    if is_generic_facility_name(business_name):
        return None, None, None

    # 1. Custom email domain inference
    for em in existing_emails or []:
        site, root = infer_website_from_email(em, country_code=country_code)
        if site and root:
            if not verify_live or await _is_candidate_website_live(site, transport=transport):
                return site, root, "email_domain"

    # 2. Search API official website lookup
    active_search = search_adapter or SearchAPIAdapter()
    if active_search.is_configured:
        site, root = await active_search.find_business_website(
            business_name, city, country_code=country_code
        )
        if (
            site
            and root
            and not _is_chain_domain(root)
            and (not country_code or is_domain_country_compatible(root, country_code))
        ):
            return site, root, "search_api"

    # 3. Clearbit domain suggestion
    site, root = await lookup_domain_clearbit(
        business_name, country_code=country_code, transport=transport
    )
    if site and root:
        return site, root, "clearbit"

    return None, None, None


_THIRD_PARTY_DIRECTORY_DOMAINS: set[str] = {
    "doctify.com", "zocdoc.com", "healthgrades.com", "vitals.com", "webmd.com",
    "practo.com", "vezeeta.com", "medarabia.com", "fresha.com", "treatwell.co.uk",
    "vagaro.com", "booksy.com", "styleseat.com", "mindbodyonline.com", "classpass.com",
    "groupon.com", "trustpilot.com", "yelp.com", "tripadvisor.com", "yellowpages.com",
    "yell.com", "checkatrade.com", "bark.com", "houzz.com", "angi.com",
    "homeadvisor.com", "thumbtack.com", "bbb.org", "mapquest.com", "foursquare.com",
    "cylex.us.com", "manta.com", "chamberofcommerce.com", "birdeye.com",
}


def _is_chain_domain(root_domain: str | None) -> bool:
    if not root_domain:
        return False
    root = root_domain.lower().removeprefix("www.")
    if root in _THIRD_PARTY_DIRECTORY_DOMAINS or any(
        root.endswith(f".{d}") for d in _THIRD_PARTY_DIRECTORY_DOMAINS
    ):
        return True
    return root in CORPORATE_CHAIN_DOMAINS or any(
        root.endswith(f".{d}") for d in CORPORATE_CHAIN_DOMAINS
    )


_GENERIC_NICHE_CITY_TOKENS: set[str] = {
    "dental", "dentist", "dentistry", "orthodontics", "medical", "health", "care",
    "family", "cosmetic", "spa", "medspa", "beauty", "salon", "hair", "nails", "nail",
    "barber", "fitness", "gym", "pilates", "yoga", "roofing", "roofer", "plumbing",
    "plumber", "hvac", "heating", "accounting", "accountant", "tax", "law", "legal",
    "attorney", "hotel", "boutique", "restaurant", "cafe", "interior", "design",
    "architects", "austin", "texas", "london", "dubai", "toronto", "miami", "sydney",
    "melbourne", "brisbane", "amsterdam", "berlin", "paris", "new", "york", "chicago",
    "dallas", "houston", "seattle", "boston", "atlanta", "denver", "phoenix",
}


def _name_tokens(name: str) -> set[str]:
    norm = normalize_business_name(name)
    stop = {"the", "and", "of", "in", "at", "for", "inc", "llc", "ltd", "pc", "clinic", "studio", "center", "centre", "group"}
    return {t for t in norm.split() if len(t) >= 3 and t not in stop}


def _names_match_strongly(
    target_name: str, candidate_name: str, candidate_domain: str = ""
) -> bool:
    """Require distinctive brand token overlap so generic niche/city words never cross-attach competitors."""
    t_norm = normalize_business_name(target_name)
    c_norm = normalize_business_name(candidate_name)
    if not t_norm or not c_norm:
        return False
    if t_norm == c_norm:
        return True
    t_toks = _name_tokens(target_name)
    c_toks = _name_tokens(candidate_name)
    if not t_toks or not c_toks:
        return False
    overlap_toks = t_toks & c_toks
    overlap = len(overlap_toks)
    distinct_target = t_toks - _GENERIC_NICHE_CITY_TOKENS
    distinct_overlap = overlap_toks - _GENERIC_NICHE_CITY_TOKENS
    if distinct_target:
        if not distinct_overlap:
            return False
    else:
        # Purely generic/city name (e.g. "Austin Family Dental"): require ALL target tokens to match!
        if not t_toks.issubset(c_toks):
            return False
    if candidate_domain:
        dom_label = re.sub(r"[^a-z0-9]", "", candidate_domain.split(".", 1)[0].lower())
        if distinct_overlap and not any(tok in dom_label for tok in distinct_overlap if len(tok) >= 4):
            # Require either domain label confirmation or ALL target tokens present in candidate name
            if not t_toks.issubset(c_toks):
                return False
    return overlap >= 2 or (len(t_toks) == 1 and overlap == 1 and len(next(iter(t_toks))) >= 6)


async def lookup_domain_clearbit(
    business_name: str,
    *,
    country_code: str = "",
    timeout_seconds: float = 6.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str | None, str | None]:
    """Use Clearbit's free public company autocomplete to find a matching website domain."""
    clean_query = (business_name or "").strip()
    if len(clean_query) < 3 or is_generic_facility_name(clean_query):
        return None, None
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds, transport=transport
        ) as client:
            resp = await client.get(CLEARBIT_SUGGEST_URL, params={"query": clean_query})
            if resp.status_code != 200:
                return None, None
            items = resp.json()
            if not isinstance(items, list):
                return None, None
            for item in items:
                if not isinstance(item, dict):
                    continue
                cand_name = str(item.get("name") or "")
                cand_domain = str(item.get("domain") or "").strip().lower()
                if not cand_domain or "." not in cand_domain:
                    continue
                if _names_match_strongly(clean_query, cand_name, cand_domain):
                    site, root, _social = split_website_and_social(f"https://{cand_domain}")
                    if not site or not root:
                        continue
                    if _is_chain_domain(root):
                        continue
                    if country_code and not is_domain_country_compatible(root, country_code):
                        continue
                    return site, root
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("Clearbit lookup skipped for '%s': %s", business_name, exc)
    return None, None


async def enrich_missing_contact_channels(
    business_name: str,
    city: str,
    *,
    has_website: bool,
    country_code: str = "",
    search_adapter: SearchAPIAdapter | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[list[str], str | None]:
    """Automatically search official configured APIs + public Clearbit suggest.

    Returns (discovered_emails, discovered_website_url).
    """
    if is_generic_facility_name(business_name):
        return [], None

    emails: list[str] = []
    discovered_site: str | None = None

    # 1. Configured official Search API (Brave Search or Google Custom Search)
    active_search = search_adapter or SearchAPIAdapter()
    if active_search.is_configured:
        found_emails, found_site = await active_search.find_public_emails_for_business(
            business_name, city, country_code=country_code
        )
        for em in found_emails:
            dom = em.rsplit("@", 1)[-1].lower() if "@" in em else ""
            if _is_chain_domain(dom):
                continue
            if country_code and not is_domain_country_compatible(dom, country_code):
                continue
            emails.append(em)
        if found_site and not has_website:
            site_root = extract_root_domain(urlparse(found_site).hostname or "")
            if (
                site_root
                and not _is_chain_domain(site_root)
                and (not country_code or is_domain_country_compatible(site_root, country_code))
            ):
                discovered_site = found_site

    # 2. Free zero-key Clearbit domain suggestion if website is still missing
    if not has_website and not discovered_site:
        site, _root = await lookup_domain_clearbit(
            business_name, country_code=country_code, transport=transport
        )
        if site:
            discovered_site = site

    return emails, discovered_site
