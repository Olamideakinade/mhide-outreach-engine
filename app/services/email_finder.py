"""Email discovery waterfall (same-domain crawler + junk filter + ranker) and DNS/MX verifier."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import dns.exception
import dns.resolver
import httpx
from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import EmailVerifierAdapter, VerificationResult
from app.models import Campaign, Contact, Lead
from app.services.normalization import extract_root_domain, is_suppressed, normalize_email

logger = logging.getLogger(__name__)

_STRICT_EMAIL_RE = re.compile(
    r"\b([a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24})\b"
)
_OBFUSCATED_EMAIL_RE = re.compile(
    r"\b([a-zA-Z0-9._%+\-]{1,64})\s*(?:\[at\]|\(at\)|\sat\s)\s*"
    r"([a-zA-Z0-9.\-]{1,253})\s*(?:\[dot\]|\(dot\)|\sdot\s)\s*([a-zA-Z]{2,24})\b",
    re.IGNORECASE,
)

_ASSET_TLDS = {
    "png",
    "jpg",
    "jpeg",
    "gif",
    "webp",
    "svg",
    "ico",
    "css",
    "js",
    "mjs",
    "woff",
    "woff2",
    "ttf",
    "map",
    "json",
    "pdf",
    "mp4",
    "mp3",
}

_JUNK_DOMAINS = {
    "example.com",
    "example.org",
    "domain.com",
    "yourdomain.com",
    "email.com",
    "test.com",
    "sentry.io",
    "wixpress.com",
    "squarespace.com",
    "godaddy.com",
    "wordpress.org",
    "wordpress.com",
    "w3.org",
    "schema.org",
    "googleapis.com",
    "cloudflare.com",
    "gravatar.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "linkedin.com",
    "youtube.com",
}

_DISPOSABLE_DOMAINS = {
    "mailinator.com",
    "guerrillamail.com",
    "tempmail.com",
    "10minutemail.com",
    "yopmail.com",
    "trashmail.com",
    "sharklasers.com",
    "dispostable.com",
    "getnada.com",
    "temp-mail.org",
}

_TYPO_DOMAINS = {
    "gmial.com": "gmail.com",
    "gmal.com": "gmail.com",
    "gamil.com": "gmail.com",
    "gnail.com": "gmail.com",
    "yaho.com": "yahoo.com",
    "yahooo.com": "yahoo.com",
    "hotmal.com": "hotmail.com",
    "outlok.com": "outlook.com",
    "iclod.com": "icloud.com",
}

_FREE_WEBMAIL_DOMAINS = {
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

_BLOCKED_LOCAL_PARTS = {
    "noreply",
    "no-reply",
    "no_reply",
    "donotreply",
    "do-not-reply",
    "mailer-daemon",
    "postmaster",
    "abuse",
    "privacy",
    "gdpr",
    "dpo",
    "dmca",
    "jobs",
    "careers",
    "recruitment",
    "hr",
    "press",
    "media",
    "webmaster",
    "hostmaster",
    "unsubscribe",
    "security",
    "compliance",
    "example",
    "yourname",
    "name",
    "first",
    "last",
    "firstname",
    "lastname",
    "first.last",
    "user",
    "email",
    "test",
    "john.doe",
    "jane.doe",
    "filler",
}

_NON_BUYER_LOCAL_PARTS = {
    "checkin",
    "check-in",
    "check_in",
    "reservations",
    "reservation",
    "reservationsdesk",
    "booking",
    "bookings",
    "appointment",
    "appointments",
    "frontdesk",
    "front-desk",
    "reception",
    "desk",
    "concierge",
    "support",
    "help",
    "helpdesk",
    "customerservice",
    "service",
    "billing",
    "accounts",
    "accounting",
    "orders",
    "shipping",
    "returns",
}

_GOOD_GENERIC_LOCAL_PARTS = {
    "hello": 78,
    "hi": 76,
    "hey": 74,
    "contact": 76,
    "enquiries": 74,
    "inquiries": 74,
    "enquiry": 73,
    "inquiry": 73,
    "welcome": 70,
    "studio": 70,
    "team": 68,
    "office": 66,
    "sales": 62,
    "admin": 58,
    "info": 60,
    # Non-buyer / front-desk / reservation inboxes ranked far below owner/brand emails
    "frontdesk": 22,
    "reception": 22,
    "desk": 20,
    "concierge": 20,
    "bookings": 18,
    "booking": 18,
    "appointments": 18,
    "appointment": 18,
    "reservations": 16,
    "reservation": 16,
    "reservationsdesk": 14,
    "checkin": 14,
    "check-in": 14,
    "check_in": 14,
    "support": 16,
    "help": 16,
    "helpdesk": 14,
    "customerservice": 14,
    "service": 16,
    "accounts": 14,
    "accounting": 14,
    "billing": 12,
    "orders": 12,
    "shipping": 12,
    "returns": 12,
}

_PERSONAL_ROLE_LOCAL_PARTS = {
    "founder",
    "owner",
    "ceo",
    "director",
    "partner",
    "manager",
    "principal",
    "managing",
    "doctor",
    "dr",
    "dds",
    "dmd",
    "esq",
    "attorney",
    "solicitor",
}


def is_non_buyer_email(email: str | None) -> bool:
    """Return True if an inbox belongs to front-desk/reservations/support/billing rather than a buyer."""
    clean = normalize_email(email or "")
    if not clean or "@" not in clean:
        return False
    local = clean.split("@", 1)[0].lower()
    if local in _NON_BUYER_LOCAL_PARTS:
        return True
    # Catch patterns like "comocuisineres@" (reservations suffix) or "cliniccheckin@"
    if any(
        local.endswith(suffix)
        for suffix in (
            "reservations",
            "reservation",
            "frontdesk",
            "checkin",
            "billing",
            "helpdesk",
            "support",
        )
    ):
        return True
    return False

_CONTACT_PATH_HINTS = (
    "contact",
    "kontakt",
    "contacto",
    "contatti",
    "get-in-touch",
    "about",
    "team",
    "staff",
    "people",
    "doctor",
    "provider",
    "attorney",
    "book",
    "schedule",
    "appointment",
    "location",
    "imprint",
    "impressum",
    "legal",
)

_FALLBACK_CONTACT_PATHS = (
    "/contact",
    "/contact-us",
    "/kontakt",
    "/impressum",
    "/about",
    "/about-us",
    "/our-team",
    "/team",
)


@dataclass
class EmailFinderSummary:
    """Aggregate metrics returned after finding/verifying emails for a campaign."""

    campaign_id: int
    processed: int = 0
    leads_with_valid_email: int = 0
    leads_routed_to_call_dm: int = 0
    contacts_saved: int = 0
    invalid_filtered: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_junk_email(email: str) -> bool:
    """Return True if email looks like a placeholder, asset filename, or non-contact trap."""
    clean = normalize_email(email)
    if not clean:
        return True
    local, domain = clean.split("@", 1)
    tld = domain.rsplit(".", 1)[-1]
    if tld in _ASSET_TLDS:
        return True
    if domain in _JUNK_DOMAINS or any(domain.endswith(f".{d}") for d in _JUNK_DOMAINS):
        return True
    if local in _BLOCKED_LOCAL_PARTS:
        return True
    if local.startswith(("noreply", "no-reply", "donotreply")):
        return True
    if len(local) > 40 and re.fullmatch(r"[0-9a-f\-]+", local):
        # Long hex/UUID addresses (e.g. sentry/tracking)
        return True
    return False


def classify_and_rank_email(
    email: str,
    lead_root_domain: str | None = None,
    *,
    source: str | None = None,
) -> tuple[str, int]:
    """Return (contact_type, rank_score) prioritizing decision-makers, official brand domains & on-site sources."""
    local, domain = email.split("@", 1)
    root = extract_root_domain(domain) or domain

    if is_non_buyer_email(email):
        contact_type = "generic"
        score = _GOOD_GENERIC_LOCAL_PARTS.get(local, 15)
    elif local in _GOOD_GENERIC_LOCAL_PARTS:
        contact_type = "generic"
        score = _GOOD_GENERIC_LOCAL_PARTS[local]
    elif local in _PERSONAL_ROLE_LOCAL_PARTS or local.startswith(("dr.", "dr_")):
        contact_type = "personal"
        score = 94
    elif re.fullmatch(r"[a-z]{2,20}(?:\.[a-z]{2,20})?", local):
        contact_type = "personal"
        score = 86
    else:
        contact_type = "unknown"
        score = 55

    # Keep non-buyer inboxes capped low even on matching official domains
    if is_non_buyer_email(email):
        if lead_root_domain and root == lead_root_domain.lower():
            score += 5
        return contact_type, max(1, min(30, score))

    if lead_root_domain and root == lead_root_domain.lower():
        score += 15
    elif root in _FREE_WEBMAIL_DOMAINS:
        score -= 12

    if source in ("website", "manual"):
        score += 5
    elif source == "search":
        # Search snippets are less authoritative than crawled official website pages
        score -= 10

    return contact_type, max(1, min(100, score))


def describe_email_verification_consistency(contact: Contact) -> dict[str, Any]:
    """Single canonical interpretation of email validity, MX check, and public verification.

    Hard rule: Never silently upgrade uncertain, legacy UNVERIFIED, personal webmail,
    or MX-only addresses to verified business emails.
    """
    vs = str(contact.verification_status or "unverified").strip().lower()
    es = str(contact.email_status or "UNVERIFIED").strip().upper()
    mx = contact.mx_valid
    disposable = bool(contact.is_disposable)

    if vs == "bounced":
        return {"is_verified_business_email": False, "label": "Bounced", "tone": "danger", "mx_label": "Failed" if mx is False else ("Passed" if mx is True else "Not checked")}
    if vs == "invalid" or disposable or mx is False or es in ("INVALID_SYNTAX", "DOMAIN_NOT_FOUND", "CONFLICTING_EMAIL"):
        return {"is_verified_business_email": False, "label": "Invalid", "tone": "danger", "mx_label": "Failed" if mx is False else "Not checked"}
    if vs == "risky":
        return {"is_verified_business_email": False, "label": "Risky", "tone": "warn", "mx_label": "Passed" if mx is True else "Not checked"}

    mx_label = "Passed" if mx is True else ("Failed" if mx is False else "Not checked")
    if vs == "valid" and es == "VERIFIED_PUBLIC_BUSINESS_EMAIL":
        return {"is_verified_business_email": True, "label": "Verified Public", "tone": "ok", "mx_label": mx_label}
    if vs == "valid" and es == "VERIFIED_BUSINESS_DOMAIN":
        return {"is_verified_business_email": True, "label": "Verified Domain", "tone": "ok", "mx_label": mx_label}
    if vs == "valid" and es == "PERSONAL_EMAIL":
        return {"is_verified_business_email": False, "label": "Personal (MX OK)", "tone": "warn", "mx_label": mx_label}
    if vs == "valid" and es == "ROLE_BASED_EMAIL":
        return {"is_verified_business_email": False, "label": "Role Inbox (MX OK)", "tone": "warn", "mx_label": mx_label}
    if vs == "valid" and es == "MX_AVAILABLE_UNCONFIRMED_MAILBOX":
        return {"is_verified_business_email": False, "label": "MX OK (Unconfirmed)", "tone": "warn", "mx_label": mx_label}
    if vs == "valid":
        # Legacy row with verification_status='valid' but email_status='UNVERIFIED' (or unset)
        return {"is_verified_business_email": False, "label": "MX OK (Unverified)", "tone": "warn", "mx_label": mx_label}
    return {"is_verified_business_email": False, "label": "Unverified", "tone": "warn", "mx_label": mx_label}


def describe_contact_verification_tier(
    contact: Contact,
    lead_root_domain: str | None = None,
) -> dict[str, Any]:
    """Return honest verification tier metadata distinguishing domain MX from confirmed mailbox existence."""
    v_status = contact.verification_status or "unverified"
    src = (contact.source or "unknown").lower()
    c_root = extract_root_domain(contact.domain or "") or (contact.domain or "").lower()
    l_root = (lead_root_domain or "").lower().removeprefix("www.")

    if v_status == "invalid" or contact.is_disposable or contact.mx_valid is False:
        return {
            "tier": "invalid",
            "label": "Invalid / No Mail Server",
            "safe_for_auto_send": False,
            "note": "Domain has no valid mail server or failed syntax/disposable check.",
        }
    if is_non_buyer_email(contact.email):
        return {
            "tier": "non_buyer_inbox",
            "label": "Non-Buyer / Front-Desk Inbox",
            "safe_for_auto_send": False,
            "note": "Reservations, check-in, front-desk, or support inbox rarely reaches the owner — find a decision-maker email first.",
        }
    if v_status == "risky":
        return {
            "tier": "risky",
            "label": "Risky / Uncertain Match",
            "safe_for_auto_send": False,
            "note": "Uncertain match or typo risk — manual verification required before sending.",
        }
    mx_confirmed = (contact.mx_valid is True) or (
        v_status == "valid" and contact.mx_valid is not False
    )
    if v_status != "valid" or not mx_confirmed:
        return {
            "tier": "dns_unconfirmed",
            "label": "DNS Unconfirmed",
            "safe_for_auto_send": False,
            "note": "DNS MX check did not complete; mailbox and domain unconfirmed.",
        }
    # MX is valid — remember MX proves domain accepts mail, NOT SMTP mailbox existence!
    if src in ("website", "manual", "overpass", "nominatim", "osm"):
        if l_root and c_root == l_root:
            return {
                "tier": "onsite_domain_mx",
                "label": "On-Site Official Domain · MX Valid",
                "safe_for_auto_send": True,
                "note": "Published directly on official business site/listing; domain MX accepts mail (mailbox not SMTP-probed).",
            }
        if c_root in _FREE_WEBMAIL_DOMAINS:
            return {
                "tier": "onsite_webmail_mx",
                "label": "Published Webmail · MX Valid",
                "safe_for_auto_send": True,
                "note": "Published on business site/listing using consumer webmail.",
            }
        return {
            "tier": "published_custom_mx",
            "label": "Published Email · MX Valid",
            "safe_for_auto_send": True,
            "note": "Published on business listing; domain MX accepts mail.",
        }

    # Third-party search snippet source
    if l_root and c_root == l_root:
        return {
            "tier": "search_domain_mx",
            "label": "Search Snippet · Domain MX Only",
            "safe_for_auto_send": False,
            "note": "Found via web search snippet on matching domain; MX confirms domain receives mail, not individual mailbox.",
        }
    return {
        "tier": "search_unconfirmed_mx",
        "label": "Search Match · Unconfirmed Mailbox",
        "safe_for_auto_send": False,
        "note": "Found via external search snippet; review manually before sending.",
    }


def decode_cloudflare_email(hex_str: str) -> str | None:
    """Decode Cloudflare `data-cfemail` XOR-obfuscated hex string into plain email."""
    clean_hex = (hex_str or "").strip()
    if "#" in clean_hex:
        clean_hex = clean_hex.rsplit("#", 1)[-1].strip()
    if len(clean_hex) < 6 or len(clean_hex) % 2 != 0:
        return None
    try:
        key = int(clean_hex[:2], 16)
        chars = [chr(int(clean_hex[i : i + 2], 16) ^ key) for i in range(2, len(clean_hex), 2)]
        return normalize_email("".join(chars))
    except ValueError:
        return None


def extract_emails_from_html(html: str) -> list[str]:
    """Extract cleaned, deduplicated, non-junk email addresses from HTML content."""
    found: list[str] = []
    seen: set[str] = set()

    def _add(raw: str | None) -> None:
        clean = normalize_email(raw)
        if clean and clean not in seen and not is_junk_email(clean):
            seen.add(clean)
            found.append(clean)

    soup = BeautifulSoup(html, "lxml")

    # 1. Explicit mailto: links (highest confidence)
    for link in soup.select('a[href^="mailto:" i]'):
        _add(link.get("href"))

    # 1b. Cloudflare Email Protection (`data-cfemail` attributes & `/cdn-cgi/l/email-protection#...` links)
    for cf_el in soup.select("[data-cfemail]"):
        _add(decode_cloudflare_email(str(cf_el.get("data-cfemail") or "")))
    for cf_link in soup.select('a[href*="email-protection#" i]'):
        _add(decode_cloudflare_email(str(cf_link.get("href") or "")))

    # 2. Structured data JSON-LD blocks
    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        script_text = script.get_text(" ", strip=True)
        for match in _STRICT_EMAIL_RE.findall(script_text):
            _add(match)

    # 3. Visible text (strip scripts/styles to avoid JS false positives)
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(" ", strip=True)
    for match in _STRICT_EMAIL_RE.findall(text):
        _add(match)
    for local, domain_body, tld in _OBFUSCATED_EMAIL_RE.findall(text):
        _add(f"{local}@{domain_body}.{tld}")

    return found


_DIRECTORY_PATH_PATTERNS = (
    "/findanagent",
    "/find-an-agent",
    "/find-agent",
    "/agents/",
    "/agent-directory",
    "/members/",
    "/member-directory",
    "/artists/",
    "/artist-directory",
    "/directory/",
    "/staff-directory",
    "/dealers/",
    "studio-tour",
    "/vendors/",
)


def is_directory_or_member_page(url: str | None) -> bool:
    """Return True if URL looks like a multi-person directory/agent/artist listing page."""
    if not url:
        return False
    low = url.strip().lower()
    return any(pat in low for pat in _DIRECTORY_PATH_PATTERNS)


def _cap_personal_webmail(emails: list[str], *, max_personal: int = 2) -> list[str]:
    """Keep business-domain emails untouched while capping scraped personal webmail addresses."""
    kept: list[str] = []
    personal_count = 0
    for em in emails:
        dom = em.rsplit("@", 1)[-1].lower() if "@" in em else ""
        if dom in _FREE_WEBMAIL_DOMAINS:
            if personal_count >= max_personal:
                continue
            personal_count += 1
        kept.append(em)
    return kept


def _discover_contact_links(html: str, base_url: str, root_domain: str) -> list[str]:
    """Find same-domain internal links likely to hold contact emails (skips member/agent directories)."""
    soup = BeautifulSoup(html, "lxml")
    candidates: list[str] = []
    seen: set[str] = {base_url.rstrip("/")}

    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            continue
        if extract_root_domain(parsed.hostname) != root_domain:
            continue
        clean = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
        if clean in seen or is_directory_or_member_page(clean):
            continue
        label = (a.get_text(" ", strip=True) + " " + parsed.path).lower()
        if any(hint in label for hint in _CONTACT_PATH_HINTS):
            seen.add(clean)
            candidates.append(clean)

    # Add common fallback paths if homepage didn't link them explicitly
    parsed_base = urlparse(base_url)
    origin = f"{parsed_base.scheme}://{parsed_base.netloc}"
    for path in _FALLBACK_CONTACT_PATHS:
        full = f"{origin}{path}".rstrip("/")
        if full not in seen:
            seen.add(full)
            candidates.append(full)

    return candidates[:5]


def _can_fetch_url(url: str, user_agent: str, robots_cache: dict[str, RobotFileParser | None]) -> bool:
    parsed = urlparse(url)
    origin = f"{parsed.scheme}://{parsed.netloc}"
    rp = robots_cache.get(origin)
    if rp is None:
        return True
    try:
        return rp.can_fetch(user_agent, url)
    except Exception:
        return True


async def crawl_site_for_emails(
    start_url: str,
    *,
    root_domain: str,
    max_pages: int = 5,
    timeout_seconds: float = 8.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[str]:
    """Shallow same-domain crawl across homepage + contact/about/team pages."""
    ua = "MhideContactFinder/0.1"
    headers = {"User-Agent": ua, "Accept": "text/html,application/xhtml+xml"}
    all_emails: list[str] = []
    seen: set[str] = set()
    robots_cache: dict[str, RobotFileParser | None] = {}

    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        headers=headers,
        transport=transport,
    ) as client:
        # Polite robots.txt check (non-blocking if missing/404)
        parsed_start = urlparse(start_url)
        origin = f"{parsed_start.scheme}://{parsed_start.netloc}"
        try:
            r_resp = await client.get(f"{origin}/robots.txt")
            if r_resp.status_code == 200 and r_resp.text:
                rp = RobotFileParser()
                rp.parse(r_resp.text.splitlines())
                robots_cache[origin] = rp
            else:
                robots_cache[origin] = None
        except httpx.HTTPError:
            robots_cache[origin] = None

        if is_directory_or_member_page(start_url) or not _can_fetch_url(start_url, ua, robots_cache):
            return []

        try:
            home_resp = await client.get(start_url)
            if home_resp.status_code >= 400:
                return []
            home_html = home_resp.text
            final_base = str(home_resp.url)
        except httpx.HTTPError:
            return []

        if is_directory_or_member_page(final_base):
            return []

        for email in _cap_personal_webmail(extract_emails_from_html(home_html), max_personal=2):
            if email not in seen:
                seen.add(email)
                all_emails.append(email)

        next_urls = _discover_contact_links(home_html, final_base, root_domain)
        fetched = 1
        for url in next_urls:
            if fetched >= max_pages:
                break
            # Stop early once we already have a domain-matched personal or hello/contact email
            if any(
                extract_root_domain(e.split("@", 1)[1]) == root_domain
                and classify_and_rank_email(e, root_domain)[1] >= 80
                for e in all_emails
            ):
                break
            if not _can_fetch_url(url, ua, robots_cache):
                continue
            try:
                resp = await client.get(url)
                fetched += 1
                if resp.status_code >= 400:
                    continue
                for email in extract_emails_from_html(resp.text):
                    if email not in seen:
                        seen.add(email)
                        all_emails.append(email)
            except httpx.HTTPError:
                fetched += 1
                continue

    return all_emails


class MXOnlyVerifier(EmailVerifierAdapter):
    """Free local email verifier: syntax + typo + disposable + cached DNS/MX lookup."""

    name = "mx_only"

    def __init__(self, *, dns_timeout: float = 5.0, resolver: Any | None = None) -> None:
        self.dns_timeout = dns_timeout
        self._resolver = resolver
        self._allow_doh_fallback = resolver is None
        self._mx_cache: dict[str, tuple[bool | None, list[str], str | None]] = {}

    def _get_resolver(self) -> Any:
        if self._resolver is not None:
            return self._resolver
        resolver = dns.resolver.Resolver()
        resolver.lifetime = self.dns_timeout
        resolver.timeout = self.dns_timeout
        self._resolver = resolver
        return resolver

    def _lookup_mx_doh(self, domain: str) -> tuple[bool | None, list[str], str | None]:
        """Fallback DNS-over-HTTPS MX lookup (works when local UDP 53 times out)."""
        endpoints = (
            ("https://dns.google/resolve", {"name": domain, "type": "MX"}),
            ("https://cloudflare-dns.com/dns-query", {"name": domain, "type": "MX"}),
        )
        headers = {"Accept": "application/dns-json"}
        for url, params in endpoints:
            try:
                resp = httpx.get(url, params=params, headers=headers, timeout=self.dns_timeout)
                if resp.status_code != 200:
                    continue
                data = resp.json()
                status_code = data.get("Status")
                if status_code == 3:
                    return False, [], "Domain does not exist (NXDOMAIN via DoH)"
                answers = data.get("Answer") or []
                mx_entries: list[tuple[int, str]] = []
                for ans in answers:
                    if ans.get("type") == 15 and ans.get("data"):
                        parts = str(ans["data"]).split(None, 1)
                        if len(parts) == 2:
                            try:
                                pref = int(parts[0])
                            except ValueError:
                                pref = 10
                            host = parts[1].rstrip(".").lower()
                            mx_entries.append((pref, host))
                if mx_entries:
                    mx_entries.sort()
                    if len(mx_entries) == 1 and mx_entries[0][1] == "":
                        return False, [], "Null MX record (domain rejects email)"
                    hosts = [h for _, h in mx_entries if h]
                    return bool(hosts), hosts, "Resolved via DoH"
                # No MX answer — check A record fallback via DoH
                a_resp = httpx.get(
                    url,
                    params={"name": domain, "type": "A"},
                    headers=headers,
                    timeout=self.dns_timeout,
                )
                if a_resp.status_code == 200:
                    a_data = a_resp.json()
                    if any(a.get("type") == 1 for a in (a_data.get("Answer") or [])):
                        return True, [domain], "No MX record; A-record fallback via DoH"
                return False, [], "No MX or A record found (via DoH)"
            except (httpx.HTTPError, ValueError):
                continue
        return None, [], "DNS timeout/error (UDP & DoH unavailable)"

    def _lookup_mx(self, domain: str) -> tuple[bool | None, list[str], str | None]:
        key = domain.lower().strip()
        if key in self._mx_cache:
            return self._mx_cache[key]

        use_doh_fallback = self._allow_doh_fallback
        res: tuple[bool | None, list[str], str | None]
        try:
            resolver = self._get_resolver()
        except dns.resolver.NoResolverConfiguration as exc:
            if use_doh_fallback:
                res = self._lookup_mx_doh(key)
            else:
                res = (None, [], f"No local DNS resolver configured: {exc}")
            self._mx_cache[key] = res
            return res

        try:
            answers = resolver.resolve(key, "MX")
            hosts = sorted(
                (int(r.preference), str(r.exchange).rstrip(".").lower())
                for r in answers
            )
            # RFC 7505 null MX ("0 .") explicitly signals domain does not accept email.
            if len(hosts) == 1 and hosts[0][1] == "":
                res = (False, [], "Null MX record (domain rejects email)")
            else:
                mx_list = [h for _, h in hosts if h]
                res = (bool(mx_list), mx_list, None if mx_list else "Empty MX record")
        except dns.resolver.NXDOMAIN:
            res = (False, [], "Domain does not exist (NXDOMAIN)")
        except dns.resolver.NoAnswer:
            # RFC 5321 fallback: domain may still accept mail via A record.
            try:
                resolver.resolve(key, "A")
                res = (True, [key], "No MX record; A-record fallback present")
            except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer, dns.resolver.NoNameservers):
                res = (False, [], "No MX or A record found")
            except dns.exception.DNSException as exc:
                res = self._lookup_mx_doh(key) if use_doh_fallback else (None, [], f"DNS timeout/error: {type(exc).__name__}")
        except dns.resolver.NoNameservers:
            res = (False, [], "No nameservers available for domain")
        except dns.exception.DNSException as exc:
            res = self._lookup_mx_doh(key) if use_doh_fallback else (None, [], f"DNS timeout/error: {type(exc).__name__}")

        self._mx_cache[key] = res
        return res

    async def verify(self, email: str) -> VerificationResult:
        clean = normalize_email(email)
        if not clean:
            return VerificationResult(
                email=email,
                syntax_valid=False,
                is_disposable=False,
                mx_valid=False,
                status="invalid",
                detail="Malformed email syntax",
            )

        domain = clean.split("@", 1)[1]
        if domain in _DISPOSABLE_DOMAINS:
            return VerificationResult(
                email=clean,
                syntax_valid=True,
                is_disposable=True,
                mx_valid=None,
                status="invalid",
                detail="Disposable/temporary email domain",
            )

        if domain in _TYPO_DOMAINS:
            return VerificationResult(
                email=clean,
                syntax_valid=True,
                is_disposable=False,
                mx_valid=False,
                status="risky",
                detail=f"Likely typo (did you mean {_TYPO_DOMAINS[domain]}?)",
            )

        import asyncio

        mx_valid, mx_hosts, detail = await asyncio.to_thread(self._lookup_mx, domain)
        if mx_valid is True:
            status = "valid"
            if not detail:
                detail = "Domain MX records verified (confirms domain accepts mail; individual mailbox not SMTP-probed)"
        elif mx_valid is False:
            status = "invalid"
        else:
            status = "unverified"

        return VerificationResult(
            email=clean,
            syntax_valid=True,
            is_disposable=False,
            mx_valid=mx_valid,
            mx_hosts=mx_hosts,
            status=status,
            detail=detail,
        )


def classify_email_status_10(
    *,
    email: str,
    syntax_valid: bool,
    is_disposable: bool,
    mx_valid: bool | None,
    source: str,
    ownership_ok: bool,
    ownership_confidence: float,
    lead_root_domain: str | None = None,
    contact_type: str = "unknown",
    detail: str | None = None,
) -> str:
    """Return the exact 10-value honest email verification status without ever overclaiming mailbox existence."""
    if not syntax_valid or not email or "@" not in email:
        return "INVALID_SYNTAX"
    if not ownership_ok:
        return "CONFLICTING_EMAIL"
    if is_disposable or mx_valid is False:
        return "DOMAIN_NOT_FOUND"
    if mx_valid is None:
        return "UNVERIFIED"

    local, dom = email.strip().lower().split("@", 1)
    c_root = extract_root_domain(dom) or dom.removeprefix("www.")
    l_root = (lead_root_domain or "").lower().removeprefix("www.")
    is_primary_source = source in ("website", "manual", "osm", "overpass", "nominatim")

    if c_root in _FREE_WEBMAIL_DOMAINS:
        if is_primary_source:
            return "PERSONAL_EMAIL"
        return "MX_AVAILABLE_UNCONFIRMED_MAILBOX"

    if is_primary_source and l_root and c_root == l_root and ownership_confidence >= 0.85:
        return "VERIFIED_PUBLIC_BUSINESS_EMAIL"
    if is_primary_source and contact_type == "personal":
        return "PERSONAL_EMAIL"
    if is_primary_source and local in _GOOD_GENERIC_LOCAL_PARTS:
        return "ROLE_BASED_EMAIL"
    if l_root and c_root == l_root and source == "search":
        return "MX_AVAILABLE_UNCONFIRMED_MAILBOX"
    if mx_valid is True and ownership_confidence >= 0.7:
        return "VERIFIED_BUSINESS_DOMAIN"
    return "MX_AVAILABLE_UNCONFIRMED_MAILBOX"


async def find_and_verify_for_lead(
    db: Session,
    lead: Lead,
    *,
    verifier: EmailVerifierAdapter | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, int, int]:
    """Discover, verify, rank, and persist emails for one lead.

    Returns (has_valid_primary, saved_count, invalid_count).
    """
    active_verifier = verifier or MXOnlyVerifier()
    candidates: dict[str, str] = {}

    # 1. Existing contacts (e.g., from OpenStreetMap tags)
    existing_contacts = db.execute(
        select(Contact).where(Contact.lead_id == lead.id)
    ).scalars().all()
    existing_map = {c.email: c for c in existing_contacts}
    for c in existing_contacts:
        if not is_junk_email(c.email):
            candidates[c.email] = c.source

    # 2. Crawl brand's own live site if available
    if lead.website_url and lead.root_domain:
        site_url = lead.audit.final_url if (lead.audit and lead.audit.final_url) else lead.website_url
        if not (lead.audit and lead.audit.is_parked_or_dead):
            crawled = await crawl_site_for_emails(
                site_url,
                root_domain=lead.root_domain,
                transport=transport,
            )
            for email in crawled:
                candidates.setdefault(email, "website")

    # 2b. Crawl direct link-in-bio / public profile URL when no standalone website email was found yet
    if not candidates and lead.social_url and transport is None:
        soc_low = lead.social_url.lower()
        is_direct_bio = any(
            h in soc_low for h in ("linktr.ee/", "beacons.ai/", "carrd.co", "bio.site/", "lnk.bio/")
        )
        if is_direct_bio or any(
            h in soc_low for h in ("treatwell.", "fresha.com/", "booksy.com/")
        ):
            try:
                async with httpx.AsyncClient(
                    timeout=6.0,
                    follow_redirects=True,
                    headers={
                        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
                        "Accept": "text/html,application/xhtml+xml",
                    },
                ) as bio_client:
                    b_resp = await bio_client.get(lead.social_url)
                    if b_resp.status_code < 400 and b_resp.text:
                        from app.services.scanner import is_email_plausibly_owned_by_lead

                        src_kind = "website" if is_direct_bio else "search"
                        for em in extract_emails_from_html(b_resp.text):
                            if is_email_plausibly_owned_by_lead(lead, em, source=src_kind):
                                candidates.setdefault(em, src_kind)
            except Exception as exc:
                logger.debug("Bio/social email check skipped for lead %s: %s", lead.id, exc)

    # 3. Automatic enrichment (official Search API + Clearbit + custom email domain inference)
    newly_attached_site = False
    if not candidates and transport is None:
        try:
            from app.services.scanner import is_email_plausibly_owned_by_lead
            from app.services.web_enricher import enrich_missing_contact_channels

            found_emails, found_site = await enrich_missing_contact_channels(
                lead.business_name,
                lead.city,
                has_website=bool(lead.website_url),
                country_code=lead.country_code,
            )
            if found_site and not lead.website_url:
                lead.website_url = found_site
                lead.root_domain = extract_root_domain(urlparse(found_site).hostname or "")
                newly_attached_site = True
                if lead.root_domain:
                    crawled_new = await crawl_site_for_emails(
                        found_site,
                        root_domain=lead.root_domain,
                    )
                    for email in crawled_new:
                        if is_email_plausibly_owned_by_lead(lead, email, source="website"):
                            candidates.setdefault(email, "website")
            for email in found_emails:
                if not is_junk_email(email) and is_email_plausibly_owned_by_lead(
                    lead, email, source="search"
                ):
                    candidates.setdefault(email, "search")
        except Exception as exc:
            logger.debug("Auto enrichment skipped for lead %s: %s", lead.id, exc)

    # 3b. If lead still has no website URL, infer from any custom non-free email domain
    if not lead.website_url and candidates:
        try:
            from app.services.web_enricher import infer_website_from_email

            for em in candidates:
                inferred_site, inferred_root = infer_website_from_email(
                    em, country_code=lead.country_code
                )
                if inferred_site and inferred_root:
                    lead.website_url = inferred_site
                    lead.root_domain = inferred_root
                    newly_attached_site = True
                    break
        except Exception as exc:
            logger.debug("Email-domain website inference skipped for lead %s: %s", lead.id, exc)

    # 3c. ALWAYS re-audit when a website was newly discovered so audit never says "No website listed"
    if newly_attached_site and lead.website_url and transport is None:
        try:
            from app.services.scanner import audit_lead_website, persist_lead_audit

            attached_root = lead.root_domain
            audit_res = await audit_lead_website(lead, use_pagespeed=False)
            if audit_res.website_status == "IDENTITY_MISMATCH":
                # Wrong business/city website! Detach immediately and drop emails from that domain.
                lead.website_url = None
                lead.root_domain = None
                if attached_root:
                    candidates = {
                        em: src
                        for em, src in candidates.items()
                        if (extract_root_domain(em.split("@", 1)[1]) or "") != attached_root
                    }
                no_site_audit = await audit_lead_website(lead, use_pagespeed=False)
                persist_lead_audit(db, lead, no_site_audit)
            else:
                persist_lead_audit(db, lead, audit_res)
        except Exception as exc:
            logger.debug("Re-audit after website discovery skipped for lead %s: %s", lead.id, exc)

    saved_count = 0
    invalid_count = 0
    valid_contacts: list[Contact] = []
    now = datetime.now(timezone.utc)

    from app.services.identity_verifier import verify_email_ownership

    for email, source in candidates.items():
        if is_suppressed(db, email=email):
            continue
        source_url = (
            lead.audit.final_url
            if (source == "website" and lead.audit and lead.audit.final_url)
            else (lead.website_url if source == "website" else None)
        )
        ownership_ok, ownership_conf, ownership_reason = verify_email_ownership(
            email=email,
            business_name=lead.business_name,
            city=lead.city,
            country_code=lead.country_code,
            website_root_domain=lead.root_domain,
            source=source,
            source_url=source_url,
        )
        ver = await active_verifier.verify(email)
        ctype, rank = classify_and_rank_email(email, lead.root_domain, source=source)

        email_status_10 = classify_email_status_10(
            email=email,
            syntax_valid=ver.syntax_valid,
            is_disposable=ver.is_disposable,
            mx_valid=ver.mx_valid,
            source=source,
            ownership_ok=ownership_ok,
            ownership_confidence=ownership_conf,
            lead_root_domain=lead.root_domain,
            contact_type=ctype,
            detail=ver.detail,
        )

        # Downgrade conflicting or low-confidence third-party search webmail guesses
        # (Except when the lead's custom domain is dead/SSL-broken, where owners reply via Gmail!)
        site_is_dead_or_broken = bool(
            lead.audit
            and (
                lead.audit.is_parked_or_dead
                or (lead.audit.website_status or "")
                in ("SSL_OR_TLS_ERROR", "DNS_FAILURE", "CONFIRMED_OFFLINE", "CONNECTION_TIMEOUT")
            )
        )
        effective_status = ver.status
        email_root = extract_root_domain(email.split("@", 1)[1]) or email.split("@", 1)[1]
        if not ownership_ok:
            invalid_count += 1
            effective_status = "invalid"
        elif (
            ver.status == "valid"
            and source == "search"
            and email_root in _FREE_WEBMAIL_DOMAINS
            and lead.root_domain
            and not site_is_dead_or_broken
        ):
            effective_status = "risky"

        contact = existing_map.get(email)
        if contact is None:
            if not ownership_ok:
                # Never persist unrelated/regulatory emails onto a lead as active contacts
                continue
            local_part, dom = email.split("@", 1)
            contact = Contact(
                lead_id=lead.id,
                email=email,
                local_part=local_part,
                domain=dom,
                source=source,
            )
            db.add(contact)
            saved_count += 1
        elif source == "website" and contact.source == "search":
            contact.source = "website"

        contact.contact_type = ctype
        contact.rank_score = rank
        contact.syntax_valid = ver.syntax_valid
        contact.is_disposable = ver.is_disposable
        contact.mx_valid = ver.mx_valid
        contact.mx_hosts_json = ver.mx_hosts
        contact.verification_status = effective_status
        contact.email_status = email_status_10
        contact.source_url = source_url or contact.source_url
        contact.ownership_confidence = ownership_conf
        contact.evidence_note = f"{ownership_reason} | {ver.detail or 'MX check completed'}"
        contact.verified_at = now
        contact.is_primary = False

        if effective_status == "valid" and ownership_ok:
            valid_contacts.append(contact)
        elif effective_status == "invalid":
            invalid_count += 1

    from app.services.owner_finder import extract_decision_maker_name
    from app.services.whatsapp_verifier import evaluate_lead_free_channels

    # Always verify WhatsApp capability & drop non-WhatsApp cold-call landlines
    evaluate_lead_free_channels(lead)

    # Extract verified owner / doctor name from primary contact & site text (never guesses!)
    sorted_valid_emails = [
        c.email for c in sorted(valid_contacts, key=lambda c: c.rank_score, reverse=True)
    ]
    dm_name = extract_decision_maker_name(
        lead.business_name,
        emails=sorted_valid_emails,
        text_blobs=[
            lead.brand_summary,
            lead.audit.raw_excerpt[:1400] if (lead.audit and lead.audit.raw_excerpt) else None,
        ],
    )
    if dm_name:
        meta = dict(lead.metadata_json or {})
        meta["decision_maker_name"] = dm_name
        lead.metadata_json = meta

    # Promote best valid contact to primary; otherwise route lead to free WhatsApp/DM queue.
    from app.services.scanner import build_qualification_breakdown

    if valid_contacts:
        valid_contacts.sort(key=lambda c: c.rank_score, reverse=True)
        valid_contacts[0].is_primary = True
        lead.call_dm_only = False
        meta = dict(lead.metadata_json or {})
        meta["qualification"] = build_qualification_breakdown(
            lead, primary_contact=valid_contacts[0]
        )
        lead.metadata_json = meta
        if lead.need_bucket == "skip":
            lead.status = "skipped"
            return False, saved_count, invalid_count
        if lead.status == "no_email":
            lead.status = "qualified" if lead.need_bucket == "hot" else "warm"
        return True, saved_count, invalid_count

    meta = dict(lead.metadata_json or {})
    meta["qualification"] = build_qualification_breakdown(lead, primary_contact=None)
    lead.metadata_json = meta
    if lead.need_bucket == "skip":
        lead.status = "skipped"
        return False, saved_count, invalid_count

    lead.call_dm_only = True
    lead.status = "no_email"
    return False, saved_count, invalid_count


async def run_email_finding(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 30,
    verifier: EmailVerifierAdapter | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    progress_cb: Any | None = None,
) -> EmailFinderSummary:
    """Run email discovery & MX verification on qualified/warm leads for a campaign."""
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")

    active_verifier = verifier or MXOnlyVerifier()
    already_has_valid_primary = select(Contact.lead_id).where(
        Contact.is_primary.is_(True),
        Contact.verification_status == "valid",
    )
    stmt = (
        select(Lead)
        .where(
            Lead.campaign_id == campaign_id,
            Lead.status.in_(("qualified", "warm", "no_email")),
        )
        .order_by(
            Lead.id.in_(already_has_valid_primary).asc(),
            Lead.need_score.desc().nulls_last(),
            Lead.id.asc(),
        )
        .limit(limit)
    )
    leads = db.execute(stmt).scalars().all()
    db.commit()

    summary = EmailFinderSummary(campaign_id=campaign_id)
    total = len(leads)
    for idx, lead in enumerate(leads, start=1):
        if progress_cb is not None:
            progress_cb(idx, total, lead.business_name)
        has_valid, saved, invalid = await find_and_verify_for_lead(
            db,
            lead,
            verifier=active_verifier,
            transport=transport,
        )
        # Recompute unified 5-factor qualification immediately after contact discovery
        from app.services.qualification import apply_unified_qualification

        apply_unified_qualification(db, lead, update_lead_status=True)
        db.commit()
        summary.processed += 1
        summary.contacts_saved += saved
        summary.invalid_filtered += invalid
        if has_valid:
            summary.leads_with_valid_email += 1
        else:
            summary.leads_routed_to_call_dm += 1

    db.commit()
    return summary
