"""Zero-cost WhatsApp & free-channel verifier (no paid cold-calling required).

Normalizes international numbers to E.164, detects explicit WhatsApp links on websites
and OpenStreetMap tags, filters out toll-free and strict non-WhatsApp landlines, and
builds 1-click wa.me deep links with pre-filled conversational messages.
"""

from __future__ import annotations

import html as html_lib
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.models import Lead

# ITU country calling codes for all supported preset countries
COUNTRY_DIAL_CODES: dict[str, str] = {
    "US": "1",
    "CA": "1",
    "GB": "44",
    "IE": "353",
    "AU": "61",
    "NZ": "64",
    "AE": "971",
    "SA": "966",
    "QA": "974",
    "IL": "972",
    "NL": "31",
    "BE": "32",
    "DE": "49",
    "AT": "43",
    "CH": "41",
    "FR": "33",
    "ES": "34",
    "IT": "39",
    "PT": "351",
    "LU": "352",
    "SE": "46",
    "NO": "47",
    "DK": "45",
    "FI": "358",
    "PL": "48",
    "CZ": "420",
    "HU": "36",
    "RO": "40",
    "GR": "30",
    "TR": "90",
    "ZA": "27",
    "KE": "254",
    "GH": "233",
    "EG": "20",
    "MA": "212",
    "SG": "65",
    "HK": "852",
    "JP": "81",
    "KR": "82",
    "IN": "91",
    "MY": "60",
    "TH": "66",
    "PH": "63",
    "ID": "62",
    "MX": "52",
    "BR": "55",
    "CO": "57",
    "CL": "56",
    "AR": "54",
}

# Countries where mobile numbers have distinct national prefixes (after country code).
# Numbers outside these prefixes are fixed landlines unlikely to have personal WhatsApp
# unless the business explicitly links wa.me / api.whatsapp.com on their website.
_STRICT_MOBILE_PREFIXES: dict[str, tuple[str, ...]] = {
    "GB": ("71", "72", "73", "74", "75", "76", "77", "78", "79"),
    "AE": ("50", "52", "54", "55", "56", "58"),
    "SA": ("5",),
    "QA": ("3", "5", "6", "7"),
    "IL": ("5",),
    "NL": ("6",),
    "BE": ("4",),
    "DE": ("15", "16", "17"),
    "FR": ("6", "7"),
    "ES": ("6", "7"),
    "IT": ("3",),
    "PT": ("9",),
    "IE": ("83", "85", "86", "87", "89"),
    "CH": ("74", "75", "76", "77", "78", "79"),
    "AT": ("65", "66", "67", "68", "69"),
    "AU": ("4",),
    "NZ": ("2",),
    "ZA": ("6", "7", "8"),
    "KE": ("7", "1"),
    "GH": ("2", "5"),
    "EG": ("10", "11", "12", "15"),
    "MA": ("6", "7"),
    "SG": ("8", "9"),
    "IN": ("6", "7", "8", "9"),
    "MY": ("1",),
    "PH": ("9",),
    "ID": ("8",),
    "TR": ("5",),
    "PL": ("45", "50", "51", "53", "57", "60", "66", "69", "72", "73", "78", "79", "88"),
    "SE": ("7",),
    "DK": ("2", "30", "31", "40", "41", "42", "50", "51", "52", "53", "60", "61", "71", "81", "91", "92", "93"),
    "NO": ("4", "9"),
    "FI": ("4", "5"),
}

_TOLL_FREE_NANP = ("800", "888", "877", "866", "855", "844", "833")

_WHATSAPP_HTML_RE = re.compile(
    r"(?:https?://)?(?:wa\.me/|api\.whatsapp\.com/send/?\?[^\"'\s>]*?phone=|whatsapp://send/?\?[^\"'\s>]*?phone=)\+?(\d{8,15})",
    re.IGNORECASE,
)


