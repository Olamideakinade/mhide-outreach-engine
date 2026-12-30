"""Phase 2 (P0.3): Business Data Quality, Name/URL Validation & Duplicate Review Engine.

Core safety rules:
  1. Never invent or silently overwrite a business name when uncertain.
  2. Never blindly merge records — distinguish likely duplicates from legitimate multi-branch locations.
  3. Never treat timeouts, bot protection, or HTTP errors as proof that a business has no website.
  4. Preserve real short brand names (e.g. 'GUHR') while flagging nav labels, PDFs, years, and search keywords.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Lead

# Exact nav/placeholder/scraped headings (case-insensitive)
_INVALID_EXACT_NAMES: set[str] = {
    "home",
    "homepage",
    "home page",
    "welcome",
    "contents",
    "table of contents",
    "index",
    "about",
    "about us",
    "contact",
    "contact us",
    "unknown",
    "untitled",
    "untitled document",
    "website",
    "official website",
    "services",
    "our services",
    "menu",
    "main",
    "main page",
    "page",
    "blog",
    "news",
    "login",
    "sign in",
    "search",
    "sitemap",
    "privacy",
    "privacy policy",
    "terms",
    "terms of service",
    "404",
    "error",
    "access denied",
    "loading",
    "uh",
}

_NON_BUSINESS_DOC_EXTENSIONS = (
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".zip",
    ".rar",
    ".csv",
    ".xml",
    ".json",
    ".txt",
)

_NON_BUSINESS_HOSTS: set[str] = {
    "wetransfer.com",
    "cdn.heyzine.com",
    "heyzine.com",
    "issuu.com",
    "scribd.com",
    "slideshare.net",
    "dropbox.com",
    "drive.google.com",
    "docs.google.com",
    "usercontent.one",
}

_ONLY_DIGITS_OR_YEAR_RE = re.compile(r"^\d{1,6}$")
_HAS_STREET_NUMBER_RE = re.compile(r"\b\d{1,5}[a-z]?\b")
_GENERIC_NICHE_WORDS = {
    "real", "estate", "agent", "agents", "broker", "plumber", "plumbing", "klempner",
    "roofer", "roofing", "dentist", "dental", "clinic", "salon", "spa", "hair",
    "beauty", "barber", "lawyer", "law", "firm", "attorney", "accountant", "tax",
    "hvac", "heating", "cooling", "interior", "design", "innenarchitekt", "architect",
    "gym", "fitness", "hotel", "restaurant", "cafe", "best", "top", "near", "me",
    "local", "cheap", "emergency", "24", "7", "mitte", "services", "service",
}


def is_non_business_document_url(url: str | None) -> tuple[bool, str | None]:
    """Return (True, reason) if URL points to a PDF, brochure, file-share, or upload asset."""
    if not url:
        return False, None
    raw = url.strip()
    try:
        parsed = urlparse(raw if raw.lower().startswith(("http://", "https://")) else f"https://{raw}")
    except ValueError:
        return True, "malformed_url"
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = (parsed.path or "").lower()
    if any(host == h or host.endswith(f".{h}") for h in _NON_BUSINESS_HOSTS):
        return True, f"non_business_host:{host}"
    if "/blobby/" in path or "/downloads/" in path and any(path.endswith(ext) for ext in _NON_BUSINESS_DOC_EXTENSIONS):
        return True, "document_download_path"
    if any(path.endswith(ext) for ext in _NON_BUSINESS_DOC_EXTENSIONS):
        return True, f"document_extension:{path.rsplit('.', 1)[-1]}"
    return False, None


def detect_invalid_business_name(
    name: str | None,
    *,
    city: str = "",
    website_url: str | None = None,
) -> str | None:
    """Return a brief reason string if a business name is generic/invalid/junk, else None.

    Carefully preserves real short brands like 'GUHR' or 'Zara' (only rejects exact generic nav words,
    pure numbers/years, ultra-short <=2 char fragments, PDF/brochure URLs, or pure city+niche SEO keywords).
    """
    raw = (name or "").strip()
    if not raw:
        return "empty_name"
    low = re.sub(r"\s+", " ", raw.lower()).strip(" -|—:·•")
    if len(low) <= 2:
        return f"too_short:'{raw}'"
    if _ONLY_DIGITS_OR_YEAR_RE.match(low):
        return f"numeric_or_year_title:'{raw}'"
    if low in _INVALID_EXACT_NAMES:
        return f"generic_nav_label:'{raw}'"
    if low.startswith(("home |", "home -", "welcome to |", "untitled ")):
        return f"generic_page_title:'{raw}'"

    if website_url:
        bad_url, reason = is_non_business_document_url(website_url)
        if bad_url:
            return f"document_or_upload_url:{reason}"

    # Pure "{niche} {city}" or "{city} {niche}" SEO title with zero brand tokens (e.g. "Austin Real Estate", "Klempner Berlin")
    words = re.findall(r"[a-zà-ÿ0-9]+", low)
    city_words = set(re.findall(r"[a-zà-ÿ0-9]+", (city or "").lower()))
    if len(words) >= 2 and city_words:
        has_city = any(w in city_words for w in words)
        non_generic_non_city = [
            w for w in words if w not in city_words and w not in _GENERIC_NICHE_WORDS
        ]
        if has_city and not non_generic_non_city:
            return f"generic_keyword_title:'{raw}'"
    return None


def map_website_discovery_state(
    *,
    website_url: str | None,
    website_status: str | None,
    existence_status: str | None,
    adequate_coverage: bool = False,
) -> str:
    """Differentiate website discovery states cleanly without ever conflating timeout/WAF with NO_WEBSITE_FOUND."""
    ws = (website_status or "").upper()
    ex = (existence_status or "").upper()

    if ws in ("BOT_PROTECTED", "ACCESS_RESTRICTED"):
        return "WEBSITE_RESTRICTED"
    if ws == "CONNECTION_TIMEOUT":
        return "WEBSITE_TIMEOUT"
    if ws in ("TEMPORARILY_UNAVAILABLE", "DNS_FAILURE", "SSL_OR_TLS_ERROR", "CONFIRMED_OFFLINE"):
        return "WEBSITE_UNAVAILABLE"
    if website_url:
        if ws in ("WORKING", "WORKING_WITH_REDIRECT"):
            return "WEBSITE_FOUND"
        return "WEBSITE_UNCONFIRMED"
    if ex in ("NO_WEBSITE_FOUND", "SOCIAL_ONLY", "DIRECTORY_ONLY") and adequate_coverage:
        return "NO_WEBSITE_FOUND"
    return "WEBSITE_UNCONFIRMED"


def has_distinct_street_number(addr_a: str | None, addr_b: str | None) -> bool:
    """Return True only when BOTH addresses carry explicit street numbers that clearly differ."""
    if not addr_a or not addr_b:
        return False
    a_first = addr_a.split(",", 1)[0].strip().lower()
    b_first = addr_b.split(",", 1)[0].strip().lower()
    m_a = _HAS_STREET_NUMBER_RE.search(a_first)
    m_b = _HAS_STREET_NUMBER_RE.search(b_first)
    if not m_a or not m_b:
        return False
    return m_a.group(0) != m_b.group(0) or a_first != b_first


def find_duplicate_groups(db: Session) -> dict[str, Any]:
    """Identify likely duplicates vs legitimate multi-branch records (read-only — never blindly merges!)."""
    leads = (
        db.execute(select(Lead).order_by(Lead.id.asc()))
        .scalars()
        .all()
    )

    by_name_city: dict[tuple[str, str], list[Lead]] = defaultdict(list)
    by_domain: dict[str, list[Lead]] = defaultdict(list)
    by_phone: dict[str, list[Lead]] = defaultdict(list)

    for lead in leads:
        if lead.normalized_name and lead.city:
            by_name_city[(lead.normalized_name, lead.city.strip().lower())].append(lead)
        if lead.root_domain:
            by_domain[lead.root_domain.strip().lower()].append(lead)
        if lead.normalized_phone:
            by_phone[lead.normalized_phone.strip()].append(lead)

    groups: list[dict[str, Any]] = []
    seen_group_sigs: set[tuple[int, ...]] = set()

    def _classify_group(match_key: str, match_type: str, members: list[Lead]) -> None:
        if len(members) < 2:
            return
        sig = tuple(sorted(m.id for m in members))
        if sig in seen_group_sigs:
            return
        seen_group_sigs.add(sig)

        domains = {m.root_domain.lower() for m in members if m.root_domain}
        has_junk = any(
            detect_invalid_business_name(m.business_name, city=m.city, website_url=m.website_url) is not None
            for m in members
        )
        # Check if members represent distinct branches (different explicit street numbers OR different real domains)
        distinct_branch = False
        if len(domains) > 1 and not has_junk:
            distinct_branch = True
        elif not domains and len(members) == 2 and has_distinct_street_number(members[0].address, members[1].address):
            distinct_branch = True

        if has_junk:
            classification = "junk_collision"
            recommended_action = "review_and_skip_invalid"
        elif distinct_branch:
            classification = "possible_branches"
            recommended_action = "keep_separate_review"
        else:
            classification = "likely_duplicate"
            recommended_action = "review_merge"

        groups.append(
            {
                "match_type": match_type,
                "match_key": match_key,
                "classification": classification,
                "recommended_action": recommended_action,
                "lead_count": len(members),
                "leads": [
                    {
                        "id": m.id,
                        "business_name": m.business_name,
                        "city": m.city,
                        "address": m.address,
                        "website_url": m.website_url,
                        "phone": m.phone,
                        "source": m.source,
                        "status": m.status,
                        "identity_status": m.identity_status,
                        "qualification_label": m.qualification_label,
                    }
                    for m in members
                ],
            }
        )

    for (nname, city), members in by_name_city.items():
        _classify_group(f"{nname} @ {city}", "normalized_name_city", members)
    for dom, members in by_domain.items():
        _classify_group(dom, "root_domain", members)
    for ph, members in by_phone.items():
        _classify_group(ph, "normalized_phone", members)

    counts = defaultdict(int)
    for g in groups:
        counts[g["classification"]] += 1

    return {
        "total_groups": len(groups),
        "counts": dict(counts),
        "groups": groups,
    }


def audit_data_quality_summary(db: Session) -> dict[str, Any]:
    """Read-only summary of invalid names, document URLs, identity status, and duplicate counts."""
    leads = db.execute(select(Lead)).scalars().all()
    invalid_records: list[dict[str, Any]] = []
    for lead in leads:
        reason = detect_invalid_business_name(
            lead.business_name, city=lead.city, website_url=lead.website_url
        )
        if reason:
            invalid_records.append(
                {
                    "id": lead.id,
                    "business_name": lead.business_name,
                    "city": lead.city,
                    "website_url": lead.website_url,
                    "source": lead.source,
                    "status": lead.status,
                    "qualification_label": lead.qualification_label,
                    "reason": reason,
                }
            )
    dupes = find_duplicate_groups(db)
    return {
        "total_leads": len(leads),
        "invalid_or_junk_count": len(invalid_records),
        "invalid_or_junk_leads": invalid_records,
        "duplicate_groups_count": dupes["total_groups"],
        "duplicate_counts": dupes["counts"],
    }
