"""Website qualification scanner, PageSpeed Insights client, and Need Scorer (0-100)."""

from __future__ import annotations

import asyncio
import logging
import re
import ssl
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Campaign, Lead, WebsiteAudit
from app.services.normalization import extract_root_domain, is_social_or_linkbio_domain

logger = logging.getLogger(__name__)

PAGESPEED_API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

# Major corporate chains / franchises unlikely to hire an independent web freelancer.
CORPORATE_CHAIN_DOMAINS: set[str] = {
    "marriott.com",
    "hilton.com",
    "ihg.com",
    "hyatt.com",
    "accor.com",
    "all.accor.com",
    "choicehotels.com",
    "wyndhamhotels.com",
    "radissonhotels.com",
    "radissonblu-edwardian.com",
    "bestwestern.com",
    "fourseasons.com",
    "ritzcarlton.com",
    "premierinn.com",
    "travelodge.co.uk",
    "holidayinn.com",
    "ibis.com",
    "novotel.com",
    "airbnb.com",
    "booking.com",
    "expedia.com",
    "mcdonalds.com",
    "starbucks.com",
    "subway.com",
    "kfc.com",
    "dominos.com",
    "pizzahut.com",
    "burgerking.com",
    "chipotle.com",
    "aspendental.com",
    "heartland.com",
    "bupa.co.uk",
    "mydentist.co.uk",
    "specsavers.co.uk",
    "boots.com",
    "cvs.com",
    "walgreens.com",
    "walmart.com",
    "target.com",
    "costco.com",
    "homedepot.com",
    "lowes.com",
    "remax.com",
    "century21.com",
    "kw.com",
    "coldwellbanker.com",
    "savills.co.uk",
    "rightmove.co.uk",
    "knightfrank.co.uk",
    "lafitness.com",
    "planetfitness.com",
    "equinox.com",
    "goldsgym.com",
    "anytimefitness.com",
    "24hourfitness.com",
    "crunch.com",
    "orangetheory.com",
    "affordabledentures.com",
    "sallybeauty.com",
    "clubpilates.com",
    "purebarre.com",
    "f45training.com",
    "barrys.com",
    "snapfitness.com",
    "europeanwaxcenter.com",
    "massageenvy.com",
    "handandstone.com",
    "supercuts.com",
    "greatclips.com",
    "sportclips.com",
    "hrblock.com",
    "jacksonhewitt.com",
    "libertytax.com",
    "deloitte.com",
    "pwc.com",
    "ey.com",
    "kpmg.com",
    "grantthornton.com",
    "bdo.com",
    "soulcycle.com",
    "corepoweryoga.com",
    "solidcore.co",
    "stretchlab.com",
    "drybarshops.com",
    "pacificdentalservices.com",
    "westerndental.com",
    "gentledental.com",
}

_SOCIAL_LINK_RE = re.compile(
    r"https?://(?:www\.)?(?:instagram\.com|facebook\.com)/(?!sharer|intent|dialog|plugins|share)[A-Za-z0-9._\-]{2,60}/?",
    re.IGNORECASE,
)

_CORPORATE_CHAIN_NAME_RE = re.compile(
    r"\b(?:marriott|hilton|holiday inn|hampton inn|courtyard by|sheraton|westin|"
    r"hyatt|ibis|novotel|mercure|sofitel|best western|premier inn|travelodge|"
    r"radisson|ramada|la quinta|motel 6|days inn|super 8|comfort inn|quality inn|"
    r"oyo|intercontinental|crowne plaza|doubletree|embassy suites|ritz[- ]carlton|"
    r"four seasons|mcdonald'?s|starbucks|subway|burger king|kfc|domino'?s|"
    r"pizza hut|aspen dental|bupa|specsavers|walmart|cvs|walgreens|"
    r"la fitness|planet fitness|anytime fitness|gold'?s gym|equinox|orangetheory|"
    r"club pilates|pure barre|f45|snap fitness|massage envy|hand & stone|"
    r"european wax center|supercuts|great clips|sport clips|brident|affordable dentures|"
    r"h&r block|jackson hewitt|liberty tax|deloitte|kpmg|pricewaterhouse|ernst & young|"
    r"soulcycle|corepower yoga|solidcore|stretchlab|drybar|burn boot camp|9round|"
    r"western dental|gentle dental|pacific dental|heartland dental|fitness connection|"
    r"toni\s*&\s*guy|rush hair|headmasters|keller williams|re/max|century 21|coldwell banker|"
    r"dental hospital|general hospital|medical university|state university|public school|"
    r"dental association|medical association|ministry of|department of|city council|"
    r"nhs dental|nhs trust|united real estate)\b",
    re.IGNORECASE,
)

_GENERIC_FACILITY_NAME_RE = re.compile(
    r"^(?:office|gym|fitness|clinic|dental|dentist|salon|spa|hotel|restaurant|studio|"
    r"barber|plumber|roofer|lawyer|accountant|tax|beauty|massage|pilates|yoga|"
    r"office\s*/\s*gym|gym\s*/\s*office|fitness\s*(?:center|centre|room)|"
    r"resident\s*gym|apartment\s*gym|hotel\s*gym|clubhouse|reception|lobby|"
    r"private\s*office|leasing\s*office|management\s*office|business\s*center)$",
    re.IGNORECASE,
)

# Standard 2-letter country-code TLDs that strongly imply a specific country.
_STRICT_CCTLDS: dict[str, str] = {
    "uk": "GB",
    "gb": "GB",
    "ca": "CA",
    "au": "AU",
    "nz": "NZ",
    "de": "DE",
    "fr": "FR",
    "es": "ES",
    "it": "IT",
    "nl": "NL",
    "be": "BE",
    "at": "AT",
    "ch": "CH",
    "se": "SE",
    "dk": "DK",
    "no": "NO",
    "fi": "FI",
    "ie": "IE",
    "pt": "PT",
    "pl": "PL",
    "cz": "CZ",
    "hu": "HU",
    "ro": "RO",
    "gr": "GR",
    "lt": "LT",
    "lv": "LV",
    "ee": "EE",
    "lu": "LU",
    "tr": "TR",
    "ru": "RU",
    "ua": "UA",
    "br": "BR",
    "mx": "MX",
    "ar": "AR",
    "cl": "CL",
    "za": "ZA",
    "ng": "NG",
    "ke": "KE",
    "gh": "GH",
    "eg": "EG",
    "ma": "MA",
    "ae": "AE",
    "sa": "SA",
    "qa": "QA",
    "il": "IL",
    "in": "IN",
    "sg": "SG",
    "hk": "HK",
    "jp": "JP",
    "kr": "KR",
    "my": "MY",
    "th": "TH",
    "ph": "PH",
    "id": "ID",
    "cn": "CN",
    "tw": "TW",
    "vn": "VN",
}

_FREE_WEBMAIL_SET = {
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
}


_GENERIC_BRAND_STOPWORDS = {
    "the", "and", "for", "with", "inc", "llc", "ltd", "corp", "plc", "group",
    "company", "services", "service", "solutions", "center", "centre", "clinic",
    "clinics", "dental", "dentist", "dentistry", "orthodontics", "medical",
    "health", "care", "family", "cosmetic", "spa", "medspa", "beauty", "salon",
    "hair", "nails", "nail", "barber", "barbershop", "studio", "fitness", "gym",
    "pilates", "yoga", "boot", "camp", "training", "roofing", "roofer", "roofers",
    "contractors", "contractor", "construction", "plumbing", "plumber", "hvac",
    "heating", "cooling", "accounting", "accountants", "accountant", "tax",
    "advisors", "law", "legal", "attorneys", "firm", "hotel", "boutique",
    "interior", "design", "architects", "architecture", "restaurant", "cafe",
    "austin", "texas", "london", "dubai", "toronto", "new", "york", "miami",
    "sydney", "melbourne", "brisbane", "amsterdam", "berlin", "paris", "best",
    "top", "premier", "professional", "local", "city", "metro",
}

_LISTICLE_OR_JUNK_TITLE_RE = re.compile(
    r"(?:^\s*(?:top|best)\s+\d*\s*(?:roof|dent|med|law|account|plumb|gym|salon|spa|clinic|hotel|interior)|"
    r"\b(?:top\s+\d+\s+best|reviews\s*-\s*yelp|yellow\s*pages|directory|wikipedia|"
    r"conference|symposium|(?:annual|world|international|medical|dental)\s+congress|medicine and plastic surgery in)\b)",
    re.IGNORECASE,
)

_BOT_CHALLENGE_MARKERS = (
    "just a moment...",
    "checking your browser before accessing",
    "verify you are human",
    "cf-browser-verification",
    "cf-chl-bypass",
    "attention required! | cloudflare",
    "ddos protection by cloudflare",
    "sucuri website firewall",
    "enable javascript and cookies to continue",
    "pardon our interruption",
)


