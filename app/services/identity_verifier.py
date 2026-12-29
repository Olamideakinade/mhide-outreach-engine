"""Business identity verification layer preventing cross-business data contamination."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.services.normalization import (
    extract_root_domain,
    is_social_or_linkbio_domain,
    normalize_business_name,
    normalize_phone,
)

# Regulatory, government, academic, and reference domains never belonging to private local SMBs.
_REGULATORY_OR_INSTITUTION_TLDS = (".gov", ".gov.uk", ".gov.au", ".gov.ca", ".edu", ".ac.uk", ".mil")
_REGULATORY_DOMAINS: set[str] = {
    "ada.org",
    "gdc-uk.org",
    "nhs.uk",
    "cqc.org.uk",
    "ama-assn.org",
    "fda.gov",
    "cdc.gov",
    "irs.gov",
    "sec.gov",
    "sra.org.uk",
    "lawsociety.org.uk",
    "americanbar.org",
    "aicpa.org",
    "icaew.com",
    "bbb.org",
    "wikipedia.org",
    "wikidata.org",
    "openstreetmap.org",
}

_DIRECTORY_OR_BOOKING_DOMAINS: set[str] = {
    "yelp.com", "yellowpages.com", "yell.com", "tripadvisor.com", "tripadvisor.co.uk",
    "angieslist.com", "angi.com", "homeadvisor.com", "thumbtack.com", "healthgrades.com",
    "zocdoc.com", "doctify.com", "vitals.com", "webmd.com", "practo.com", "vezeeta.com",
    "medarabia.com", "fresha.com", "treatwell.co.uk", "vagaro.com", "booksy.com",
    "styleseat.com", "mindbodyonline.com", "classpass.com", "groupon.com", "trustpilot.com",
    "checkatrade.com", "bark.com", "houzz.com", "birdeye.com", "nextdoor.com",
    "avvo.com", "justia.com", "findlaw.com", "martindale.com", "lawyers.com",
    "cylex.us.com", "cylex-uk.co.uk", "hotfrog.com", "kompass.com", "brownbook.net",
    "opentable.com", "resy.com", "ubereats.com", "doordash.com", "deliveroo.co.uk",
    "just-eat.co.uk", "grubhub.com", "booking.com", "expedia.com", "hotels.com",
    "agoda.com", "trivago.com", "airbnb.com", "mapquest.com", "foursquare.com",
    "manta.com", "chamberofcommerce.com", "dnb.com", "zoominfo.com", "apollo.io",
    "rocketreach.co", "crunchbase.com", "glassdoor.com", "indeed.com",
}

_STOP_TOKENS: set[str] = {
    "the", "and", "for", "with", "from", "your", "our", "inc", "llc", "ltd", "llp",
    "pllc", "plc", "corp", "pty", "co", "company", "group", "services", "service",
    "solutions", "center", "centre", "clinic", "clinics", "studio", "office",
    "practice", "associates", "partners", "best", "top", "official", "website",
    "home", "welcome", "local", "city", "metro", "premier", "professional", "family",
    "modern", "care", "health", "medical", "dental", "dentist", "dentistry",
    "orthodontics", "spa", "medspa", "beauty", "salon", "hair", "nails", "nail",
    "barber", "barbershop", "bar", "lounge", "club", "shop", "store", "place",
    "spot", "house", "room", "lab", "labs", "smile", "smiles", "glow", "touch",
    "elite", "prime", "royal", "urban", "classic", "luxury", "aesthetic",
    "aesthetics", "wellness", "fitness", "gym", "pilates", "yoga", "roofing", "roofer", "plumbing",
    "plumber", "hvac", "heating", "cooling", "accounting", "accountant", "tax",
    "law", "legal", "attorney", "attorneys", "solicitor", "hotel", "boutique",
    "guesthouse", "restaurant", "cafe", "bistro", "interior", "design", "architect",
    "architects", "real", "estate", "agency", "austin", "miami", "dallas", "houston",
    "london", "manchester", "dubai", "toronto", "sydney", "melbourne", "brisbane",
    "singapore", "berlin", "paris", "amsterdam", "zurich", "dublin", "york", "new",
    "texas", "florida", "california", "uk", "usa", "us",
}

_NICHE_DOMAIN_KEYWORDS: dict[str, tuple[str, ...]] = {
    "dentist": ("dent", "smile", "tooth", "teeth", "ortho", "implant", "oral", "endo", "perio"),
    "med_spa": ("spa", "medspa", "aesthet", "skin", "laser", "botox", "glow", "beauty", "derma", "inject"),
    "law_firm": ("law", "legal", "attorney", "solicitor", "counsel", "llp", "litigat", "injury", "esq"),
    "accountant": ("account", "cpa", "tax", "audit", "bookkeep", "advis", "finance", "chartered"),
    "roofer_contractor": ("roof", "gutter", "contract", "construct", "build", "remodel", "exterior"),
    "plumber": ("plumb", "drain", "pipe", "water", "leak", "sewer", "boiler"),
    "hvac": ("hvac", "heat", "cool", "air", "ac", "furnace", "duct", "climate"),
    "real_estate": ("real", "estate", "property", "properties", "realty", "homes", "broker", "lettings"),
    "boutique_hotel": ("hotel", "inn", "suites", "lodge", "guest", "stay", "resort", "house", "villa"),
    "salon_spa": ("salon", "hair", "spa", "nail", "beauty", "barber", "brow", "lash", "massage", "styl"),
    "interior_design": ("interior", "design", "architect", "studio", "decor", "space"),
    "clinic": ("clinic", "physio", "chiro", "therapy", "health", "med", "wellness", "rehab", "care"),
    "restaurant": ("restaurant", "kitchen", "bistro", "grill", "cafe", "dining", "eatery", "bar", "table", "food", "pizza", "sushi", "bakery"),
    "gym_fitness": ("gym", "fit", "pilates", "yoga", "crossfit", "train", "athlet", "studio", "strength", "cycle"),
}

_CLOSED_INDICATORS_RE = re.compile(
    r"\b(?:permanently closed|we are closed permanently|no longer in business|"
    r"out of business|closed for good|ceased trading|dissolved)\b",
    re.IGNORECASE,
)

_STRICT_CCTLDS: dict[str, str] = {
    "uk": "GB", "gb": "GB", "ca": "CA", "au": "AU", "nz": "NZ", "de": "DE",
    "fr": "FR", "es": "ES", "it": "IT", "nl": "NL", "be": "BE", "at": "AT",
    "ch": "CH", "se": "SE", "dk": "DK", "no": "NO", "fi": "FI", "ie": "IE",
    "pt": "PT", "pl": "PL", "cz": "CZ", "hu": "HU", "ro": "RO", "gr": "GR",
    "lt": "LT", "lv": "LV", "ee": "EE", "lu": "LU", "tr": "TR", "ru": "RU",
    "ua": "UA", "br": "BR", "mx": "MX", "ar": "AR", "cl": "CL", "za": "ZA",
    "ng": "NG", "ke": "KE", "gh": "GH", "eg": "EG", "ma": "MA", "ae": "AE",
    "sa": "SA", "qa": "QA", "il": "IL", "in": "IN", "sg": "SG", "hk": "HK",
    "jp": "JP", "kr": "KR", "my": "MY", "th": "TH", "ph": "PH", "id": "ID",
}


@dataclass
class IdentityVerificationResult:
    """Structured evidence-based identity assessment for a business/website pair."""

    status: str = "NEEDS_REVIEW"  # VERIFIED | LIKELY_MATCH | NEEDS_REVIEW | IDENTITY_MISMATCH | REJECTED
    confidence: float = 0.0
    is_directory_listing: bool = False
    is_regulatory_site: bool = False
    is_closed_business: bool = False
    evidence: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_regulatory_or_government_domain(domain: str | None) -> bool:
    if not domain:
        return False
    d = domain.strip().lower().removeprefix("www.")
    if d in _REGULATORY_DOMAINS or any(d.endswith(f".{rd}") for rd in _REGULATORY_DOMAINS):
        return True
    return any(d.endswith(tld) for tld in _REGULATORY_OR_INSTITUTION_TLDS)


def is_directory_or_booking_domain(domain: str | None) -> bool:
    if not domain:
        return False
    d = domain.strip().lower().removeprefix("www.")
    if d in _DIRECTORY_OR_BOOKING_DOMAINS:
        return True
    return any(d.endswith(f".{dd}") for dd in _DIRECTORY_OR_BOOKING_DOMAINS)


def _truly_distinctive_tokens(name: str | None, city: str | None = None) -> list[str]:
    """Return ONLY non-generic, non-city tokens >= 4 chars (empty list if name is purely generic words)."""
    norm = normalize_business_name(name or "")
    city_toks = set(normalize_business_name(city or "").split()) if city else set()
    return [
        t for t in norm.split()
        if len(t) >= 4 and t not in _STOP_TOKENS and t not in city_toks
    ]


def _distinctive_tokens(name: str | None, city: str | None = None) -> list[str]:
    norm = normalize_business_name(name or "")
    city_toks = set(normalize_business_name(city or "").split()) if city else set()
    tokens = [
        t for t in norm.split()
        if len(t) >= 3 and t not in _STOP_TOKENS and t not in city_toks
    ]
    if tokens:
        return tokens
    return [t for t in norm.split() if len(t) >= 3 and t not in {"the", "and", "inc", "llc", "ltd"}]


def _phone_tail_digits(phone: str | None, tail: int = 7) -> str | None:
    norm = normalize_phone(phone)
    if not norm or len(norm) < tail:
        return None
    return norm[-tail:]


def _extract_page_phones_tails(text: str, tail: int = 7) -> set[str]:
    tails: set[str] = set()
    for m in re.findall(r"(?:\+?\d[\d\s().\-]{6,20}\d)", text or ""):
        digits = re.sub(r"\D+", "", m)
        if len(digits) >= tail:
            tails.add(digits[-tail:])
    return tails


def _country_tld_compatible(domain: str | None, country_code: str | None) -> bool:
    if not domain or not country_code:
        return True
    d = domain.strip().lower().removeprefix("www.")
    if "." not in d:
        return True
    tld = d.rsplit(".", 1)[-1]
    expected = _STRICT_CCTLDS.get(tld)
    if expected is None:
        return True
    return expected == country_code.strip().upper()


def verify_business_website_identity(
    *,
    business_name: str,
    city: str = "",
    country_code: str = "",
    niche_key: str = "",
    phone: str | None = None,
    address: str | None = None,
    social_url: str | None = None,
    website_url: str | None = None,
    page_title: str = "",
    page_excerpt: str = "",
    meta_description: str = "",
    email_domain: str | None = None,
    jsonld_names: list[str] | None = None,
    jsonld_phones: list[str] | None = None,
    jsonld_addresses: list[str] | None = None,
    jsonld_same_as: list[str] | None = None,
    discovered_social_url: str | None = None,
) -> IdentityVerificationResult:
    """Cross-check business identity with multi-signal explainable confidence scoring.

    Hard rule: NEVER award VERIFIED status from domain-name similarity alone — require at least
    two independent confirming signals (e.g. phone+name, title+city, address+name, social+name).
    """
    evidence: list[str] = []
    conflicts: list[str] = []
    independent_signals = 0

    norm_name = normalize_business_name(business_name)
    if not norm_name or len(norm_name) < 2:
        return IdentityVerificationResult(
            status="REJECTED",
            confidence=0.0,
            conflicts=["Business name is missing or invalid."],
        )

    combined_text = " ".join(
        part for part in (
            page_title,
            meta_description,
            page_excerpt,
            " ".join(jsonld_names or []),
            " ".join(jsonld_phones or []),
            " ".join(jsonld_addresses or []),
        )
        if part
    ).strip()
    if combined_text and _CLOSED_INDICATORS_RE.search(combined_text):
        return IdentityVerificationResult(
            status="REJECTED",
            confidence=0.1,
            is_closed_business=True,
            conflicts=["Page explicitly states the business is permanently closed or dissolved."],
        )

    root = ""
    if website_url:
        host = re.sub(r"^https?://", "", website_url.strip(), flags=re.I).split("/", 1)[0].split(":", 1)[0]
        root = extract_root_domain(host) or host.lower().removeprefix("www.")

    if root and is_regulatory_or_government_domain(root):
        return IdentityVerificationResult(
            status="IDENTITY_MISMATCH",
            confidence=0.05,
            is_regulatory_site=True,
            conflicts=[f"Domain '{root}' belongs to a regulatory/government/reference organization, not this business."],
        )

    if root and (is_directory_or_booking_domain(root) or is_social_or_linkbio_domain(root)):
        return IdentityVerificationResult(
            status="NEEDS_REVIEW",
            confidence=0.25,
            is_directory_listing=True,
            conflicts=[f"Domain '{root}' is a directory, booking marketplace, or social profile rather than a standalone official website."],
        )

    score = 0.0
    tld_conflict = False
    if root and not _country_tld_compatible(root, country_code):
        tld = root.rsplit(".", 1)[-1]
        tld_conflict = True
        conflicts.append(f"Country TLD mismatch: '.{tld}' conflicts with target country '{country_code}'.")
        score -= 0.45

    if email_domain and not _country_tld_compatible(email_domain, country_code):
        tld = email_domain.rsplit(".", 1)[-1]
        conflicts.append(f"Email domain '.{tld}' conflicts with target country '{country_code}'.")
        score -= 0.25

    distinct_toks = _distinctive_tokens(business_name, city)
    dom_label = re.sub(r"[^a-z0-9]", "", root.split(".", 1)[0]) if root else ""
    compact_name = re.sub(r"[^a-z0-9]", "", norm_name)
    title_norm = normalize_business_name(page_title + " " + " ".join(jsonld_names or []))
    text_norm = normalize_business_name(combined_text[:2500])

    # 1. Exact/compact brand match in domain label (counts as at most 1 signal)
    if dom_label and len(compact_name) >= 5 and compact_name in dom_label:
        score += 0.36
        independent_signals += 1
        evidence.append(f"Official domain '{root}' directly contains the business name.")
    elif dom_label and distinct_toks:
        matched_dom = [t for t in distinct_toks if len(t) >= 4 and t in dom_label]
        if matched_dom:
            score += 0.24
            independent_signals += 1
            evidence.append(f"Domain '{root}' matches distinctive brand token(s): {', '.join(matched_dom)}.")

    # 2. Brand match in page title / JSON-LD name / visible content
    if combined_text:
        if norm_name in title_norm:
            score += 0.36
            independent_signals += 1
            evidence.append("Page title or structured data contains exact business name.")
        elif distinct_toks:
            title_hits = [t for t in distinct_toks if t in title_norm.split()]
            text_hits = [t for t in distinct_toks if t in text_norm.split()]
            if title_hits:
                score += 0.26
                independent_signals += 1
                evidence.append(f"Page title matches brand token(s): {', '.join(title_hits)}.")
            elif text_hits:
                score += 0.14
                independent_signals += 1
                evidence.append(f"Page content mentions brand token(s): {', '.join(text_hits)}.")
            else:
                conflicts.append("Fetched website title and content do not mention this business name.")
                score -= 0.35

    # 3. Phone number confirmation (very strong independent signal!)
    phone_matched = False
    lead_tail = _phone_tail_digits(phone)
    if lead_tail and combined_text:
        page_tails = _extract_page_phones_tails(combined_text)
        if lead_tail in page_tails:
            phone_matched = True
            score += 0.45
            independent_signals += 1
            evidence.append("Website displays the exact matching business phone number.")

    # 4. Physical address confirmation (very strong independent signal!)
    if address and combined_text:
        addr_norm = normalize_business_name(address)
        addr_tokens = [t for t in addr_norm.split() if len(t) >= 4 and t not in _STOP_TOKENS]
        if addr_tokens:
            hits = sum(1 for t in addr_tokens[:5] if t in text_norm)
            if hits >= min(2, len(addr_tokens)):
                score += 0.35
                independent_signals += 1
                evidence.append("Website confirms matching physical street/area address.")

    # 5. Matching social profile cross-link (very strong independent signal!)
    if social_url:
        lead_soc = re.sub(r"^https?://(?:www\.)?", "", social_url.strip().lower()).rstrip("/")
        page_socs = [re.sub(r"^https?://(?:www\.)?", "", u.strip().lower()).rstrip("/") for u in (jsonld_same_as or [])]
        if discovered_social_url:
            page_socs.append(re.sub(r"^https?://(?:www\.)?", "", discovered_social_url.strip().lower()).rstrip("/"))
        lead_handle = lead_soc.rsplit("/", 1)[-1] if "/" in lead_soc else ""
        if lead_handle and len(lead_handle) >= 4 and any(lead_handle in ps for ps in page_socs):
            score += 0.40
            independent_signals += 1
            evidence.append("Website links directly to the business's known social profile.")

    # 6. City / location confirmation
    city_norm = normalize_business_name(city)
    if city_norm and combined_text and city_norm in text_norm:
        score += 0.16
        independent_signals += 1
        evidence.append(f"Website text confirms location in {city}.")

    # 7. Category / niche relevance
    if niche_key and (combined_text or dom_label):
        niche_kws = _NICHE_DOMAIN_KEYWORDS.get(niche_key, ())
        blob = f"{dom_label} {title_norm} {text_norm[:600]}"
        if niche_kws and any(kw in blob for kw in niche_kws):
            score += 0.12
            evidence.append(f"Domain/content aligns with business category '{niche_key}'.")

    # 8. Email domain agreement
    if root and email_domain:
        em_root = extract_root_domain(email_domain) or email_domain.lower()
        if em_root == root:
            score += 0.16
            independent_signals += 1
            evidence.append(f"Email domain matches website domain ({root}).")

    # Strong independent phone match offsets soft ccTLD penalty (e.g., global .co/.uk clinic with verified UAE phone)
    if tld_conflict and phone_matched:
        score += 0.30
        evidence.append("Verified phone match overrides soft country TLD difference.")

    clamped = max(0.0, min(1.0, round(score, 2)))

    if conflicts and any("TLD mismatch" in c or "do not mention" in c for c in conflicts) and clamped < 0.45 and not phone_matched:
        status = "IDENTITY_MISMATCH"
    elif clamped >= 0.68 and independent_signals >= 2:
        status = "VERIFIED"
    elif clamped >= 0.42:
        status = "LIKELY_MATCH"
    else:
        status = "NEEDS_REVIEW"

    return IdentityVerificationResult(
        status=status,
        confidence=clamped,
        evidence=evidence,
        conflicts=conflicts,
    )


def verify_email_ownership(
    *,
    email: str,
    business_name: str,
    city: str = "",
    country_code: str = "",
    website_root_domain: str | None = None,
    source: str = "website",
    source_url: str | None = None,
) -> tuple[bool, float, str]:
    """Check whether a discovered email plausibly belongs to this business (blocks regulatory & competitor leaks).

    Returns (plausible, ownership_confidence, reason).
    """
    if not email or "@" not in email:
        return False, 0.0, "Malformed email address."

    local, dom = email.strip().lower().split("@", 1)
    em_root = extract_root_domain(dom) or dom.removeprefix("www.")
    lead_root = extract_root_domain(website_root_domain or "") if website_root_domain else ""

    if is_regulatory_or_government_domain(em_root):
        return False, 0.0, f"Rejected regulatory/government email domain ({em_root})."
    if is_directory_or_booking_domain(em_root):
        return False, 0.0, f"Rejected directory/marketplace email domain ({em_root})."
    if country_code and not _country_tld_compatible(em_root, country_code):
        return False, 0.05, f"Email country TLD ({em_root}) conflicts with {country_code}."

    free_mail = {
        "gmail.com", "googlemail.com", "yahoo.com", "yahoo.co.uk", "outlook.com",
        "hotmail.com", "hotmail.co.uk", "live.com", "icloud.com", "me.com", "aol.com",
        "proton.me", "protonmail.com", "btconnect.com", "btinternet.com", "sky.com",
        "virginmedia.com", "optusnet.com.au", "bigpond.com", "bigpond.net.au",
        "comcast.net", "att.net", "verizon.net", "cox.net", "shaw.ca", "rogers.com",
        "gmx.de", "web.de", "t-online.de", "orange.fr", "free.fr",
    }

    if em_root in free_mail:
        if source in ("website", "manual", "osm", "overpass", "nominatim"):
            return True, 0.72, "Free webmail published directly on business site or official map listing."
        truly_distinct = _truly_distinctive_tokens(business_name, city)
        local_compact = re.sub(r"[^a-z0-9]", "", local)
        if truly_distinct and any(tok in local_compact for tok in truly_distinct):
            return True, 0.48, "Free webmail local-part matches truly distinctive coined business token."
        # Generic brand names (e.g. 'The Beauty Bar Salon' in Austin): require compact brand + city in local-part!
        brand_words = [
            t for t in normalize_business_name(business_name).split()
            if len(t) >= 3 and t not in {"the", "and", "inc", "llc", "ltd"}
        ]
        city_compact = re.sub(r"[^a-z0-9]", "", normalize_business_name(city))
        compact_core = "".join(brand_words[:2])
        if len(compact_core) >= 6 and compact_core in local_compact and city_compact and city_compact in local_compact:
            return True, 0.50, "Free webmail local-part matches generic brand phrase + target city."
        return False, 0.08, "Unverified external search webmail lacks distinctive brand+city ownership evidence."

    if lead_root and ".business.site" not in lead_root:
        if em_root == lead_root:
            if source in ("website", "manual", "osm", "overpass", "nominatim"):
                return True, 0.96, f"Email domain matches official website domain ({lead_root}) and was found on primary source."
            return True, 0.75, f"Email domain matches official website domain ({lead_root}) via search."
        # Different custom domain! Check shared distinctive brand token.
        distinct = _distinctive_tokens(business_name, city)
        em_label = re.sub(r"[^a-z0-9]", "", em_root.split(".", 1)[0])
        ld_label = re.sub(r"[^a-z0-9]", "", lead_root.split(".", 1)[0])
        if distinct and any(t in em_label and t in ld_label for t in distinct if len(t) >= 4):
            return True, 0.6, f"Related custom domain ({em_root}) shares brand token with {lead_root}."
        return False, 0.08, f"Conflicting email domain ({em_root}) does not match business domain ({lead_root})."

    if source in ("website", "manual", "osm", "overpass", "nominatim"):
        return True, 0.85, f"Published directly on business source ({source_url or source})."

    distinct = _distinctive_tokens(business_name, city)
    blob = re.sub(r"[^a-z0-9]", "", local + em_root.split(".", 1)[0])
    if distinct and any(tok in blob for tok in distinct if len(tok) >= 4):
        return True, 0.55, "External search email shares distinctive business name token."
    return False, 0.12, "External search email lacks evidence connecting it to this business."
