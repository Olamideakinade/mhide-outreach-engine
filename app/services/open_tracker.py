"""Signed 1x1 transparent GIF email open-tracking pixel & Gmail-clean HTML wrapper."""

from __future__ import annotations

import hashlib
import hmac
import html
import re

from app.config import Settings, get_settings

# Valid 43-byte 1x1 transparent GIF89a image
TRANSPARENT_1X1_GIF: bytes = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!"
    b"\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00"
    b"\x00\x02\x02D\x01\x00;"
)

_TOKEN_RE = re.compile(r"^(\d+)-([a-f0-9]{12})(?:\.gif)?$", re.IGNORECASE)


def _signing_secret(settings: Settings | None = None) -> bytes:
    cfg = settings or get_settings()
    seed = (cfg.dashboard_password or cfg.sender_email or "mhide-outreach-open").strip()
    return f"mhide-open-v1::{seed}".encode("utf-8")


def build_open_pixel_token(message_id: int, settings: Settings | None = None) -> str:
    """Return an HMAC-signed open token `<message_id>-<12hex>`."""
    sig = hmac.new(
        _signing_secret(settings),
        str(int(message_id)).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:12]
    return f"{int(message_id)}-{sig}"


def verify_open_pixel_token(raw_token: str, settings: Settings | None = None) -> int | None:
    """Validate `<message_id>-<12hex>[.gif]` and return message_id if authentic."""
    m = _TOKEN_RE.match((raw_token or "").strip())
    if not m:
        return None
    msg_id = int(m.group(1))
    provided_sig = m.group(2).lower()
    expected = build_open_pixel_token(msg_id, settings=settings).split("-", 1)[1]
    if hmac.compare_digest(provided_sig, expected):
        return msg_id
    return None


def build_open_pixel_url(message_id: int, settings: Settings | None = None) -> str:
    """Build the public HTTPS tracking pixel URL served from Render / public_base_url."""
    cfg = settings or get_settings()
    base = (cfg.public_base_url or "https://mhide-outreach-engine.onrender.com").strip().rstrip("/")
    token = build_open_pixel_token(message_id, settings=cfg)
    return f"{base}/t/o/{token}.gif"


def build_tracked_html_body(plain_body: str, pixel_url: str) -> str:
    """Wrap a plain-text email in minimal Gmail-style HTML with zero visible links + 1x1 open pixel."""
    paragraphs = re.split(r"\n\s*\n", (plain_body or "").strip())
    html_blocks: list[str] = []
    for para in paragraphs:
        lines = "<br>".join(html.escape(line) for line in para.splitlines())
        html_blocks.append(f'<div style="margin:0 0 12px 0;">{lines}</div>')
    joined = "".join(html_blocks)
    safe_pixel = html.escape(pixel_url, quote=True)
    return (
        '<!DOCTYPE html><html><body style="margin:0;padding:0;">'
        '<div dir="ltr" style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',Roboto,Arial,sans-serif;'
        'font-size:14px;line-height:1.55;color:#202124;">'
        f"{joined}"
        f'<img src="{safe_pixel}" width="1" height="1" alt="" '
        'style="display:block;width:1px;height:1px;border:0;opacity:0;" />'
        "</div></body></html>"
    )


def should_attach_open_pixel(message_id: int, tracking_mode: str | bool = True) -> bool:
    """Decide whether to embed the open pixel ('all' / True, 'ab_50' 50/50 split, or 'off' / False)."""
    if isinstance(tracking_mode, bool):
        return tracking_mode
    mode = str(tracking_mode or "all").strip().lower()
    if mode in ("off", "false", "0", "none"):
        return False
    if mode == "ab_50":
        # Deterministic 50/50 split by message_id so we can compare open-tracked vs pure plain-text reply rates
        return int(message_id) % 2 == 0
    return True


def classify_open_user_agent_detailed(user_agent: str | None) -> tuple[str, bool]:
    """Return (client_label, is_auto_or_image_proxy).

    BOTH Apple Mail Privacy Protection AND Gmail's GoogleImageProxy route pixel fetches
    through shared proxy servers — and GoogleImageProxy looks identical whether the
    *recipient* opens your email OR *you* open it in your own Gmail Sent folder!
    Flagging both honestly prevents fake 'Client opened!' notifications.
    """
    raw = (user_agent or "").strip()
    ua = raw.lower()
    if "googleimageproxy" in ua or "ggpht" in ua:
        return "Gmail (Proxy)", True
    if "outlook" in ua or "microsoft" in ua or "office" in ua:
        return "Outlook", False
    if "yahoo" in ua:
        return "Yahoo Mail", False
    if "thunderbird" in ua:
        return "Thunderbird", False
    if raw == "Mozilla/5.0" or (ua.startswith("mozilla/5.0") and len(raw) <= 18):
        return "Apple Mail (Auto-Proxy)", True
    if "iphone" in ua or "ipad" in ua or ("applewebkit" in ua and "chrome" not in ua):
        return "Apple Mail", False
    return "Email Client", False


def classify_open_user_agent(user_agent: str | None) -> str:
    """Identify the mail client / image proxy from the pixel HTTP User-Agent."""
    label, _is_proxy = classify_open_user_agent_detailed(user_agent)
    return label