def is_listicle_or_directory_name(name: str | None) -> bool:
    """Return True if a discovered lead name is actually an SEO article, directory, or conference."""
    cleaned = (name or "").strip()
    if not cleaned:
        return True
    return bool(_LISTICLE_OR_JUNK_TITLE_RE.search(cleaned))


def _distinctive_brand_tokens(business_name: str | None) -> list[str]:
    tokens = re.findall(r"[a-z0-9]{3,}", (business_name or "").lower())
    distinct = [t for t in tokens if len(t) >= 4 and t not in _GENERIC_BRAND_STOPWORDS]
    if distinct:
        return distinct
    return [t for t in tokens if len(t) >= 3 and t not in {"the", "and", "inc", "llc", "ltd"}]


def is_email_plausibly_owned_by_lead(
    lead: Lead,
    email: str | None,
    *,
    source: str = "website",
) -> bool:
    """Prevent attaching a competitor's or directory's email to the wrong business."""
    if not email or "@" not in email:
        return False
    local, dom = email.strip().lower().split("@", 1)
    dom = dom.removeprefix("www.")
    email_root = extract_root_domain(dom) or dom
    lead_root = extract_root_domain(lead.root_domain or "") if lead.root_domain else ""

    # 1. Free webmail (gmail, yahoo, outlook, etc.)
    if email_root in _FREE_WEBMAIL_SET or dom in _FREE_WEBMAIL_SET:
        if source in ("website", "manual", "osm", "overpass", "nominatim"):
            return True
        # From web search snippets: require local-part to match at least one distinctive brand token
        tokens = _distinctive_brand_tokens(lead.business_name)
        if not tokens:
            return False
        local_compact = re.sub(r"[^a-z0-9]", "", local)
        return any(tok in local_compact for tok in tokens)

    # 2. Custom domain when the lead ALSO has a known website domain
    if lead_root and ".business.site" not in lead_root:
        if email_root == lead_root:
            return True
        # Different custom domains! Only allow if BOTH the email domain and business name share a unique brand token
        tokens = [
            t for t in re.findall(r"[a-z0-9]{4,}", (lead.business_name or "").lower())
            if t not in _GENERIC_BRAND_STOPWORDS
        ]
        email_label = re.sub(r"[^a-z0-9]", "", email_root.split(".", 1)[0])
        lead_label = re.sub(r"[^a-z0-9]", "", lead_root.split(".", 1)[0])
        if tokens and any(t in email_label and t in lead_label for t in tokens):
            return True
        return False

    # 3. Custom domain when the lead has NO website yet
    if source in ("manual", "osm", "overpass", "nominatim", "website"):
        return True
    tokens = _distinctive_brand_tokens(lead.business_name)
    email_blob = re.sub(r"[^a-z0-9]", "", local + email_root.split(".", 1)[0])
    return bool(tokens) and any(tok in email_blob for tok in tokens)


def is_generic_facility_name(name: str | None) -> bool:
    """Return True if an OSM business name is a generic label (e.g., 'Office/Gym')."""
    cleaned = (name or "").strip()
    if len(cleaned) < 2:
        return True
    return bool(_GENERIC_FACILITY_NAME_RE.match(cleaned))


def is_domain_country_compatible(domain: str | None, country_code: str | None) -> bool:
    """Return False if domain uses a strict country TLD that conflicts with the lead's country."""
    if not domain or not country_code:
        return True
    dom = domain.strip().lower().removeprefix("www.")
    if "." not in dom:
        return True
    tld = dom.rsplit(".", 1)[-1]
    expected_cc = _STRICT_CCTLDS.get(tld)
    if expected_cc is None:
        return True
    return expected_cc == country_code.strip().upper()


def classify_lead_situation(lead: Lead) -> tuple[str, str]:
    """Return (situation_code, short_human_label) for UI badges & filtering."""
    audit = lead.audit
    meta = lead.metadata_json or {}
    if meta.get("mobile_app_opportunity") or lead.opportunity_type == "MOBILE_APP_OPPORTUNITY":
        return "mobile_app", "Mobile App Candidate"
    if meta.get("marketplace_commission_trap") and not lead.website_url:
        plat = str(meta.get("marketplace_platform") or "Marketplace")
        return "marketplace_trap", f"{plat} Booking Only"
    if not lead.website_url:
        if lead.social_url:
            return "social_only", "Social Only"
        return "no_website", "No Website"
    if meta.get("urgent_sniper_target"):
        return "urgent_broken", "Urgent Broken Site"
    if audit is not None:
        if audit.redirects_to_social:
            return "social_only", "Redirects to Social"
        if audit.is_parked_or_dead:
            return "broken_parked", "Broken / Parked"
        if audit.http_status and audit.http_status >= 400:
            if audit.http_status in (401, 403, 429):
                return "existing_site", f"Bot-Protected ({audit.http_status})"
            if audit.http_status >= 500:
                return "slow_mobile", f"Server Error ({audit.http_status})"
            return "broken_parked", f"HTTP {audit.http_status}"
        if audit.has_https is False or audit.ssl_valid is False:
            return "http_insecure", "Not Secure (HTTP)"
        if audit.copyright_year and (datetime.now(timezone.utc).year - audit.copyright_year) >= 3:
            return "outdated", f"Outdated ({audit.copyright_year})"
        if audit.has_mobile_viewport is False or (
            audit.mobile_pagespeed_score is not None and audit.mobile_pagespeed_score < 60
        ):
            return "slow_mobile", "Mobile / Speed Issue"
        if audit.reachable is False:
            return "slow_mobile", "Unverified / Slow Connection"
        if audit.has_contact_form is False and audit.has_booking_cta is False:
            return "weak_conversion", "No Booking / Form"
    return "existing_site", "Existing Site"


def get_lead_quality_flags(
    lead: Lead, recipient_email: str | None = None
) -> list[dict[str, str]]:
    """Return clear risk/quality flags so the user can differentiate leads at a glance."""
    flags: list[dict[str, str]] = []
    if is_generic_facility_name(lead.business_name):
        flags.append({"level": "danger", "label": "Generic OSM Name"})
    elif is_listicle_or_directory_name(lead.business_name):
        flags.append({"level": "danger", "label": "SEO Article / Directory Title"})
    elif is_corporate_chain_lead(lead):
        flags.append({"level": "danger", "label": "Franchise / Chain"})

    if lead.root_domain and not is_domain_country_compatible(lead.root_domain, lead.country_code):
        tld = lead.root_domain.rsplit(".", 1)[-1]
        flags.append(
            {
                "level": "danger",
                "label": f"Foreign Domain (.{tld}) vs {lead.country_code}",
            }
        )

    if recipient_email and "@" in recipient_email:
        email_dom = recipient_email.rsplit("@", 1)[-1].lower()
        if email_dom in _FREE_WEBMAIL_SET:
            flags.append({"level": "info", "label": "Free Webmail"})
        else:
            if not is_domain_country_compatible(email_dom, lead.country_code):
                tld = email_dom.rsplit(".", 1)[-1]
                flags.append(
                    {
                        "level": "danger",
                        "label": f"Foreign Email (.{tld}) vs {lead.country_code}",
                    }
                )
            if not is_email_plausibly_owned_by_lead(lead, recipient_email, source="website"):
                flags.append(
                    {
                        "level": "danger",
                        "label": f"Email Domain Mismatch ({email_dom} ≠ {lead.root_domain})",
                    }
                )
    return flags

_PARKED_KEYWORDS = (
    "domain for sale",
    "buy this domain",
    "this domain is parked",
    "parked free",
    "sedoparking",
    "hugedomains",
    "dan.com",
    "afternic",
    "godaddy.com/domains",
    "domain is expired",
    "under construction",
    "website coming soon",
    "coming soon",
    "default web site page",
    "apache2 ubuntu default page",
    "welcome to nginx!",
)

_BOOKING_CTA_RE = re.compile(
    r"\b(book(?:ing| now| online| a call| appointment)?|appointments?|schedule|"
    r"reserv(?:e|ation)|request (?:a )?quote|free quote|get (?:a )?quote|"
    r"consultation|contact us|get started|call now|calendly|acuityscheduling|"
    r"opentable|resy|fresha|doctolib|zocdoc)\b",
    re.IGNORECASE,
)

_COPYRIGHT_YEAR_RE = re.compile(
    r"(?:©|&copy;|\bcopyright\b)\s*(?:\d{4}\s*[-–]\s*)?((?:199\d|20[0-3]\d))",
    re.IGNORECASE,
)


