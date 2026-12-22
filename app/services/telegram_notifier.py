"""Free real-time Telegram notifications for replies, email opens, sends, and alerts."""

from __future__ import annotations

import html
import logging
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.services.scheduler import get_runtime_setting, set_runtime_setting

logger = logging.getLogger(__name__)


def _resolve_bot_credentials(
    db: Session | None, settings: Settings | None = None
) -> tuple[str, str]:
    cfg = settings or get_settings()
    token = (cfg.telegram_bot_token or "").strip()
    chat_id = (cfg.telegram_chat_id or "").strip()
    if db is not None and not chat_id:
        saved = get_runtime_setting(db, "telegram_chat_id", "")
        if saved:
            chat_id = str(saved).strip()
    return token, chat_id


def detect_and_save_chat_id(
    db: Session | None = None,
    *,
    token_override: str | None = None,
    settings: Settings | None = None,
    timeout_seconds: float = 8.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Query Telegram getUpdates to auto-detect the user's private chat ID after /start."""
    cfg = settings or get_settings()
    token = (token_override if token_override is not None else cfg.telegram_bot_token).strip()
    if not token:
        return {"ok": False, "chat_id": None, "bot_username": None, "error": "Telegram bot token not set."}

    try:
        with httpx.Client(timeout=timeout_seconds, transport=transport) as client:
            me_resp = client.get(f"https://api.telegram.org/bot{token}/getMe")
            me_data = me_resp.json()
            if not me_data.get("ok"):
                return {"ok": False, "chat_id": None, "bot_username": None, "error": str(me_data)}
            bot_username = (me_data.get("result") or {}).get("username")

            upd_resp = client.get(f"https://api.telegram.org/bot{token}/getUpdates")
            upd_data = upd_resp.json()
            chat_id: str | None = None
            first_name: str | None = None
            for item in reversed(upd_data.get("result") or []):
                msg = item.get("message") or item.get("edited_message") or {}
                chat = msg.get("chat") or {}
                if chat.get("id"):
                    chat_id = str(chat["id"])
                    first_name = chat.get("first_name") or chat.get("username")
                    break

            if chat_id and db is not None:
                set_runtime_setting(db, "telegram_chat_id", chat_id)
                if cfg.app_env != "test":
                    from app.services.env_store import update_env_values

                    update_env_values({"TELEGRAM_CHAT_ID": chat_id})
                    get_settings.cache_clear()

            return {
                "ok": bool(chat_id),
                "chat_id": chat_id,
                "first_name": first_name,
                "bot_username": bot_username,
                "error": None if chat_id else f"Send /start to @{bot_username} on Telegram first, then click Detect again.",
            }
    except Exception as exc:
        return {"ok": False, "chat_id": None, "bot_username": None, "error": str(exc)[:220]}


def send_telegram_alert(
    text: str,
    *,
    db: Session | None = None,
    settings: Settings | None = None,
    disable_web_page_preview: bool = True,
    timeout_seconds: float = 8.0,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """Send an HTML-formatted alert to Mhide's Telegram (never raises on failure)."""
    cfg = settings or get_settings()
    if cfg.app_env == "test" and transport is None:
        return False

    token, chat_id = _resolve_bot_credentials(db, settings=cfg)
    if not token:
        return False
    if not chat_id:
        detected = detect_and_save_chat_id(db, token_override=token, settings=cfg, transport=transport)
        chat_id = str(detected.get("chat_id") or "")
        if not chat_id:
            return False

    try:
        with httpx.Client(timeout=timeout_seconds, transport=transport) as client:
            resp = client.post(
                f"https://api.telegram.org/bot{token}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": text[:3900],
                    "parse_mode": "HTML",
                    "disable_web_page_preview": disable_web_page_preview,
                },
            )
            return resp.status_code == 200 and bool(resp.json().get("ok"))
    except Exception as exc:
        logger.debug("Telegram notification skipped: %s", exc)
        return False


def format_reply_alert(
    *,
    business_name: str,
    from_email: str,
    sentiment: str,
    subject: str,
    snippet: str,
    dashboard_url: str,
) -> str:
    icon = "🔥" if sentiment in ("positive", "question") else "✉️"
    return (
        f"{icon} <b>CLIENT REPLY ({html.escape(sentiment.upper())})</b>\n"
        f"<b>Business:</b> {html.escape(business_name)}\n"
        f"<b>From:</b> <code>{html.escape(from_email)}</code>\n"
        f"<b>Subject:</b> {html.escape(subject[:120])}\n\n"
        f"{html.escape(snippet[:450])}\n\n"
        f"Reply in 1 click: {html.escape(dashboard_url)}"
    )


def format_email_open_alert(
    *,
    business_name: str,
    city: str,
    to_email: str,
    step: int,
    subject: str,
    open_count: int,
    client_label: str,
) -> str:
    headline = (
        "🔥 <b>HOT REPEAT OPEN! Client Re-Reading Your Email</b>"
        if open_count >= 3
        else "📖 <b>EMAIL OPENED BY CLIENT!</b>"
    )
    return (
        f"{headline}\n"
        f"<b>Business:</b> {html.escape(business_name)} ({html.escape(city)})\n"
        f"<b>Recipient:</b> <code>{html.escape(to_email)}</code>\n"
        f"<b>Email:</b> Step {step} — {html.escape(subject[:110])}\n"
        f"<b>Opens:</b> {open_count}× (via {html.escape(client_label)})"
    )


def format_sent_alert(
    *,
    business_name: str,
    city: str,
    to_email: str,
    step: int,
    sent_today: int,
    daily_cap: int,
) -> str:
    return (
        f"📤 <b>Auto-Sent Email {step}</b> ({sent_today}/{daily_cap} today)\n"
        f"<b>To:</b> {html.escape(business_name)} ({html.escape(city)})\n"
        f"<b>Email:</b> <code>{html.escape(to_email)}</code>"
    )