@dataclass
class WhatsAppVerification:
    """Zero-cost WhatsApp reachability assessment for a lead."""

    e164_digits: str | None = None
    # verified_link | whatsapp_ready | landline_no_whatsapp | toll_free_invalid | no_phone
    status: str = "no_phone"
    whatsapp_capable: bool = False
    wa_url: str | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def extract_whatsapp_number_from_html(html: str | None) -> str | None:
    """Extract an explicit WhatsApp phone number (digits only) embedded in website HTML."""
    if not html:
        return None
    match = _WHATSAPP_HTML_RE.search(html)
    if match:
        return match.group(1)
    return None


def to_e164_digits(raw_phone: str | None, country_code: str) -> str | None:
    """Convert raw local or international phone string into clean E.164 digits (no '+')."""
    if not raw_phone:
        return None
    first = re.split(r"[;,/]|(?:\bext\.?\b|\bx\d+)", raw_phone, maxsplit=1, flags=re.I)[0].strip()
    has_plus = first.startswith("+") or first.startswith("00")
    digits = re.sub(r"\D", "", first)
    if not digits:
        return None
    if first.startswith("00"):
        digits = digits[2:]

    cc = (country_code or "").strip().upper()
    dial = COUNTRY_DIAL_CODES.get(cc, "")

    if has_plus:
        # Handle +44 (0) 7700... where '(0)' was left inside international format
        if dial and digits.startswith(dial + "0") and cc not in ("IT",):
            digits = dial + digits[len(dial) + 1 :]
        return digits if 8 <= len(digits) <= 15 else None

    if cc in ("US", "CA"):
        if len(digits) == 10:
            digits = "1" + digits
        if len(digits) == 11 and digits.startswith("1"):
            return digits
        return None

    if dial:
        if digits.startswith(dial) and len(digits) >= len(dial) + 7:
            return digits
        # Strip trunk '0' (common in UK, Europe, UAE, Australia, Africa, Asia)
        if digits.startswith("0") and cc != "IT":
            digits = digits[1:]
        combined = dial + digits
        if 8 <= len(combined) <= 15:
            return combined

    return digits if 9 <= len(digits) <= 15 else None


def classify_phone_for_whatsapp(
    raw_phone: str | None,
    country_code: str,
    *,
    explicit_wa_digits: str | None = None,
) -> WhatsAppVerification:
    """Determine if a lead's number can be messaged on WhatsApp (zero cold-calling)."""
    cc = (country_code or "").strip().upper()

    if explicit_wa_digits and 8 <= len(explicit_wa_digits) <= 15:
        return WhatsAppVerification(
            e164_digits=explicit_wa_digits,
            status="verified_link",
            whatsapp_capable=True,
            wa_url=f"https://wa.me/{explicit_wa_digits}",
            reason="Explicit WhatsApp link verified on business listing/website",
        )

    e164 = to_e164_digits(raw_phone, cc)
    if not e164:
        return WhatsAppVerification(
            e164_digits=None,
            status="no_phone",
            whatsapp_capable=False,
            reason="No valid international phone number",
        )

    dial = COUNTRY_DIAL_CODES.get(cc, "")
    national = e164[len(dial) :] if (dial and e164.startswith(dial)) else e164

    # 1. North America (US / CA) — mobile and office landlines share area codes and most
    # US/CA local businesses use office VoIP lines rather than WhatsApp. Never falsely mark
    # an unverified +1 number as WhatsApp-ready unless an explicit wa.me link was verified!
    if cc in ("US", "CA") or e164.startswith("1"):
        nanp = e164[1:] if e164.startswith("1") else e164
        if len(nanp) != 10:
            return WhatsAppVerification(
                e164_digits=e164,
                status="toll_free_invalid",
                whatsapp_capable=False,
                reason="Invalid 10-digit North American number",
            )
        area = nanp[:3]
        if area in _TOLL_FREE_NANP or area.startswith("900"):
            return WhatsAppVerification(
                e164_digits=e164,
                status="toll_free_invalid",
                whatsapp_capable=False,
                reason=f"Toll-free number ({area}) — cannot receive WhatsApp",
            )
        return WhatsAppVerification(
            e164_digits=e164,
            status="us_ca_office_unverified",
            whatsapp_capable=False,
            reason="US/CA office line (no verified wa.me link — use Email or Instagram/Facebook DM)",
        )

    # 2. International toll-free / freephone prefixes
    if national.startswith(("800", "808", "1800", "0800")):
        return WhatsAppVerification(
            e164_digits=e164,
            status="toll_free_invalid",
            whatsapp_capable=False,
            reason="Toll-free hotline — not on WhatsApp",
        )

    # 3. Countries with distinct mobile vs landline prefixes
    mobile_prefixes = _STRICT_MOBILE_PREFIXES.get(cc)
    if mobile_prefixes is not None:
        if national.startswith(mobile_prefixes):
            return WhatsAppVerification(
                e164_digits=e164,
                status="whatsapp_ready",
                whatsapp_capable=True,
                wa_url=f"https://wa.me/{e164}",
                reason=f"Verified {cc} mobile prefix (+{dial} {national[:2]}…)",
            )
        return WhatsAppVerification(
            e164_digits=e164,
            status="landline_no_whatsapp",
            whatsapp_capable=False,
            reason=f"Fixed {cc} landline (+{dial} {national[:2]}…) with no WhatsApp link",
        )

    # 4. Other countries without strict prefix table — allow valid mobile-length E.164
    return WhatsAppVerification(
        e164_digits=e164,
        status="whatsapp_ready",
        whatsapp_capable=True,
        wa_url=f"https://wa.me/{e164}",
        reason="Valid E.164 phone number",
    )