@dataclass
class AuditResult:
    """Structured result of scanning one lead's online presence."""

    final_url: str | None = None
    http_status: int | None = None
    reachable: bool = False
    is_parked_or_dead: bool = False
    redirects_to_social: bool = False
    has_https: bool = False
    ssl_valid: bool | None = None
    ssl_error: str | None = None

    has_mobile_viewport: bool | None = None
    mobile_pagespeed_score: int | None = None
    mobile_lcp_ms: float | None = None

    copyright_year: int | None = None
    has_contact_form: bool | None = None
    has_booking_cta: bool | None = None
    has_title: bool | None = None
    has_meta_description: bool | None = None
    has_h1: bool | None = None
    has_og_tags: bool | None = None
    detected_tech: str | None = None

    need_score: int = 0
    need_bucket: str = "unscored"  # hot | warm | skip | needs_review
    is_corporate_chain: bool = False
    failure_type: str | None = None
    website_status: str = "UNKNOWN"
    existence_status: str = "UNKNOWN"
    availability_status: str = "UNKNOWN"
    opportunity_type: str | None = None
    opportunity_notes: list[str] = field(default_factory=list)
    detected_language: str | None = None
    detected_language_name: str | None = None
    services_found: list[str] = field(default_factory=list)
    pages_inspected: list[str] = field(default_factory=list)
    dns_status: str | None = None
    redirect_chain: list[str] = field(default_factory=list)
    identity_status: str = "UNVERIFIED"
    identity_confidence: float | None = None
    identity_evidence: list[str] = field(default_factory=list)
    identity_conflicts: list[str] = field(default_factory=list)
    qualification_label: str = "NEEDS_REVIEW"  # HOT | WARM | COLD | REJECTED | NEEDS_REVIEW
    has_clear_navigation: bool | None = None
    has_visible_contact_info: bool | None = None
    accessibility_notes: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    raw_excerpt: str | None = None
    brand_summary: str | None = None
    discovered_social_url: str | None = None
    discovered_whatsapp_digits: str | None = None


@dataclass
class ScanSummary:
    """Aggregate metrics returned after scanning a campaign's leads."""

    campaign_id: int
    scanned: int = 0
    hot: int = 0
    warm: int = 0
    unreachable: int = 0
    skipped: int = 0
    chains_skipped: int = 0
    errors: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_corporate_chain_lead(lead: Lead) -> bool:
    """Return True ONLY for genuine corporate chains or national franchises (never generic local names)."""
    root = (lead.root_domain or "").lower().removeprefix("www.")
    if root and root in CORPORATE_CHAIN_DOMAINS:
        return True
    if any(root.endswith(f".{d}") for d in CORPORATE_CHAIN_DOMAINS if root):
        return True
    if _CORPORATE_CHAIN_NAME_RE.search(lead.business_name or ""):
        return True
    meta = lead.metadata_json or {}
    # Require explicit Wikidata brand entity (not a self-tagged independent local brand name)
    if meta.get("has_brand_wikidata") and root:
        return True
    return False


def is_institutional_or_chain_name(name: str | None) -> bool:
    """Return True if business name matches a known franchise, chain, gov, hospital, or university."""
    return bool(_CORPORATE_CHAIN_NAME_RE.search(name or ""))


def classify_unsuitable_lead(lead: Lead) -> tuple[str, str] | None:
    """Classify why a lead should be excluded before website auditing, distinguishing chains from junk POIs."""
    from app.services.identity_verifier import is_regulatory_or_government_domain

    if lead.root_domain and is_regulatory_or_government_domain(lead.root_domain):
        return (
            "regulatory_or_gov",
            "Government, educational, or regulatory domain — not a commercial prospect",
        )
    if is_corporate_chain_lead(lead):
        return (
            "corporate_chain",
            "Global chain/franchise/institution — unlikely to buy a custom website",
        )
    if is_generic_facility_name(lead.business_name):
        return (
            "generic_placeholder",
            "Unnamed or generic map facility label rather than a verifiable business brand",
        )
    if is_listicle_or_directory_name(lead.business_name):
        return (
            "directory_or_article",
            "Directory or listicle page title rather than an individual business",
        )
    return None


def detect_tech_stack(html_lower: str) -> str | None:
    """Lightweight CMS / website builder fingerprinting from HTML."""
    checks = (
        ("GoDaddy Website Builder", ("img1.wsimg.com", "godaddysites.com", "secureserver.net")),
        ("Weebly", ("weebly.com", "editmysite.com")),
        ("Jimdo", ("jimdo.com", "jimstatic.com")),
        ("Wix", ("static.wixstatic.com", "wix.com/website", "x-wix-")),
        ("Squarespace", ("static1.squarespace.com", "squarespace-cdn.com")),
        ("Shopify", ("cdn.shopify.com", "myshopify.com")),
        ("Webflow", ("assets.website-files.com", "data-wf-page")),
        ("Duda", ("irp-cdn.multiscreensite.com", "dudamobile.com")),
        ("WordPress (Elementor)", ("wp-content/", "elementor")),
        ("WordPress", ("wp-content/", "wp-includes/")),
        ("Next.js", ("/_next/static/", "__next_data__")),
    )
    for label, markers in checks:
        if all(m in html_lower for m in markers) if label == "WordPress (Elementor)" else any(m in html_lower for m in markers):
            return label
    return None


def _extract_copyright_year(text: str, current_year: int) -> int | None:
    years = [int(y) for y in _COPYRIGHT_YEAR_RE.findall(text)]
    valid = [y for y in years if 1995 <= y <= current_year]
    return max(valid) if valid else None


