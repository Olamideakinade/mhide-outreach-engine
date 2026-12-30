"""Normalization, canonical domain extraction, social URL detection, and suppression helpers."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import SuppressionEntry

# Multi-part public suffixes common in our target international markets.
_MULTIPART_TLDS = {
    "co.uk",
    "org.uk",
    "ac.uk",
    "gov.uk",
    "me.uk",
    "com.au",
    "net.au",
    "org.au",
    "edu.au",
    "co.nz",
    "org.nz",
    "co.za",
    "com.br",
    "co.jp",
    "co.in",
    "com.sg",
    "com.mx",
    "co.ie",
}

# Social profiles & link-in-bio services that should NOT count as a brand's own website.
SOCIAL_OR_LINKBIO_DOMAINS = {
    "instagram.com",
    "facebook.com",
    "fb.com",
    "fb.me",
    "m.facebook.com",
    "linktr.ee",
    "bio.link",
    "beacons.ai",
    "carrd.co",
    "tap.bio",
    "lnk.bio",
    "solo.to",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "youtube.com",
    "youtu.be",
    "yelp.com",
    "yell.com",
    "tripadvisor.com",
    "tripadvisor.co.uk",
    "foursquare.com",
    "wa.me",
    "whatsapp.com",
    "google.com",
    "g.page",
    "goo.gl",
    "sites.google.com",
}

_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:llc|l\.l\.c|inc|incorporated|ltd|limited|llp|pllc|pc|p\.c|corp|corporation|"
    r"co|company|gmbh|ag|bv|pty|plc|sarl|sas)\b\.?$",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_SIMPLE_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_business_name(name: str) -> str:
    """Normalize business name for duplicate detection (keeps original for display)."""
    text = (name or "").strip().lower()
    text = text.replace("&", " and ")
    text = _NON_ALNUM_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip()
    # Strip trailing legal suffix once or twice (e.g. "Pty Ltd")
    for _ in range(2):
        stripped = _LEGAL_SUFFIX_RE.sub("", text).strip()
        if stripped == text or not stripped:
            break
        text = stripped
    return text


def normalize_phone(phone: str | None) -> str | None:
    """Return digits-only normalized phone string if long enough to be meaningful."""
    if not phone:
        return None
    # If multiple semicolon-separated numbers appear in OSM, keep the first one.
    first = phone.split(";")[0].split(",")[0].strip()
    digits = re.sub(r"\D+", "", first)
    if len(digits) < 7:
        return None
    return digits


def extract_root_domain(host: str) -> str | None:
    """Reduce a hostname (e.g. www.clinic.co.uk) to its canonical root domain."""
    clean = (host or "").strip().lower().rstrip(".")
    if clean.startswith("www."):
        clean = clean[4:]
    if not clean or "." not in clean or " " in clean:
        return None
    parts = [p for p in clean.split(".") if p]
    if len(parts) < 2:
        return None
    last_two = ".".join(parts[-2:])
    if last_two in _MULTIPART_TLDS and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last_two


def is_social_or_linkbio_domain(root_domain: str | None, host: str | None = None) -> bool:
    """Return True if domain belongs to a social network or link-in-bio host."""
    candidates = {c.lower().removeprefix("www.") for c in (root_domain, host) if c}
    for cand in candidates:
        if cand in SOCIAL_OR_LINKBIO_DOMAINS:
            return True
        if any(cand.endswith(f".{d}") for d in SOCIAL_OR_LINKBIO_DOMAINS):
            return True
    return False


def split_website_and_social(
    raw_website: str | None, raw_social: str | None = None
) -> tuple[str | None, str | None, str | None]:
    """Clean raw URLs and classify social/link-in-bio URLs separately.

    Returns (website_url, root_domain, social_url).
    """
    website_url: str | None = None
    root_domain: str | None = None
    social_url: str | None = clean_url(raw_social)

    cleaned_site = clean_url(raw_website)
    if cleaned_site:
        parsed = urlparse(cleaned_site)
        host = (parsed.hostname or "").lower()
        root = extract_root_domain(host)
        if not root:
            cleaned_site = None
        elif is_social_or_linkbio_domain(root, host):
            if not social_url:
                social_url = cleaned_site
        else:
            website_url = cleaned_site
            root_domain = root

    return website_url, root_domain, social_url


def clean_url(raw_url: str | None) -> str | None:
    """Ensure a valid HTTP(S) URL string or return None."""
    if not raw_url:
        return None
    # OSM sometimes stores multiple semicolon-delimited URLs; take first valid one.
    value = raw_url.split(";")[0].strip()
    if not value:
        return None
    if value.lower().startswith(("mailto:", "tel:", "javascript:")):
        return None
    if not value.lower().startswith(("http://", "https://")):
        value = f"https://{value}"
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or "." not in parsed.hostname:
        return None
    return value


def normalize_email(raw_email: str | None) -> str | None:
    """Clean and lowercase a single email string; return None if obviously malformed or space-broken."""
    if not raw_email:
        return None
    first = raw_email.split(";")[0].split(",")[0].strip()
    if first.lower().startswith("mailto:"):
        first = first[7:].strip()
    if "?" in first:
        first = first.split("?", 1)[0].strip()
    first = first.lower().strip(" <>\"'.,;:")
    if " " in first or "\t" in first or "\n" in first or ".." in first:
        return None
    if not _SIMPLE_EMAIL_RE.match(first):
        return None
    return first


_COMMON_EMAIL_DOMAIN_TYPOS: set[str] = {
    "gmial.com", "gmal.com", "gmai.com", "gmail.co", "gmail.cm", "gamil.com",
    "gnail.com", "hotmial.com", "hotmal.com", "hotmai.com", "hotmail.co",
    "outlok.com", "outloo.com", "oulook.com", "yaho.com", "yahooo.com",
    "yhaoo.com", "icloud.co", "iclod.com",
}


def detect_email_typo_reason(raw_email: str | None) -> str | None:
    """Return human-readable explanation if an email has a typo/space that would hard-bounce."""
    if not raw_email or not raw_email.strip():
        return "Email is empty"
    cleaned = raw_email.strip().lower()
    if " " in cleaned or "\t" in cleaned:
        return f"Contains stray space inside email ('{cleaned}')"
    if ".." in cleaned:
        return "Contains consecutive dots ('..')"
    if "@" not in cleaned:
        return "Missing '@' symbol"
    dom = cleaned.rsplit("@", 1)[-1]
    if dom in _COMMON_EMAIL_DOMAIN_TYPOS:
        return f"Common domain typo detected ('@{dom}')"
    if not _SIMPLE_EMAIL_RE.match(cleaned):
        return "Invalid email syntax"
    return None


def is_suppressed(
    db: Session,
    *,
    email: str | None = None,
    domain: str | None = None,
) -> bool:
    """Check whether an email address or its domain is on the global suppression list."""
    checks: set[str] = set()
    clean_email = normalize_email(email)
    if clean_email:
        checks.add(clean_email)
        email_domain = clean_email.split("@", 1)[1]
        checks.add(email_domain)
        root = extract_root_domain(email_domain)
        if root:
            checks.add(root)
    if domain:
        clean_dom = domain.strip().lower().removeprefix("www.")
        checks.add(clean_dom)
        root = extract_root_domain(clean_dom)
        if root:
            checks.add(root)

    if not checks:
        return False

    stmt = select(SuppressionEntry.id).where(SuppressionEntry.value.in_(checks)).limit(1)
    return db.execute(stmt).scalar_one_or_none() is not None