def build_whatsapp_send_url(e164_digits: str | None, message_text: str = "") -> str | None:
    """Construct a 1-click WhatsApp Web / mobile deep link with pre-filled message."""
    if not e164_digits:
        return None
    clean = re.sub(r"\D", "", e164_digits)
    if not clean:
        return None
    if message_text.strip():
        return f"https://wa.me/{clean}?text={quote(message_text.strip())}"
    return f"https://wa.me/{clean}"


_WA_INVALID_MARKERS = (
    "phone number shared via url is invalid",
    "invalid phone number",
    "number isn't on whatsapp",
    "not on whatsapp",
    "this account doesn't exist",
    "could not find this number",
)

_WA_GENERIC_TITLES = {
    "whatsapp",
    "share on whatsapp",
    "chat on whatsapp",
    "whatsapp messenger",
    "whatsapp web",
    "whatsapp business",
}

_OG_TITLE_RE = re.compile(
    r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']',
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


async def probe_whatsapp_link(
    e164_digits: str | None,
    *,
    timeout_seconds: float = 8.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Convert a phone number into a wa.me link and probe HTTP redirect/HTML honestly.

    Important honesty caveat: Meta frequently serves a generic HTTP 200 "Share on WhatsApp"
    page for *both* registered and unregistered numbers. This probe therefore:
      - returns ``whatsapp_link_invalid`` when WhatsApp explicitly returns 404 or an invalid-number error
      - returns ``whatsapp_link_confirmed`` ONLY when HTML metadata exposes a real business/profile title
      - returns ``whatsapp_link_reachable_unconfirmed`` for generic HTTP 200 pages (never overclaiming!)
    """
    clean = re.sub(r"\D", "", e164_digits or "")
    if not (8 <= len(clean) <= 15):
        return {
            "e164_digits": None,
            "wa_url": None,
            "final_url": None,
            "http_status": None,
            "status": "no_phone",
            "whatsapp_capable": False,
            "confirmed": False,
            "reason": "No valid E.164 phone number to probe.",
        }

    wa_url = f"https://wa.me/{clean}"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds,
            follow_redirects=True,
            max_redirects=5,
            headers=headers,
            transport=transport,
        ) as client:
            resp = await client.get(wa_url)
    except Exception as exc:
        return {
            "e164_digits": clean,
            "wa_url": wa_url,
            "final_url": None,
            "http_status": None,
            "status": "whatsapp_probe_unavailable",
            "whatsapp_capable": False,
            "confirmed": False,
            "reason": f"Could not reach wa.me link right now ({type(exc).__name__}).",
        }

    final_url = str(resp.url)
    body = resp.text or ""
    body_low = body.lower()

    if resp.status_code in (404, 410):
        return {
            "e164_digits": clean,
            "wa_url": wa_url,
            "final_url": final_url,
            "http_status": resp.status_code,
            "status": "whatsapp_link_invalid",
            "whatsapp_capable": False,
            "confirmed": True,
            "reason": f"wa.me link returned HTTP {resp.status_code} (number appears invalid).",
        }

    if any(marker in body_low for marker in _WA_INVALID_MARKERS):
        return {
            "e164_digits": clean,
            "wa_url": wa_url,
            "final_url": final_url,
            "http_status": resp.status_code,
            "status": "whatsapp_link_invalid",
            "whatsapp_capable": False,
            "confirmed": True,
            "reason": "WhatsApp explicitly reported this phone number link as invalid.",
        }

    # Check if Meta returned a real populated profile/business title rather than the generic page
    og_match = _OG_TITLE_RE.search(body)
    title_match = _TITLE_RE.search(body)
    raw_title = (
        og_match.group(1)
        if og_match
        else (title_match.group(1) if title_match else "")
    )
    clean_title = html_lib.unescape(re.sub(r"\s+", " ", raw_title).strip())
    low_title = clean_title.lower()

    if (
        resp.status_code == 200
        and clean_title
        and low_title not in _WA_GENERIC_TITLES
        and not low_title.startswith("share on whatsapp")
        and not low_title.startswith("chat on whatsapp")
        and "error" not in low_title
        and "login" not in low_title
    ):
        return {
            "e164_digits": clean,
            "wa_url": wa_url,
            "final_url": final_url,
            "http_status": resp.status_code,
            "status": "whatsapp_link_confirmed",
            "whatsapp_capable": True,
            "confirmed": True,
            "profile_title": clean_title[:120],
            "reason": f"wa.me link resolved to named WhatsApp profile: '{clean_title[:80]}'.",
        }

    return {
        "e164_digits": clean,
        "wa_url": wa_url,
        "final_url": final_url,
        "http_status": resp.status_code,
        "status": "whatsapp_link_reachable_unconfirmed",
        "whatsapp_capable": False,
        "confirmed": False,
        "reason": (
            f"wa.me link opened WhatsApp (HTTP {resp.status_code}), but Meta returns the same "
            "generic page for unregistered numbers — double-check inside WhatsApp before sending."
        ),
    }


async def probe_and_save_lead_whatsapp(
    lead: Lead,
    *,
    timeout_seconds: float = 8.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run live wa.me link probe on a lead's normalized number and store honest result on metadata."""
    base = evaluate_lead_free_channels(lead)
    meta = dict(lead.metadata_json or {})
    if base["whatsapp_status"] == "verified_link":
        meta["whatsapp_probe_status"] = "verified_link"
        meta["whatsapp_probe_reason"] = base["whatsapp_reason"]
        lead.metadata_json = meta
        return {
            **base,
            "probe_status": "verified_link",
            "confirmed": True,
            "http_status": None,
        }

    e164 = base["whatsapp_e164"] or to_e164_digits(lead.phone, lead.country_code)
    if not e164 or base["whatsapp_status"] in ("toll_free_invalid", "landline_no_whatsapp"):
        return {
            **base,
            "probe_status": base["whatsapp_status"],
            "confirmed": False,
            "http_status": None,
        }

    probe = await probe_whatsapp_link(
        e164, timeout_seconds=timeout_seconds, transport=transport
    )
    meta["whatsapp_probe_status"] = probe["status"]
    meta["whatsapp_probe_reason"] = probe["reason"]
    meta["whatsapp_probe_http_status"] = probe["http_status"]
    meta["whatsapp_probe_url"] = probe["wa_url"]

    if probe["status"] == "whatsapp_link_invalid":
        meta["whatsapp_status"] = "whatsapp_link_invalid"
        meta["whatsapp_capable"] = False
        meta["whatsapp_reason"] = probe["reason"]
    elif probe["status"] == "whatsapp_link_confirmed":
        meta["whatsapp_status"] = "whatsapp_link_confirmed"
        meta["whatsapp_capable"] = True
        meta["whatsapp_e164"] = e164
        meta["whatsapp_url"] = probe["wa_url"]
        meta["whatsapp_reason"] = probe["reason"]
    else:
        # Generic HTTP 200: keep existing mobile-prefix capability honest & record caveat
        meta["whatsapp_reason"] = probe["reason"]
        if base["whatsapp_status"] == "whatsapp_ready":
            meta["whatsapp_status"] = "mobile_line_unconfirmed"

    lead.metadata_json = meta
    return {
        "whatsapp_status": meta["whatsapp_status"],
        "whatsapp_capable": bool(meta.get("whatsapp_capable")),
        "whatsapp_e164": meta.get("whatsapp_e164"),
        "whatsapp_url": meta.get("whatsapp_url"),
        "whatsapp_reason": meta.get("whatsapp_reason"),
        "probe_status": probe["status"],
        "confirmed": probe["confirmed"],
        "http_status": probe["http_status"],
        "has_social_dm": base["has_social_dm"],
        "has_any_free_channel": bool(meta.get("whatsapp_capable")) or base["has_social_dm"],
    }


def evaluate_lead_free_channels(lead: Lead) -> dict[str, Any]:
    """Evaluate & persist WhatsApp + Instagram/Facebook free outreach channels on a lead.

    Returns a dict with whatsapp_status, whatsapp_capable, whatsapp_e164, whatsapp_url,
    has_social_dm, and has_any_free_channel.
    """
    meta = dict(lead.metadata_json or {})
    explicit_wa = meta.get("whatsapp_explicit_digits") or None
    if not explicit_wa:
        raw_wa_tag = meta.get("whatsapp") or meta.get("contact:whatsapp")
        if raw_wa_tag:
            explicit_wa = to_e164_digits(str(raw_wa_tag), lead.country_code)

    ver = classify_phone_for_whatsapp(
        lead.phone,
        lead.country_code,
        explicit_wa_digits=explicit_wa,
    )
    has_social_dm = bool(
        lead.social_url
        and any(
            plat in lead.social_url.lower()
            for plat in ("instagram.com", "facebook.com", "fb.com", "linktr.ee")
        )
    )
    has_any_free = ver.whatsapp_capable or has_social_dm

    meta["whatsapp_status"] = ver.status
    meta["whatsapp_capable"] = ver.whatsapp_capable
    meta["whatsapp_e164"] = ver.e164_digits if ver.whatsapp_capable else None
    meta["whatsapp_url"] = ver.wa_url if ver.whatsapp_capable else None
    meta["whatsapp_reason"] = ver.reason

    # Drop strict non-WhatsApp fixed landlines and toll-free numbers so no cold-call numbers remain.
    # (Keep US/CA office numbers in lead.phone for reference, but whatsapp_capable stays False.)
    if lead.phone and ver.status in ("landline_no_whatsapp", "toll_free_invalid"):
        meta["dropped_non_whatsapp_phone"] = lead.phone
        lead.phone = None
        lead.normalized_phone = None

    lead.metadata_json = meta

    return {
        "whatsapp_status": ver.status,
        "whatsapp_capable": ver.whatsapp_capable,
        "whatsapp_e164": ver.e164_digits if ver.whatsapp_capable else None,
        "whatsapp_url": ver.wa_url if ver.whatsapp_capable else None,
        "whatsapp_reason": ver.reason,
        "has_social_dm": has_social_dm,
        "has_any_free_channel": has_any_free,
    }