def _extract_clean_excerpt(soup: BeautifulSoup, max_chars: int = 1200) -> str:
    clone = BeautifulSoup(str(soup), "lxml")
    for tag in clone(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", clone.get_text(" ", strip=True))
    return text[:max_chars]


def _is_parked_page(title: str, visible_text: str) -> bool:
    combined = f"{title} {visible_text[:800]}".lower()
    if any(kw in combined for kw in _PARKED_KEYWORDS):
        # Avoid false positives on huge legitimate blogs mentioning "coming soon".
        if len(visible_text) < 1200 or any(
            strong in combined
            for strong in (
                "domain for sale",
                "buy this domain",
                "this domain is parked",
                "parked free",
                "sedoparking",
                "hugedomains",
                "afternic",
                "domain is expired",
                "default web site page",
                "apache2 ubuntu default page",
                "welcome to nginx!",
            )
        ):
            return True
    return False


def _score_bucket(score: int) -> str:
    if score >= 75:
        return "hot"
    if score >= 45:
        return "warm"
    return "skip"


def analyze_html(
    html: str,
    *,
    final_url: str,
    http_status: int,
    ssl_valid: bool | None,
    ssl_error: str | None,
    pagespeed_score: int | None = None,
    pagespeed_lcp_ms: float | None = None,
    current_year: int | None = None,
) -> AuditResult:
    """Parse HTML and compute transparent Need Score + evidence reasons."""
    year = current_year or datetime.now(timezone.utc).year
    soup = BeautifulSoup(html, "lxml")

    title_tag = soup.find("title")
    title_text = title_tag.get_text(" ", strip=True) if title_tag else ""
    meta_desc_tag = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    meta_desc = (meta_desc_tag.get("content") or "").strip() if meta_desc_tag else ""
    h1_tag = soup.find("h1")
    has_h1 = bool(h1_tag and h1_tag.get_text(" ", strip=True))
    og_tag = soup.find("meta", attrs={"property": re.compile(r"^og:(title|description)$", re.I)})
    has_og = bool(og_tag and (og_tag.get("content") or "").strip())
    viewport_tag = soup.find("meta", attrs={"name": re.compile(r"^viewport$", re.I)})
    has_viewport = bool(viewport_tag and (viewport_tag.get("content") or "").strip())

    # Visible text BEFORE stripping footer (so copyright year is captured!)
    full_text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    excerpt = _extract_clean_excerpt(soup)
    copyright_year = _extract_copyright_year(full_text, year)

    has_contact_form = False
    for form in soup.find_all("form"):
        if form.find(["textarea", "input"]):
            form_html = str(form).lower()
            if any(k in form_html for k in ("email", "message", "name", "phone", "subject", "contact")):
                has_contact_form = True
                break

    # Check links/buttons and text for booking/quote/appointment CTA (excluding dead '#' placeholders)
    actionable_cta_found = False
    dead_cta_placeholder_found = False
    for el in soup.find_all(["a", "button"]):
        el_text = el.get_text(" ", strip=True)
        href = str(el.get("href") or "").strip()
        blob = f"{el_text} {href}".strip()
        if not _BOOKING_CTA_RE.search(blob):
            continue
        if el.name == "a" and href.lower() in ("", "#", "javascript:void(0)", "javascript:;"):
            dead_cta_placeholder_found = True
        else:
            actionable_cta_found = True
    has_booking_cta = actionable_cta_found

    # Check navigation & visible contact details for diagnostic transparency
    nav_links = soup.find_all("nav") or soup.select("header a[href]")
    has_clear_nav = len(nav_links) >= 1
    has_tel_or_mailto = bool(
        soup.select('a[href^="tel:" i], a[href^="mailto:" i]')
        or re.search(r"(?:\+\d{1,3}[\s\-]?)?\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}", full_text)
    )

    a11y_notes: list[str] = []
    html_tag = soup.find("html")
    if html_tag is not None and not (html_tag.get("lang") or "").strip():
        a11y_notes.append("Missing HTML lang attribute")
    imgs = soup.find_all("img")
    if len(imgs) >= 4:
        missing_alt = sum(1 for im in imgs if im.get("alt") is None)
        if missing_alt >= max(3, int(len(imgs) * 0.75)):
            a11y_notes.append(f"{missing_alt}/{len(imgs)} images missing alt text")

    detected_tech = detect_tech_stack(html.lower())
    has_https = final_url.lower().startswith("https://")
    is_parked = _is_parked_page(title_text, excerpt)
    is_definitive_dead_http = http_status in (404, 410, 451)

    result = AuditResult(
        final_url=final_url,
        http_status=http_status,
        reachable=http_status < 400,
        is_parked_or_dead=is_parked or is_definitive_dead_http,
        redirects_to_social=False,
        has_https=has_https,
        ssl_valid=ssl_valid,
        ssl_error=ssl_error,
        has_mobile_viewport=has_viewport,
        mobile_pagespeed_score=pagespeed_score,
        mobile_lcp_ms=pagespeed_lcp_ms,
        copyright_year=copyright_year,
        has_contact_form=has_contact_form,
        has_booking_cta=has_booking_cta,
        has_title=bool(title_text),
        has_meta_description=bool(meta_desc),
        has_h1=has_h1,
        has_og_tags=has_og,
        detected_tech=detected_tech,
        failure_type="none",
        has_clear_navigation=has_clear_nav,
        has_visible_contact_info=has_tel_or_mailto or has_contact_form,
        accessibility_notes=a11y_notes,
        raw_excerpt=excerpt,
        brand_summary=(
            f"{title_text} — {meta_desc}"
            if title_text and meta_desc
            else (title_text or meta_desc or None)
        ),
    )

    score = 0
    reasons: list[str] = []
    combined_challenge_blob = f"{title_text} {full_text[:900]} {html[:2500]}".lower()
    is_bot_challenge = any(m in combined_challenge_blob for m in _BOT_CHALLENGE_MARKERS)

    if ".business.site" in final_url.lower():
        result.is_parked_or_dead = True
        result.failure_type = "discontinued_platform"
        result.website_status = "CONFIRMED_OFFLINE"
        result.qualification_label = "HOT"
        score = 90
        reasons.append(
            "Listed website uses Google's discontinued .business.site address, which Google shut down"
        )
    elif is_bot_challenge or http_status == 429 or (http_status == 503 and "cloudflare" in combined_challenge_blob):
        # Cloudflare / WAF bot challenge — real visitors see the normal site, so never claim it's broken!
        result.is_parked_or_dead = False
        result.reachable = True
        result.failure_type = "bot_protected"
        result.website_status = "BOT_PROTECTED"
        result.qualification_label = "NEEDS_REVIEW"
        score = 0
        reasons.append(
            f"Website uses Cloudflare/bot verification (HTTP {http_status}) — automated check skipped"
        )
    elif http_status in (401, 403):
        result.is_parked_or_dead = False
        result.reachable = True
        result.failure_type = "access_restricted"
        result.website_status = "ACCESS_RESTRICTED"
        result.qualification_label = "NEEDS_REVIEW"
        score = 0
        reasons.append(
            f"Website restricted automated access (HTTP {http_status}) — verify manually in browser"
        )
    elif is_parked:
        result.failure_type = "parked"
        result.website_status = "CONFIRMED_OFFLINE"
        result.qualification_label = "HOT"
        score = 85
        reasons.append("Website appears to be parked, expired, or 'coming soon'")
    elif is_definitive_dead_http:
        result.is_parked_or_dead = True
        result.failure_type = "http_not_found"
        result.website_status = "CONFIRMED_OFFLINE"
        result.qualification_label = "HOT"
        score = 85
        reasons.append(f"Website homepage returned HTTP {http_status} (page not found)")
    elif http_status >= 500:
        # 5xx server error may be temporary maintenance/overload — classify cautiously, not permanently dead
        result.is_parked_or_dead = False
        result.reachable = False
        result.failure_type = "transient_server_error"
        result.website_status = "TEMPORARILY_UNAVAILABLE"
        result.qualification_label = "NEEDS_REVIEW"
        score = 55
        reasons.append(f"Website returned temporary server error (HTTP {http_status}) — verify manually")
    elif http_status >= 400:
        result.is_parked_or_dead = False
        result.failure_type = "http_client_error"
        result.website_status = "UNKNOWN"
        result.qualification_label = "NEEDS_REVIEW"
        score = 55
        reasons.append(f"Website returned HTTP {http_status} during automated check — verify manually")
    else:
        result.website_status = "WORKING"
        if not has_https or ssl_valid is False:
            score += 30
            if ssl_error:
                result.failure_type = "ssl_invalid"
                result.website_status = "SSL_OR_TLS_ERROR"
                reasons.append(f"SSL certificate issue ({ssl_error[:80]})")
            else:
                reasons.append("Site loads over HTTP — shows 'Not Secure' in Chrome")

        if pagespeed_score is not None:
            lcp_note = (
                f" ({pagespeed_lcp_ms / 1000:.1f}s load)"
                if pagespeed_lcp_ms is not None
                else ""
            )
            if pagespeed_score < 50:
                score += 25
                reasons.append(f"Mobile speed score is {pagespeed_score}/100{lcp_note}")
            elif pagespeed_score < 70:
                score += 12
                reasons.append(f"Mobile speed score is {pagespeed_score}/100{lcp_note}")

        if not has_viewport:
            score += 20
            reasons.append("Missing mobile viewport tag — not configured for phones")

        if copyright_year is not None and year - copyright_year >= 3:
            score += 15
            reasons.append(f"Footer copyright still reads {copyright_year}")

        if not has_contact_form and not has_booking_cta:
            score += 15
            if dead_cta_placeholder_found:
                reasons.append("Booking/contact button points to an inactive '#' link with no contact form")
            else:
                reasons.append("No clear booking link or contact form found on homepage")

        missing_seo = [
            label
            for label, present in (
                ("title", result.has_title),
                ("meta description", result.has_meta_description),
                ("H1 heading", result.has_h1),
            )
            if not present
        ]
        if len(missing_seo) >= 2:
            score += 10
            reasons.append(f"Missing SEO basics ({', '.join(missing_seo)})")

        if detected_tech in ("GoDaddy Website Builder", "Weebly", "Jimdo"):
            score += 10
            reasons.append(f"Built on basic legacy builder ({detected_tech})")

    result.need_score = min(100, score)
    result.need_bucket = _score_bucket(result.need_score)
    if result.qualification_label == "NEEDS_REVIEW" and result.website_status in ("WORKING", "WORKING_WITH_REDIRECT", "SSL_OR_TLS_ERROR"):
        if result.need_score >= 75:
            result.qualification_label = "HOT"
        elif result.need_score >= 45:
            result.qualification_label = "WARM"
        else:
            result.qualification_label = "COLD"
    result.reasons = reasons
    # Extract business's own Instagram/Facebook link and explicit WhatsApp link if present
    social_matches = _SOCIAL_LINK_RE.findall(html)
    if social_matches:
        ig = next((u for u in social_matches if "instagram.com" in u.lower()), None)
        result.discovered_social_url = (ig or social_matches[0]).rstrip("/")
    from app.services.whatsapp_verifier import extract_whatsapp_number_from_html

    wa_digits = extract_whatsapp_number_from_html(html)
    if wa_digits:
        result.discovered_whatsapp_digits = wa_digits
    return result


async def fetch_pagespeed_mobile(
    url: str,
    *,
    api_key: str = "",
    timeout_seconds: float = 25.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[int | None, float | None]:
    """Call Google PageSpeed Insights (free) and return (mobile_score, lcp_ms)."""
    params = {
        "url": url,
        "strategy": "mobile",
        "category": "performance",
    }
    if api_key.strip():
        params["key"] = api_key.strip()

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            resp = await client.get(PAGESPEED_API_URL, params=params)
            if resp.status_code != 200:
                logger.info("PageSpeed API returned HTTP %s for %s", resp.status_code, url)
                return None, None
            data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.info("PageSpeed API lookup skipped for %s: %s", url, exc)
        return None, None

    lighthouse = data.get("lighthouseResult") or {}
    perf = (lighthouse.get("categories") or {}).get("performance") or {}
    raw_score = perf.get("score")
    score = round(float(raw_score) * 100) if isinstance(raw_score, (int, float)) else None

    lcp_audit = (lighthouse.get("audits") or {}).get("largest-contentful-paint") or {}
    raw_lcp = lcp_audit.get("numericValue")
    lcp_ms = float(raw_lcp) if isinstance(raw_lcp, (int, float)) else None
    return score, lcp_ms


_DNS_NXDOMAIN_MARKERS = (
    "nodename nor servname provided",
    "name or service not known",
    "no address associated with hostname",
    "getaddrinfo failed",
    "nxdomain",
    "non-existent domain",
)


def _alternate_www_url(url: str) -> str | None:
    """Return www.<host> fallback for apex URLs (or apex fallback for www.<host>)."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if not host or "." not in host:
            return None
        root = extract_root_domain(host)
        if not root:
            return None
        if host.startswith("www."):
            alt_host = host[4:]
        elif host == root:
            alt_host = f"www.{host}"
        else:
            return None
        netloc = f"{alt_host}:{parsed.port}" if parsed.port else alt_host
        return urlunparse((parsed.scheme, netloc, parsed.path or "/", parsed.params, parsed.query, ""))
    except ValueError:
        return None


def _is_definitive_dns_nxdomain(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(m in msg for m in _DNS_NXDOMAIN_MARKERS)


async def _confirm_nxdomain_via_doh(domain: str, *, timeout_seconds: float = 4.0) -> bool | None:
    """Zero-cost global DNS verification via Google DNS-over-HTTPS.

    Returns:
      - True if globally confirmed NXDOMAIN (Status == 3 and no Answer)
      - False if domain resolves globally (Answer present) or returns SERVFAIL/other non-NXDOMAIN
      - None if DoH itself is unreachable
    """
    clean = (domain or "").strip().lower().rstrip(".")
    if not clean:
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            resp = await client.get(
                "https://dns.google/resolve",
                params={"name": clean, "type": "A"},
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
            status = data.get("Status")
            has_answer = bool(data.get("Answer"))
            if status == 3 and not has_answer:
                return True
            return False
    except (httpx.HTTPError, ValueError):
        return None


async def audit_lead_website(
    lead: Lead,
    *,
    use_pagespeed: bool = False,
    pagespeed_api_key: str | None = None,
    timeout_seconds: float = 12.0,
    transport: httpx.AsyncBaseTransport | None = None,
    pagespeed_transport: httpx.AsyncBaseTransport | None = None,
) -> AuditResult:
    """Inspect a lead's website (or lack of one) with retry + www fallback and honest failure classification."""
    cfg = get_settings()
    ps_key = cfg.pagespeed_api_key if pagespeed_api_key is None else pagespeed_api_key

    # 1. Skip corporate chains, generic unnamed OSM placeholders, and SEO listicle titles with accurate reasons
    unsuitable = classify_unsuitable_lead(lead)
    if unsuitable is not None:
        kind, reason = unsuitable
        ws_unsuit = (
            "IDENTITY_MISMATCH"
            if kind == "regulatory_or_gov"
            else ("NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN")
        )
        return AuditResult(
            final_url=lead.website_url,
            reachable=True,
            need_score=0,
            need_bucket="skip",
            is_corporate_chain=(kind == "corporate_chain"),
            failure_type=kind,
            website_status=ws_unsuit,
            identity_status="IDENTITY_MISMATCH" if kind == "regulatory_or_gov" else "REJECTED",
            identity_confidence=0.0,
            qualification_label="NEEDS_REVIEW" if kind == "regulatory_or_gov" else "REJECTED",
            reasons=[reason],
        )

    # 2. No website at all (only mark SOCIAL_ONLY / NO_WEBSITE_FOUND — discovery layer handles DISCOVERY_INCONCLUSIVE)
    if not lead.website_url:
        if lead.social_url:
            return AuditResult(
                need_score=90,
                need_bucket="hot",
                failure_type="none",
                website_status="NO_WEBSITE_FOUND",
                existence_status="SOCIAL_ONLY",
                availability_status="UNKNOWN",
                opportunity_type="NO_WEBSITE",
                identity_status="LIKELY_MATCH",
                identity_confidence=0.65,
                qualification_label="HOT",
                reasons=[
                    "Only uses a social/link-in-bio page instead of a dedicated brand website"
                ],
                brand_summary=f"{lead.business_name} in {lead.city} (social-only presence)",
            )
        return AuditResult(
            need_score=85,
            need_bucket="hot",
            failure_type="none",
            website_status="NO_WEBSITE_FOUND",
            existence_status="NO_WEBSITE_FOUND",
            availability_status="UNKNOWN",
            opportunity_type="NO_WEBSITE",
            identity_status="NEEDS_REVIEW",
            identity_confidence=0.5,
            qualification_label="HOT",
            reasons=[
                "No website listed — potential customers searching online can't find them"
            ],
            brand_summary=f"{lead.business_name} in {lead.city} (no website listed)",
        )

    # 2b. Google permanently shut down all .business.site domains in 2024 — instant verified hot lead!
    if lead.website_url and ".business.site" in lead.website_url.lower():
        return AuditResult(
            final_url=lead.website_url,
            http_status=404,
            reachable=False,
            is_parked_or_dead=True,
            failure_type="discontinued_platform",
            website_status="CONFIRMED_OFFLINE",
            existence_status="WEBSITE_VERIFIED",
            availability_status="HTTP_ERROR",
            opportunity_type="WEBSITE_WITH_OPPORTUNITIES",
            identity_status="VERIFIED",
            identity_confidence=0.85,
            qualification_label="HOT",
            has_https=lead.website_url.lower().startswith("https://"),
            need_score=90,
            need_bucket="hot",
            reasons=[
                "Listed website still points to Google's discontinued .business.site domain, which Google shut down"
            ],
            brand_summary=f"{lead.business_name} in {lead.city} (discontinued .business.site link)",
        )

    browser_headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    target_url = lead.website_url
    alt_url = _alternate_www_url(target_url)
    candidate_urls = [target_url] + ([alt_url] if alt_url else [])
    parsed_target = urlparse(target_url)
    root_origin_url = (
        f"{parsed_target.scheme}://{parsed_target.netloc}/"
        if (parsed_target.scheme and parsed_target.netloc and parsed_target.path.strip("/"))
        else None
    )

    ssl_valid: bool | None = True if target_url.lower().startswith("https://") else None
    ssl_error: str | None = None
    response: httpx.Response | None = None
    last_exc: BaseException | None = None
    all_nxdomain = True

    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers=browser_headers,
        transport=transport,
    ) as client:
        for idx, cand_url in enumerate(candidate_urls):
            max_attempts = 1 if (transport is not None or idx > 0) else 2
            for attempt in range(max_attempts):
                try:
                    resp = await client.get(cand_url)
                    if resp.status_code in (502, 503, 504) and attempt + 1 < max_attempts:
                        await asyncio.sleep(0.35)
                        continue
                    response = resp
                    all_nxdomain = False
                    break
                except httpx.ConnectError as exc:
                    last_exc = exc
                    msg = str(exc)
                    if not _is_definitive_dns_nxdomain(exc):
                        all_nxdomain = False
                    if "ssl" in msg.lower() or "certificate" in msg.lower():
                        ssl_valid = False
                        ssl_error = msg[:120]
                        http_fallback = re.sub(r"^https://", "http://", cand_url, flags=re.I)
                        try:
                            async with httpx.AsyncClient(
                                timeout=timeout_seconds,
                                follow_redirects=True,
                                headers=browser_headers,
                                verify=False,
                                transport=transport,
                            ) as insecure_client:
                                response = await insecure_client.get(http_fallback)
                                break
                        except httpx.HTTPError:
                            response = None
                            break
                    elif attempt + 1 < max_attempts:
                        await asyncio.sleep(0.35)
                        continue
                except (httpx.ConnectTimeout, httpx.ReadTimeout) as exc:
                    last_exc = exc
                    all_nxdomain = False
                    if attempt + 1 < max_attempts:
                        await asyncio.sleep(0.35)
                        continue
                    break
                except (httpx.HTTPError, ssl.SSLError, OSError) as exc:
                    last_exc = exc
                    if not _is_definitive_dns_nxdomain(exc):
                        all_nxdomain = False
                    break
            if response is not None:
                # If a deep subpath (e.g. /old-page/) returned 404/410, check the root homepage
                # before ever classifying the entire business website as CONFIRMED_OFFLINE!
                if (
                    response.status_code in (404, 410)
                    and root_origin_url
                    and cand_url != root_origin_url
                    and transport is None
                ):
                    try:
                        root_resp = await client.get(root_origin_url)
                        if root_resp.status_code < 400:
                            response = root_resp
                    except httpx.HTTPError:
                        pass
                break
            # Do not retry alternate www URL on pure timeout in mock transport tests
            if isinstance(last_exc, (httpx.ConnectTimeout, httpx.ReadTimeout)) and transport is not None:
                break

    if response is None:
        if ssl_valid is False and ssl_error:
            return AuditResult(
                final_url=target_url,
                reachable=False,
                is_parked_or_dead=False,
                ssl_valid=False,
                ssl_error=ssl_error,
                failure_type="ssl_invalid",
                website_status="SSL_OR_TLS_ERROR",
                existence_status="WEBSITE_LIKELY",
                availability_status="SSL_ERROR",
                opportunity_type="WEBSITE_WITH_OPPORTUNITIES",
                dns_status="resolved",
                identity_status="NEEDS_REVIEW",
                qualification_label="NEEDS_REVIEW",
                need_score=75,
                need_bucket="hot",
                reasons=["Website has an invalid or expired SSL certificate"],
            )
        if isinstance(last_exc, (httpx.ConnectTimeout, httpx.ReadTimeout)):
            return AuditResult(
                final_url=target_url,
                reachable=False,
                is_parked_or_dead=False,
                ssl_valid=ssl_valid,
                ssl_error=f"Timeout ({type(last_exc).__name__})",
                failure_type="transient_timeout",
                website_status="CONNECTION_TIMEOUT",
                existence_status="WEBSITE_LIKELY",
                availability_status="TEMPORARILY_UNAVAILABLE",
                opportunity_type="INSUFFICIENT_EVIDENCE",
                dns_status="unknown",
                identity_status="NEEDS_REVIEW",
                qualification_label="NEEDS_REVIEW",
                need_score=50,
                need_bucket="warm",
                reasons=["Website was slow or timed out during check — verify speed manually"],
            )
        if last_exc is not None and all_nxdomain and _is_definitive_dns_nxdomain(last_exc):
            doh_confirmed = True
            if transport is None:
                dom_to_check = (urlparse(target_url).hostname or lead.root_domain or "").lower()
                doh_res = await _confirm_nxdomain_via_doh(dom_to_check)
                if doh_res is False:
                    doh_confirmed = False
            if doh_confirmed:
                return AuditResult(
                    final_url=target_url,
                    reachable=False,
                    is_parked_or_dead=True,
                    ssl_valid=ssl_valid,
                    ssl_error=str(last_exc)[:120],
                    failure_type="dns_unregistered",
                    website_status="DNS_FAILURE",
                    existence_status="WEBSITE_LIKELY",
                    availability_status="DNS_ERROR",
                    opportunity_type="WEBSITE_WITH_OPPORTUNITIES",
                    dns_status="nxdomain",
                    identity_status="NEEDS_REVIEW",
                    qualification_label="NEEDS_REVIEW",
                    need_score=85,
                    need_bucket="hot",
                    reasons=["Listed website domain no longer resolves in DNS (globally confirmed expired/NXDOMAIN)"],
                )
            return AuditResult(
                final_url=target_url,
                reachable=False,
                is_parked_or_dead=False,
                ssl_valid=ssl_valid,
                ssl_error="Local DNS failed but global DNS did not confirm NXDOMAIN",
                failure_type="transient_connection",
                website_status="TEMPORARILY_UNAVAILABLE",
                existence_status="WEBSITE_LIKELY",
                availability_status="TEMPORARILY_UNAVAILABLE",
                opportunity_type="INSUFFICIENT_EVIDENCE",
                dns_status="unknown",
                identity_status="NEEDS_REVIEW",
                qualification_label="NEEDS_REVIEW",
                need_score=50,
                need_bucket="warm",
                reasons=["DNS could not be confirmed offline globally — verify manually"],
            )
        # Transient or unverified connection failure — NEVER claim definitively dead/offline!
        err_name = type(last_exc).__name__ if last_exc is not None else "ConnectionError"
        return AuditResult(
            final_url=target_url,
            reachable=False,
            is_parked_or_dead=False,
            ssl_valid=ssl_valid,
            ssl_error=ssl_error or (str(last_exc)[:120] if last_exc else None),
            failure_type="transient_connection",
            website_status="TEMPORARILY_UNAVAILABLE",
            existence_status="WEBSITE_LIKELY",
            availability_status="TEMPORARILY_UNAVAILABLE",
            opportunity_type="INSUFFICIENT_EVIDENCE",
            dns_status="unknown",
            identity_status="NEEDS_REVIEW",
            qualification_label="NEEDS_REVIEW",
            need_score=50,
            need_bucket="warm",
            reasons=[
                f"Website connection could not be verified automatically ({err_name}) — verify manually"
            ],
        )

    redirect_chain = [str(r.url) for r in (response.history or [])]
    final_url = str(response.url)
    if redirect_chain:
        redirect_chain.append(final_url)
    final_host = (response.url.host or "").lower()
    final_root = extract_root_domain(final_host)
    if is_social_or_linkbio_domain(final_root, final_host):
        return AuditResult(
            final_url=final_url,
            http_status=response.status_code,
            reachable=True,
            redirects_to_social=True,
            has_https=final_url.lower().startswith("https://"),
            ssl_valid=ssl_valid,
            website_status="WORKING_WITH_REDIRECT",
            existence_status="SOCIAL_ONLY",
            availability_status="REDIRECTING",
            opportunity_type="NO_WEBSITE",
            dns_status="resolved",
            redirect_chain=redirect_chain,
            identity_status="LIKELY_MATCH",
            identity_confidence=0.6,
            qualification_label="HOT",
            need_score=75,
            need_bucket="hot",
            reasons=["Website redirects straight to a social/link-in-bio page"],
        )

    if not final_url.lower().startswith("https://"):
        ssl_valid = False

    ps_score: int | None = None
    ps_lcp: float | None = None
    if use_pagespeed and response.status_code < 400:
        ps_score, ps_lcp = await fetch_pagespeed_mobile(
            final_url,
            api_key=ps_key,
            transport=pagespeed_transport,
        )

    parsed = analyze_html(
        response.text,
        final_url=final_url,
        http_status=response.status_code,
        ssl_valid=ssl_valid,
        ssl_error=ssl_error,
        pagespeed_score=ps_score,
        pagespeed_lcp_ms=ps_lcp,
    )
    parsed.dns_status = "resolved"
    parsed.redirect_chain = redirect_chain
    if parsed.website_status == "WORKING" and (
        redirect_chain
        or final_url.rstrip("/").lower() != target_url.rstrip("/").lower()
    ):
        parsed.website_status = "WORKING_WITH_REDIRECT"

    # Bot-challenge / 403 / 429 / 404 / 5xx pages cannot prove identity mismatch — preserve honest availability!
    if parsed.website_status in ("BOT_PROTECTED", "ACCESS_RESTRICTED"):
        parsed.existence_status = "WEBSITE_LIKELY"
        parsed.availability_status = "BLOCKED_BY_HOST"
        parsed.opportunity_type = "INSUFFICIENT_EVIDENCE"
        parsed.identity_status = "NEEDS_REVIEW"
        parsed.qualification_label = "NEEDS_REVIEW"
        parsed.need_bucket = "needs_review"
        parsed.need_score = 0
        parsed.pages_inspected = [final_url]
        return parsed

    if parsed.website_status == "CONFIRMED_OFFLINE" and parsed.http_status in (404, 410, 451):
        parsed.existence_status = "WEBSITE_LIKELY"
        parsed.availability_status = "HTTP_ERROR"
        parsed.opportunity_type = "WEBSITE_WITH_OPPORTUNITIES"
        parsed.identity_status = "NEEDS_REVIEW"
        parsed.pages_inspected = [final_url]
        return parsed

    if parsed.website_status == "TEMPORARILY_UNAVAILABLE" and (parsed.http_status or 0) >= 500:
        parsed.existence_status = "WEBSITE_LIKELY"
        parsed.availability_status = "TEMPORARILY_UNAVAILABLE"
        parsed.opportunity_type = "INSUFFICIENT_EVIDENCE"
        parsed.identity_status = "NEEDS_REVIEW"
        parsed.qualification_label = "NEEDS_REVIEW"
        parsed.pages_inspected = [final_url]
        return parsed

    # Cross-check business identity with multi-signal structured evidence (JSON-LD, internal pages, phone, address, social)
    from app.services.identity_verifier import verify_business_website_identity
    from app.services.research_intelligence import (
        classify_website_opportunity,
        detect_communication_language,
        extract_structured_business_evidence,
    )

    ev = extract_structured_business_evidence(response.text, base_url=final_url)
    supporting_text_parts: list[str] = []
    pages_inspected: list[str] = [final_url]
    # Bounded supporting crawl (max 2 high-value same-domain pages like /contact or /about) on live network
    if transport is None and response.status_code < 400 and ev.internal_candidate_links:
        seen_crawl = {final_url.rstrip("/").lower()}
        async with httpx.AsyncClient(
            timeout=min(timeout_seconds, 8.0),
            follow_redirects=True,
            headers=browser_headers,
        ) as sub_client:
            for sub_url in ev.internal_candidate_links:
                if len(pages_inspected) >= 3:
                    break
                if sub_url.rstrip("/").lower() in seen_crawl:
                    continue
                seen_crawl.add(sub_url.rstrip("/").lower())
                try:
                    sub_resp = await sub_client.get(sub_url)
                    if sub_resp.status_code >= 400 or "html" not in sub_resp.headers.get("content-type", "").lower():
                        continue
                    pages_inspected.append(str(sub_resp.url))
                    sub_ev = extract_structured_business_evidence(sub_resp.text, base_url=str(sub_resp.url))
                    ev.jsonld_phones.extend(p for p in sub_ev.jsonld_phones if p not in ev.jsonld_phones)
                    ev.jsonld_addresses.extend(a for a in sub_ev.jsonld_addresses if a not in ev.jsonld_addresses)
                    ev.jsonld_same_as.extend(u for u in sub_ev.jsonld_same_as if u not in ev.jsonld_same_as)
                    ev.services_found.extend(s for s in sub_ev.services_found if s not in ev.services_found)
                    ev.has_faq = ev.has_faq or sub_ev.has_faq
                    ev.has_team_page = ev.has_team_page or sub_ev.has_team_page
                    ev.has_pricing_page = ev.has_pricing_page or sub_ev.has_pricing_page
                    ev.has_testimonials_or_trust = ev.has_testimonials_or_trust or sub_ev.has_testimonials_or_trust
                    sub_soup = BeautifulSoup(sub_resp.text, "html.parser")
                    if sub_soup.find("form") is not None:
                        parsed.has_contact_form = True
                    if re.search(r"\b(book now|schedule|appointment|reserve|calendly|acuity)\b", sub_resp.text, re.I):
                        parsed.has_booking_cta = True
                    if sub_soup.body:
                        supporting_text_parts.append(sub_soup.body.get_text(" ", strip=True)[:800])
                except httpx.HTTPError:
                    continue

    combined_excerpt = " ".join([parsed.raw_excerpt or ""] + supporting_text_parts).strip()
    id_res = verify_business_website_identity(
        business_name=lead.business_name,
        city=lead.city,
        country_code=lead.country_code,
        niche_key=lead.niche_key,
        phone=lead.phone,
        address=lead.address,
        social_url=lead.social_url,
        website_url=final_url,
        page_title=ev.page_title or (parsed.brand_summary or "").split(" — ", 1)[0],
        meta_description=ev.meta_description,
        page_excerpt=combined_excerpt,
        jsonld_names=ev.jsonld_names,
        jsonld_phones=ev.jsonld_phones,
        jsonld_addresses=ev.jsonld_addresses,
        jsonld_same_as=ev.jsonld_same_as,
        discovered_social_url=parsed.discovered_social_url,
    )
    parsed.identity_status = id_res.status
    parsed.identity_confidence = id_res.confidence
    parsed.identity_evidence = id_res.evidence
    parsed.identity_conflicts = id_res.conflicts
    parsed.pages_inspected = pages_inspected
    parsed.services_found = ev.services_found[:8]

    # Map separated existence & availability statuses cleanly
    ws_to_avail = {
        "WORKING": "ONLINE",
        "WORKING_WITH_REDIRECT": "REDIRECTING",
        "TEMPORARILY_UNAVAILABLE": "TEMPORARILY_UNAVAILABLE",
        "CONNECTION_TIMEOUT": "TEMPORARILY_UNAVAILABLE",
        "BOT_PROTECTED": "BLOCKED_BY_HOST",
        "ACCESS_RESTRICTED": "BLOCKED_BY_HOST",
        "DNS_FAILURE": "DNS_ERROR",
        "SSL_OR_TLS_ERROR": "SSL_ERROR",
        "CONFIRMED_OFFLINE": "HTTP_ERROR",
    }
    parsed.availability_status = ws_to_avail.get(parsed.website_status, "UNKNOWN")
    if id_res.is_directory_listing:
        parsed.existence_status = "DIRECTORY_ONLY"
    elif id_res.status == "VERIFIED":
        parsed.existence_status = "WEBSITE_VERIFIED"
    elif id_res.status == "LIKELY_MATCH":
        parsed.existence_status = "WEBSITE_LIKELY"
    elif id_res.status == "IDENTITY_MISMATCH":
        parsed.existence_status = "NEEDS_MANUAL_REVIEW"
    else:
        parsed.existence_status = "WEBSITE_LIKELY" if parsed.reachable else "NEEDS_MANUAL_REVIEW"

    # Detect appropriate outreach communication language from actual site text/lang/country
    manual_lang = (lead.metadata_json or {}).get("manual_language_override")
    lang_info = detect_communication_language(
        country_code=lead.country_code,
        html_lang=ev.html_lang,
        page_text=combined_excerpt,
        manual_override=str(manual_lang) if manual_lang else None,
    )
    parsed.detected_language = lang_info["code"]
    parsed.detected_language_name = lang_info["name"]

    opp_type, opp_notes, opp_rec = classify_website_opportunity(
        existence_status=parsed.existence_status,
        availability_status=parsed.availability_status,
        is_corporate_chain=parsed.is_corporate_chain,
        is_enterprise_signal=ev.is_enterprise_signal,
        is_js_app_shell=ev.is_js_app_shell,
        has_https=parsed.has_https,
        ssl_valid=parsed.ssl_valid,
        has_mobile_viewport=parsed.has_mobile_viewport,
        mobile_pagespeed_score=parsed.mobile_pagespeed_score,
        has_contact_form=parsed.has_contact_form,
        has_booking_cta=parsed.has_booking_cta,
        copyright_year=parsed.copyright_year,
        has_title=parsed.has_title,
        has_meta_description=parsed.has_meta_description,
        has_h1=parsed.has_h1,
        detected_tech=parsed.detected_tech,
        services_count=len(ev.services_found),
        has_testimonials=ev.has_testimonials_or_trust,
        has_team_page=ev.has_team_page,
        has_faq=ev.has_faq,
    )
    parsed.opportunity_type = opp_type
    parsed.opportunity_notes = opp_notes

    if id_res.is_closed_business:
        parsed.qualification_label = "REJECTED"
        parsed.need_bucket = "skip"
        parsed.need_score = 0
        parsed.reasons = list(id_res.conflicts)
    elif id_res.status == "IDENTITY_MISMATCH":
        parsed.website_status = "IDENTITY_MISMATCH"
        parsed.qualification_label = "NEEDS_REVIEW"
        parsed.need_bucket = "skip"
        parsed.need_score = min(parsed.need_score, 25)
        parsed.reasons = list(id_res.conflicts) + parsed.reasons
    elif id_res.is_directory_listing:
        parsed.qualification_label = "NEEDS_REVIEW"
        parsed.reasons = list(id_res.conflicts) + parsed.reasons
    elif opp_type == "ENTERPRISE_OR_CHAIN":
        parsed.qualification_label = "REJECTED"
        parsed.need_bucket = "skip"
        parsed.need_score = min(parsed.need_score, 10)
        parsed.reasons = opp_notes
    elif opp_type == "WELL_BUILT_WEBSITE" and parsed.need_score < 45:
        parsed.qualification_label = "COLD"
        parsed.need_bucket = "skip"
    elif (
        parsed.website_status in ("WORKING", "WORKING_WITH_REDIRECT")
        and parsed.has_https
        and parsed.ssl_valid is not False
        and not parsed.is_parked_or_dead
        and not parsed.redirects_to_social
        and parsed.need_score < 60
    ):
        # Working HTTPS standalone website without severe broken/security/speed failure -> skip so only real potentials remain
        parsed.qualification_label = "COLD"
        parsed.need_bucket = "skip"
    elif opp_rec == "REVIEW" and parsed.qualification_label == "HOT":
        parsed.qualification_label = "NEEDS_REVIEW"

    return parsed


def build_qualification_breakdown(
    lead: Lead,
    result: AuditResult | None = None,
    *,
    primary_contact: Any | None = None,
) -> dict[str, Any]:
    """Produce a transparent, evidence-backed qualification breakdown for dashboard inspection."""
    flags = get_lead_quality_flags(
        lead,
        recipient_email=getattr(primary_contact, "email", None) if primary_contact else None,
    )
    has_danger = any(f.get("level") == "danger" for f in flags)

    if has_danger:
        identity_conf = "low"
    elif lead.source in ("overpass", "nominatim") and (
        not lead.root_domain or is_domain_country_compatible(lead.root_domain, lead.country_code)
    ):
        identity_conf = "high"
    else:
        identity_conf = "medium"

    if primary_contact is not None:
        c_src = getattr(primary_contact, "source", "unknown") or "unknown"
        c_dom = (getattr(primary_contact, "domain", "") or "").lower()
        c_mx = getattr(primary_contact, "mx_valid", None)
        c_vs = getattr(primary_contact, "verification_status", "unverified")
        if c_vs == "valid" and c_mx is True:
            if lead.root_domain and extract_root_domain(c_dom) == lead.root_domain.lower() and c_src != "search":
                contact_tier = "onsite_official_domain_mx"
            elif c_src in ("website", "overpass", "nominatim", "osm", "manual"):
                contact_tier = "onsite_published_mx"
            else:
                contact_tier = "search_mx_only_unconfirmed"
        else:
            contact_tier = c_vs or "unverified"
    elif (lead.metadata_json or {}).get("whatsapp_capable") or lead.social_url:
        contact_tier = "whatsapp_or_social_dm"
    else:
        contact_tier = "missing"

    score = int((result.need_score if result is not None else lead.need_score) or 0)
    bucket = result.need_bucket if result is not None else lead.need_bucket
    reasons = (result.reasons if result is not None else (lead.audit.reasons_json if lead.audit else [])) or []
    top_reason = reasons[0] if reasons else "Evaluated online presence and contact signals"

    return {
        "score": score,
        "bucket": bucket,
        "identity_confidence": identity_conf,
        "contact_reliability": contact_tier,
        "failure_type": (result.failure_type if result is not None else None) or "none",
        "has_clear_navigation": result.has_clear_navigation if result is not None else None,
        "has_visible_contact_info": result.has_visible_contact_info if result is not None else None,
        "accessibility_notes": (result.accessibility_notes if result is not None else []) or [],
        "primary_reason": top_reason,
    }


def persist_lead_audit(
    db: Session,
    lead: Lead,
    result: AuditResult,
) -> WebsiteAudit:
    """Upsert WebsiteAudit and update Lead scoring fields consistently."""
    existing = db.execute(
        select(WebsiteAudit).where(WebsiteAudit.lead_id == lead.id)
    ).scalar_one_or_none()
    if existing is None:
        existing = WebsiteAudit(lead_id=lead.id)
        db.add(existing)

    existing.scanned_at = datetime.now(timezone.utc)
    existing.final_url = result.final_url
    existing.http_status = result.http_status
    existing.reachable = result.reachable
    existing.is_parked_or_dead = result.is_parked_or_dead
    existing.redirects_to_social = result.redirects_to_social
    existing.has_https = result.has_https
    existing.ssl_valid = result.ssl_valid
    existing.ssl_error = result.ssl_error
    existing.has_mobile_viewport = result.has_mobile_viewport
    existing.mobile_pagespeed_score = result.mobile_pagespeed_score
    existing.mobile_lcp_ms = result.mobile_lcp_ms
    existing.copyright_year = result.copyright_year
    existing.has_contact_form = result.has_contact_form
    existing.has_booking_cta = result.has_booking_cta
    existing.has_title = result.has_title
    existing.has_meta_description = result.has_meta_description
    existing.has_h1 = result.has_h1
    existing.has_og_tags = result.has_og_tags
    existing.detected_tech = result.detected_tech
    existing.need_score = result.need_score
    existing.website_status = result.website_status
    existing.existence_status = result.existence_status or (
        "NO_WEBSITE_FOUND" if result.website_status == "NO_WEBSITE_FOUND" else "UNKNOWN"
    )
    existing.availability_status = result.availability_status or "UNKNOWN"
    existing.opportunity_type = result.opportunity_type
    existing.detected_language = result.detected_language
    existing.pages_inspected_json = result.pages_inspected or []
    existing.dns_status = result.dns_status
    existing.redirect_chain_json = result.redirect_chain or []
    existing.identity_status = result.identity_status
    existing.identity_confidence = result.identity_confidence
    existing.reasons_json = result.reasons
    existing.raw_excerpt = result.raw_excerpt

    lead.need_score = result.need_score
    lead.need_bucket = result.need_bucket
    lead.identity_status = result.identity_status
    lead.identity_confidence = result.identity_confidence
    lead.qualification_label = result.qualification_label
    lead.qualification_reason = "; ".join(result.reasons[:3]) if result.reasons else None
    lead.discovery_status = existing.existence_status
    if result.opportunity_type:
        lead.opportunity_type = result.opportunity_type
    if result.detected_language and not (lead.metadata_json or {}).get("manual_language_override"):
        lead.preferred_language = result.detected_language
    if result.brand_summary:
        lead.brand_summary = result.brand_summary
    if result.discovered_social_url and not lead.social_url:
        lead.social_url = result.discovered_social_url
    meta = dict(lead.metadata_json or {})
    if result.discovered_whatsapp_digits:
        meta["whatsapp_explicit_digits"] = result.discovered_whatsapp_digits
    meta["identity_evidence"] = result.identity_evidence
    meta["identity_conflicts"] = result.identity_conflicts
    meta["identity_verified_at"] = datetime.now(timezone.utc).isoformat()
    meta["identity_sources_checked"] = list(
        dict.fromkeys(
            list(meta.get("identity_sources_checked") or [])
            + ([lead.source] if lead.source else [])
            + (["website_html"] if result.final_url else [])
        )
    )
    meta["website_status"] = result.website_status
    meta["existence_status"] = existing.existence_status
    meta["availability_status"] = existing.availability_status
    from app.services.data_quality import map_website_discovery_state

    meta["website_discovery_state"] = map_website_discovery_state(
        website_url=lead.website_url,
        website_status=result.website_status,
        existence_status=existing.existence_status,
        adequate_coverage=bool(meta.get("website_double_checked") or meta.get("website_verified_at")),
    )
    meta["opportunity_type"] = result.opportunity_type
    meta["opportunity_notes"] = result.opportunity_notes
    meta["services_found"] = result.services_found
    meta["pages_inspected"] = result.pages_inspected
    meta["detected_language"] = result.detected_language
    meta["detected_language_name"] = result.detected_language_name
    lead.metadata_json = meta

    # Invalidate any cached Business Intelligence Card when website audit evidence refreshes
    from app.services.intelligence_card import invalidate_intelligence_card

    invalidate_intelligence_card(lead)

    # Phase 1 (P0.2): Single authoritative 5-factor qualification engine
    # Ensures need_score, need_bucket, qualification_label, and qualification_reason NEVER conflict
    # and unreachable leads NEVER become HOT.
    from app.services.qualification import apply_unified_qualification

    apply_unified_qualification(db, lead, audit=existing, update_lead_status=True)

    return existing


async def run_campaign_scan(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 30,
    use_pagespeed: bool = False,
    rescan: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    pagespeed_transport: httpx.AsyncBaseTransport | None = None,
    progress_cb: Any | None = None,
) -> ScanSummary:
    """Audit unscanned leads for a campaign and persist WebsiteAudit + Lead scores."""
    from app.models import Contact
    from app.services.web_enricher import discover_verified_website, infer_website_from_email

    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")

    stmt = select(Lead).where(Lead.campaign_id == campaign_id)
    if not rescan:
        stmt = stmt.where(Lead.need_bucket == "unscored")
    stmt = stmt.order_by(Lead.id.asc()).limit(limit)
    leads = db.execute(stmt).scalars().all()
    db.commit()

    summary = ScanSummary(campaign_id=campaign_id)
    total = len(leads)
    for idx, lead in enumerate(leads, start=1):
        if progress_cb is not None:
            progress_cb(idx, total, lead.business_name)
        try:
            # Multi-strategy verification BEFORE assuming a lead has no website
            if not lead.website_url:
                existing_emails = list(
                    db.execute(
                        select(Contact.email).where(Contact.lead_id == lead.id)
                    ).scalars().all()
                )
                db.commit()
                found_site: str | None = None
                found_root: str | None = None
                if transport is None and get_settings().app_env != "test":
                    found_site, found_root, _src = await discover_verified_website(
                        lead.business_name,
                        lead.city,
                        lead.country_code,
                        existing_emails=existing_emails,
                    )
                else:
                    for em in existing_emails:
                        s, r = infer_website_from_email(em, country_code=lead.country_code)
                        if s and r:
                            found_site, found_root = s, r
                            break
                if found_site and found_root:
                    lead.website_url = found_site
                    lead.root_domain = found_root

            result = await audit_lead_website(
                lead,
                use_pagespeed=use_pagespeed,
                transport=transport,
                pagespeed_transport=pagespeed_transport,
            )
        except Exception:
            logger.exception("Unexpected error auditing lead %s", lead.id)
            summary.errors += 1
            continue

        persist_lead_audit(db, lead, result)
        db.commit()
        if lead.need_bucket == "hot":
            summary.hot += 1
        elif lead.need_bucket == "warm":
            summary.warm += 1
        elif lead.need_bucket == "unreachable":
            summary.unreachable += 1
        else:
            summary.skipped += 1
            if result.is_corporate_chain:
                summary.chains_skipped += 1

        summary.scanned += 1

    db.commit()
    return summary
