"""Free real-time Telegram notifications & interactive Draft Approval HUD (Approve, Send, Edit, Rewrite, Skip)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import logging
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.adapters.base import OutgoingEmail
from app.adapters.gmail_smtp import GmailSMTPAdapter
from app.config import Settings, get_settings
from app.models import Campaign, Contact, Lead, Message, SendLog, Sequence
from app.services.copywriter import (
    OPT_OUT_LINE,
    approve_sequence,
    generate_drafts_for_lead,
    lint_draft,
    update_draft_message,
)
from app.services.discovery import record_lead_tombstone
from app.services.normalization import is_suppressed
from app.services.open_tracker import (
    build_open_pixel_url,
    build_tracked_html_body,
    should_attach_open_pixel,
)
from app.services.scanner import classify_lead_situation, get_lead_quality_flags
from app.services.scheduler import (
    _atomic_claim_message,
    _get_effective_global_cap,
    _get_thread_headers,
    count_sent_today,
    get_runtime_setting,
    next_window_start_utc,
    set_runtime_setting,
)

logger = logging.getLogger(__name__)


def compute_telegram_webhook_secret(token: str) -> str:
    """Derive a URL-safe HMAC webhook secret from the bot token so random callers cannot spoof updates."""
    clean = (token or "").strip()
    if not clean:
        return ""
    return hmac.new(
        b"mhide-telegram-hud-v1", clean.encode("utf-8"), hashlib.sha256
    ).hexdigest()[:32]


def verify_telegram_webhook_secret(provided: str, settings: Settings | None = None) -> bool:
    cfg = settings or get_settings()
    expected = compute_telegram_webhook_secret(cfg.telegram_bot_token)
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.strip(), expected)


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

            chat_id: str | None = (cfg.telegram_chat_id or "").strip() or None
            if not chat_id and db is not None:
                saved = str(get_runtime_setting(db, "telegram_chat_id", "") or "").strip()
                if saved:
                    chat_id = saved

            first_name: str | None = None
            upd_resp = client.get(f"https://api.telegram.org/bot{token}/getUpdates")
            upd_data = upd_resp.json()
            if upd_data.get("ok"):
                for item in reversed(upd_data.get("result") or []):
                    msg = (
                        item.get("message")
                        or item.get("edited_message")
                        or (item.get("callback_query") or {}).get("message")
                        or {}
                    )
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


def _tg_api_post(
    token: str,
    method: str,
    payload: dict[str, Any],
    *,
    timeout_seconds: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    try:
        with httpx.Client(timeout=timeout_seconds, transport=transport) as client:
            resp = client.post(
                f"https://api.telegram.org/bot{token}/{method}",
                json=payload,
            )
            data = resp.json()
            return data if isinstance(data, dict) else {"ok": False}
    except Exception as exc:
        logger.debug("Telegram API %s failed: %s", method, exc)
        return {"ok": False, "error": str(exc)}


def send_telegram_alert(
    text: str,
    *,
    db: Session | None = None,
    settings: Settings | None = None,
    reply_markup: dict[str, Any] | None = None,
    disable_web_page_preview: bool = True,
    timeout_seconds: float = 8.0,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """Send an HTML-formatted alert to Mhide's Telegram (never raises on failure)."""
    res = send_telegram_message(
        text,
        db=db,
        settings=settings,
        reply_markup=reply_markup,
        disable_web_page_preview=disable_web_page_preview,
        timeout_seconds=timeout_seconds,
        transport=transport,
    )
    return res is not None


def send_telegram_message(
    text: str,
    *,
    db: Session | None = None,
    settings: Settings | None = None,
    reply_markup: dict[str, Any] | None = None,
    disable_web_page_preview: bool = True,
    timeout_seconds: float = 10.0,
    transport: httpx.BaseTransport | None = None,
) -> int | None:
    """Send an HTML Telegram message with optional inline keyboard and return message_id."""
    cfg = settings or get_settings()
    if cfg.app_env == "test" and transport is None:
        return None

    token, chat_id = _resolve_bot_credentials(db, settings=cfg)
    if not token:
        return None
    if not chat_id:
        detected = detect_and_save_chat_id(
            db, token_override=token, settings=cfg, transport=transport
        )
        chat_id = str(detected.get("chat_id") or "")
        if not chat_id:
            return None

    payload: dict[str, Any] = {
        "chat_id": chat_id,
        "text": text[:3950],
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
    }
    if reply_markup is not None:
        payload["reply_markup"] = reply_markup

    data = _tg_api_post(
        token, "sendMessage", payload, timeout_seconds=timeout_seconds, transport=transport
    )
    if data.get("ok") and isinstance(data.get("result"), dict):
        msg_id = data["result"].get("message_id")
        return int(msg_id) if isinstance(msg_id, int) else None
    return None


def register_telegram_webhook_if_production(
    settings: Settings | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """Register Render's HTTPS webhook automatically in production so HUD buttons work 24/7 with PC off."""
    cfg = settings or get_settings()
    token = (cfg.telegram_bot_token or "").strip()
    base_url = (cfg.public_base_url or "").strip().rstrip("/")
    if not token or cfg.app_env != "production" or not base_url.startswith("https://"):
        return False
    secret = compute_telegram_webhook_secret(token)
    webhook_url = f"{base_url}/telegram/webhook/{secret}"
    data = _tg_api_post(
        token,
        "setWebhook",
        {
            "url": webhook_url,
            "allowed_updates": ["message", "callback_query"],
            "drop_pending_updates": False,
        },
        transport=transport,
    )
    if data.get("ok"):
        logger.info("Registered 24/7 Telegram HUD webhook at %s", base_url)
        return True
    logger.warning("Failed to register Telegram webhook: %s", data)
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


def build_draft_hud_card(
    seq: Sequence,
    db: Session,
    *,
    show_all_steps: bool = False,
    status_banner: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build rich HTML text and InlineKeyboardMarkup for reviewing/editing a draft sequence in Telegram."""
    lead = seq.lead
    contact = db.get(Contact, seq.contact_id) if seq.contact_id else None
    to_email = contact.email if contact else "unknown"
    _sit_code, sit_label = classify_lead_situation(lead)
    outbound = sorted(
        (m for m in seq.messages if m.direction == "out"),
        key=lambda m: (m.step, m.id),
    )
    step1 = next((m for m in outbound if m.step == 1), outbound[0] if outbound else None)
    lint1 = lint_draft(step1.step, step1.subject, step1.body) if step1 else None

    state_headers = {
        "draft": f"📝 <b>DRAFT WAITING FOR APPROVAL (#{seq.id})</b>",
        "approved": f"🟢 <b>APPROVED · AUTO-SENDING IN LOCAL WINDOW (#{seq.id})</b>",
        "active": f"🚀 <b>ACTIVE · STEP {max(1, seq.current_step - 1)} SENT (#{seq.id})</b>",
        "stopped": f"🗑 <b>SKIPPED / STOPPED (#{seq.id})</b>",
        "completed": f"✅ <b>SEQUENCE COMPLETED (#{seq.id})</b>",
    }
    header = status_banner or state_headers.get(
        seq.state, f"📋 <b>SEQUENCE #{seq.id} ({html.escape(seq.state.upper())})</b>"
    )

    site_line = (
        f"<b>Website:</b> {html.escape(lead.website_url)}\n"
        if lead.website_url
        else (
            f"<b>Social:</b> {html.escape(lead.social_url)}\n"
            if lead.social_url
            else "<b>Website:</b> <i>None listed</i>\n"
        )
    )
    reasons = (lead.audit.reasons_json if (lead.audit and lead.audit.reasons_json) else [])[:2]
    reason_line = (
        f"<b>Why:</b> {html.escape(' · '.join(reasons)[:220])}\n" if reasons else ""
    )
    lint_badge = (
        f"✅ Lint Pass ({lint1.word_count}w)"
        if (lint1 and lint1.passed)
        else (f"⚠️ Lint: {html.escape('; '.join(lint1.issues)[:140])}" if lint1 else "")
    )

    lines = [
        header,
        f"<b>Business:</b> {html.escape(lead.business_name)} ({html.escape(lead.city)}, {html.escape(lead.country_code)})",
        f"<b>Niche:</b> {html.escape(lead.niche_key.replace('_', ' ').title())} · <b>Score:</b> {html.escape((lead.need_bucket or '').upper())} {lead.need_score or 0} ({html.escape(sit_label)})",
        f"<b>To:</b> <code>{html.escape(to_email)}</code>",
        site_line.rstrip("\n"),
    ]
    if reason_line:
        lines.append(reason_line.rstrip("\n"))
    if lint_badge:
        lines.append(f"<b>Check:</b> {lint_badge}")

    if show_all_steps:
        for m in outbound:
            day_lbl = "Day 0" if m.step == 1 else ("Day 4" if m.step == 2 else "Day 9")
            lines.append(
                f"\n<b>— Email {m.step} ({day_lbl}) —</b>\n"
                f"<b>Subj:</b> <code>{html.escape(m.subject[:120])}</code>\n"
                f"{html.escape(m.body[:850])}"
            )
    elif step1 is not None:
        lines.append(
            f"\n<b>Subject:</b> <code>{html.escape(step1.subject[:140])}</code>\n\n"
            f"{html.escape(step1.body[:1600])}"
        )
        followups = [m for m in outbound if m.step > 1]
        if followups:
            lines.append(
                "\n<i>+ "
                + f"{len(followups)} auto-follow-up(s) queued (tap 'Steps 1–3' to inspect/edit)</i>"
            )

    keyboard: list[list[dict[str, str]]] = []
    if seq.state == "draft":
        keyboard.append(
            [
                {"text": "✅ Approve (Auto-Send)", "callback_data": f"approve:{seq.id}"},
                {"text": "🚀 Send Now", "callback_data": f"sendnow:{seq.id}"},
            ]
        )
        if show_all_steps:
            keyboard.append(
                [
                    {"text": "✏️ Edit 1", "callback_data": f"edit:{seq.id}:1"},
                    {"text": "✏️ Edit 2", "callback_data": f"edit:{seq.id}:2"},
                    {"text": "✏️ Edit 3", "callback_data": f"edit:{seq.id}:3"},
                ]
            )
            keyboard.append(
                [
                    {"text": "⬅️ Compact View", "callback_data": f"card:{seq.id}"},
                    {"text": "🗑 Skip", "callback_data": f"discard:{seq.id}"},
                ]
            )
        else:
            keyboard.append(
                [
                    {"text": "✏️ Edit Draft", "callback_data": f"edit:{seq.id}:1"},
                    {"text": "👁 Steps 1–3", "callback_data": f"steps:{seq.id}"},
                ]
            )
            keyboard.append(
                [
                    {"text": "🔄 AI Rewrite", "callback_data": f"regen:{seq.id}"},
                    {"text": "🗑 Skip / Delete", "callback_data": f"discard:{seq.id}"},
                ]
            )
    elif seq.state == "approved":
        keyboard.append(
            [
                {"text": "🚀 Send Right Now", "callback_data": f"sendnow:{seq.id}"},
                {"text": "✏️ Edit Before Send", "callback_data": f"edit:{seq.id}:1"},
            ]
        )
        keyboard.append(
            [
                {"text": "🗑 Cancel / Skip", "callback_data": f"discard:{seq.id}"},
            ]
        )

    return "\n".join(lines)[:3950], {"inline_keyboard": keyboard}


def push_pending_drafts_to_telegram(
    db: Session,
    *,
    limit: int = 5,
    force_resend: bool = False,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Push un-notified clean Draft sequences to Mhide's Telegram HUD with inline Approve/Edit/Send buttons."""
    cfg = settings or get_settings()
    if cfg.app_env == "test" and transport is None:
        return 0
    token, chat_id = _resolve_bot_credentials(db, settings=cfg)
    if not token:
        return 0
    if not chat_id:
        det = detect_and_save_chat_id(
            db, token_override=token, settings=cfg, transport=transport
        )
        chat_id = str(det.get("chat_id") or "")
        if not chat_id:
            return 0

    stmt = (
        select(Sequence)
        .options(
            joinedload(Sequence.lead).joinedload(Lead.audit),
            selectinload(Sequence.messages),
        )
        .where(Sequence.state == "draft")
        .order_by(Sequence.id.asc())
    )
    drafts = db.execute(stmt).unique().scalars().all()
    sent_cards = 0

    for seq in drafts:
        if sent_cards >= limit:
            break
        lead = seq.lead
        if lead is None or lead.need_bucket == "skip":
            continue
        meta = dict(lead.metadata_json or {})
        brief = meta.get("outreach_brief") or {}
        if brief.get("recommendation") == "SKIP":
            continue
        if not force_resend and meta.get("tg_draft_notified_seq_id") == seq.id:
            continue

        contact = db.get(Contact, seq.contact_id) if seq.contact_id else None
        flags = get_lead_quality_flags(lead, recipient_email=contact.email if contact else None)
        if any(f.get("level") == "danger" for f in flags):
            continue

        card_html, markup = build_draft_hud_card(seq, db)
        msg_id = send_telegram_message(
            card_html,
            db=db,
            settings=cfg,
            reply_markup=markup,
            transport=transport,
        )
        if msg_id is not None:
            meta["tg_draft_msg_id"] = msg_id
            meta["tg_draft_notified_seq_id"] = seq.id
            meta["tg_draft_notified_at"] = datetime.now(timezone.utc).isoformat()
            lead.metadata_json = meta
            sent_cards += 1

    if sent_cards:
        db.commit()
    return sent_cards


def build_whatsapp_hud_card(
    lead: Lead,
    *,
    status_banner: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build a 1-tap Telegram WhatsApp Queue card for a verified WhatsApp lead."""
    from app.services.assistant import build_dm_script
    from app.services.whatsapp_verifier import build_whatsapp_send_url

    meta = dict(lead.metadata_json or {})
    e164 = str(meta.get("whatsapp_e164") or "").strip()
    script = build_dm_script(lead)
    wa_send_url = build_whatsapp_send_url(e164, script) if e164 else None
    audit = lead.audit
    ws = (audit.website_status if audit else None) or str(meta.get("website_status") or "UNKNOWN")

    lines: list[str] = []
    if status_banner:
        lines.append(status_banner)
        lines.append("")
    lines.append(f"💬 <b>WHATSAPP READY · {html.escape(lead.business_name)}</b>")
    lines.append(f"📍 {html.escape(lead.city)}, {html.escape(lead.country_code)} · <code>{html.escape(ws)}</code>")
    if e164:
        lines.append(f"📱 <code>+{html.escape(e164)}</code> (<code>{html.escape(str(meta.get('whatsapp_status') or 'verified_link'))}</code>)")
    lines.append("")
    lines.append("<b>Pre-filled Message (1-tap):</b>")
    lines.append(f"<blockquote>{html.escape(script)}</blockquote>")

    keyboard: list[list[dict[str, str]]] = []
    if wa_send_url:
        keyboard.append([{"text": "💬 Open & Send in WhatsApp", "url": wa_send_url}])
    if not status_banner:
        keyboard.append(
            [
                {"text": "✅ Mark Sent", "callback_data": f"wa_sent:{lead.id}"},
                {"text": "❌ Not on WA", "callback_data": f"wa_bad:{lead.id}"},
            ]
        )
    return "\n".join(lines)[:3950], {"inline_keyboard": keyboard}


def push_pending_whatsapp_leads_to_telegram(
    db: Session,
    *,
    limit: int = 5,
    force_resend: bool = False,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Push un-notified verified WhatsApp leads to Mhide's Telegram HUD with 1-tap wa.me buttons."""
    cfg = settings or get_settings()
    if cfg.app_env == "test" and transport is None:
        return 0
    token, chat_id = _resolve_bot_credentials(db, settings=cfg)
    if not token:
        return 0
    if not chat_id:
        det = detect_and_save_chat_id(
            db, token_override=token, settings=cfg, transport=transport
        )
        chat_id = str(det.get("chat_id") or "")
        if not chat_id:
            return 0

    leads = (
        db.execute(
            select(Lead)
            .options(joinedload(Lead.audit))
            .where(Lead.status.notin_(("suppressed", "won", "replied")))
            .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
            .limit(80)
        )
        .unique()
        .scalars()
        .all()
    )
    pushed = 0
    for lead in leads:
        if pushed >= limit:
            break
        meta = dict(lead.metadata_json or {})
        wa_status = str(meta.get("whatsapp_status") or "")
        if wa_status not in ("verified_link", "whatsapp_link_confirmed"):
            continue
        if not meta.get("whatsapp_e164"):
            continue
        if meta.get("whatsapp_sent_at"):
            continue
        if not force_resend and meta.get("tg_wa_notified_at"):
            continue

        card_html, markup = build_whatsapp_hud_card(lead)
        msg_id = send_telegram_message(
            card_html,
            db=db,
            settings=cfg,
            reply_markup=markup,
            transport=transport,
        )
        if msg_id is not None:
            meta["tg_wa_msg_id"] = msg_id
            meta["tg_wa_notified_at"] = datetime.now(timezone.utc).isoformat()
            lead.metadata_json = meta
            pushed += 1

    if pushed:
        db.commit()
    return pushed


def dispatch_sequence_step_now(
    db: Session,
    sequence_id: int,
    *,
    auto_approve: bool = False,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Immediately dispatch the current step of one sequence safely (used by Web UI & Telegram HUD)."""
    cfg = settings or get_settings()
    seq = db.get(Sequence, sequence_id)
    if seq is None:
        raise LookupError(f"Sequence {sequence_id} not found.")
    if seq.state == "draft" and auto_approve:
        seq = approve_sequence(db, sequence_id)
    if seq.state not in ("approved", "active"):
        raise PermissionError(f"Sequence is '{seq.state}'. Approve it before sending.")
    if bool(get_runtime_setting(db, "global_pause", False)):
        raise PermissionError("Global pause is ON. Resume sending first.")
    if bool(get_runtime_setting(db, "circuit_breaker_tripped", False)):
        raise PermissionError("Bounce circuit breaker is tripped. Reset in Settings first.")

    now = datetime.now(timezone.utc)
    daily_cap = _get_effective_global_cap(db, cfg)
    sent_today = count_sent_today(db, now_utc=now)
    if sent_today >= daily_cap:
        raise OverflowError(
            f"Daily send cap reached ({sent_today}/{daily_cap}). Try again tomorrow or raise cap safely."
        )

    lead = seq.lead
    contact = db.get(Contact, seq.contact_id)
    if contact is None:
        raise ValueError("Sequence is missing a contact email.")
    if is_suppressed(db, email=contact.email, domain=lead.root_domain):
        raise PermissionError("This contact/domain is on your suppression list.")

    msg = db.execute(
        select(Message)
        .where(
            Message.sequence_id == seq.id,
            Message.direction == "out",
            Message.step == seq.current_step,
            Message.status == "approved",
        )
        .limit(1)
    ).scalar_one_or_none()
    if msg is None:
        raise PermissionError("No approved message found for the current step.")

    lint = lint_draft(msg.step, msg.subject, msg.body)
    if not lint.passed:
        raise ValueError(f"Blocked by lint: {'; '.join(lint.issues)}")

    dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
    if not _atomic_claim_message(db, msg.id, now):
        raise PermissionError("Message was already claimed/sent.")

    in_reply_to, references = _get_thread_headers(db, seq.id)
    html_body: str | None = None
    if bool(get_runtime_setting(db, "open_tracking_enabled", False)):
        track_mode = get_runtime_setting(db, "open_tracking_mode", "off")
        if should_attach_open_pixel(msg.id, track_mode):
            pixel_url = build_open_pixel_url(msg.id, settings=cfg)
            html_body = build_tracked_html_body(msg.body, pixel_url)

    mailer = GmailSMTPAdapter(settings=cfg)
    result = mailer.send(
        OutgoingEmail(
            to_email=contact.email,
            subject=msg.subject,
            body=msg.body,
            from_email=cfg.sender_email,
            from_name=cfg.sender_name,
            in_reply_to=in_reply_to,
            references=references,
            html_body=html_body,
        ),
        dry_run=dry_run,
    )
    campaign = seq.campaign
    if result.success:
        msg.status = "sent"
        msg.dry_run = result.dry_run
        msg.rfc_message_id = result.rfc_message_id
        msg.in_reply_to = in_reply_to
        msg.thread_ref = result.thread_ref
        msg.sent_at = now
        msg.error_message = None
        lead.status = "sent"
        if seq.current_step == 1:
            seq.state = "active"
            seq.current_step = 2
            seq.next_send_at = next_window_start_utc(
                now,
                lead.timezone,
                min_days_ahead=campaign.seq_delay_step2_days,
                allowed_weekdays=campaign.send_weekdays_json,
                settings=cfg,
            )
        elif seq.current_step == 2:
            seq.state = "active"
            seq.current_step = 3
            gap_days = max(1, campaign.seq_delay_step3_days - campaign.seq_delay_step2_days)
            seq.next_send_at = next_window_start_utc(
                now,
                lead.timezone,
                min_days_ahead=gap_days,
                allowed_weekdays=campaign.send_weekdays_json,
                settings=cfg,
            )
        else:
            seq.state = "completed"
            seq.next_send_at = None
        event_type = "dry_run_sent" if result.dry_run else "sent"
        db.add(
            SendLog(
                log_date=now.strftime("%Y-%m-%d"),
                event_type=event_type,
                campaign_id=campaign.id,
                lead_id=lead.id,
                message_id=msg.id,
                detail=f"Sent step {msg.step} to {contact.email} ({lead.business_name})",
            )
        )
        if not result.dry_run:
            record_lead_tombstone(db, lead, reason="already_emailed")
        db.commit()
        if not result.dry_run:
            send_telegram_alert(
                format_sent_alert(
                    business_name=lead.business_name,
                    city=lead.city,
                    to_email=contact.email,
                    step=msg.step,
                    sent_today=sent_today + 1,
                    daily_cap=daily_cap,
                ),
                db=db,
                settings=cfg,
                transport=transport,
            )
        return {
            "success": True,
            "dry_run": result.dry_run,
            "to": contact.email,
            "step": msg.step,
            "rfc_message_id": result.rfc_message_id,
        }

    msg.status = "failed"
    msg.error_message = result.error
    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type="send_failed",
            campaign_id=campaign.id,
            lead_id=lead.id,
            message_id=msg.id,
            detail=f"Failed step {msg.step} to {contact.email}: {result.error}",
        )
    )
    db.commit()
    raise RuntimeError(f"Send failed: {result.error}")


def _parse_telegram_edit_text(raw_text: str, current_subject: str, step: int) -> tuple[str, str]:
    """Parse optional 'Subject: ...' header + body from a Telegram reply, keeping Step 1 opt-out compliant."""
    text = (raw_text or "").strip()
    new_subject = current_subject
    new_body = text

    lines = text.splitlines()
    if lines and re.match(r"^\s*subject\s*:\s*", lines[0], flags=re.IGNORECASE):
        parsed_subj = re.sub(r"^\s*subject\s*:\s*", "", lines[0], flags=re.IGNORECASE).strip()
        rest = "\n".join(lines[1:]).strip()
        if parsed_subj and rest:
            new_subject = parsed_subj[:280]
            new_body = rest
        elif parsed_subj and not rest:
            new_subject = parsed_subj[:280]
            new_body = ""

    if new_body and step == 1:
        lower_body = new_body.lower()
        has_opt_out = any(
            marker in lower_body
            for marker in ("reply 'no'", 'reply "no"', "won't reach out", "opt out", "unsubscribe")
        )
        if not has_opt_out:
            new_body = f"{new_body.rstrip()}\n\n{OPT_OUT_LINE}"

    return new_subject, new_body


async def process_telegram_update(
    db: Session,
    update: dict[str, Any],
    *,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """Handle an incoming Telegram callback button press or text command/edit reply."""
    cfg = settings or get_settings()
    token, authorized_chat_id = _resolve_bot_credentials(db, settings=cfg)
    if not token:
        return {"ok": False, "reason": "no_token"}

    # 1. Inline Keyboard Button Presses (`callback_query`)
    cb = update.get("callback_query")
    if isinstance(cb, dict):
        cb_id = str(cb.get("id") or "")
        cb_msg = cb.get("message") or {}
        cb_chat_id = str((cb_msg.get("chat") or {}).get("id") or "")
        cb_msg_id = cb_msg.get("message_id")
        data = str(cb.get("data") or "").strip()

        if authorized_chat_id and cb_chat_id and cb_chat_id != authorized_chat_id:
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": "Unauthorized chat.", "show_alert": True},
                transport=transport,
            )
            return {"ok": False, "reason": "unauthorized_chat"}

        if not authorized_chat_id and cb_chat_id:
            set_runtime_setting(db, "telegram_chat_id", cb_chat_id)
            authorized_chat_id = cb_chat_id

        parts = data.split(":")
        action = parts[0] if parts else ""
        try:
            target_id = int(parts[1]) if len(parts) >= 2 else 0
        except ValueError:
            target_id = 0

        # 1-Tap WhatsApp Queue callbacks (`wa_sent:<lead_id>` / `wa_bad:<lead_id>`)
        if action in ("wa_sent", "wa_bad"):
            wa_lead = db.get(Lead, target_id)
            if wa_lead is None:
                _tg_api_post(
                    token,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": f"Lead #{target_id} not found."},
                    transport=transport,
                )
                return {"ok": True, "action": "missing_lead"}
            meta = dict(wa_lead.metadata_json or {})
            now_dt = datetime.now(timezone.utc)
            if action == "wa_sent":
                meta["whatsapp_sent_at"] = now_dt.isoformat()
                wa_lead.metadata_json = meta
                db.add(
                    SendLog(
                        log_date=now_dt.strftime("%Y-%m-%d"),
                        campaign_id=wa_lead.campaign_id,
                        lead_id=wa_lead.id,
                        event_type="whatsapp_sent",
                        detail=f"Marked sent via Telegram HUD (+{meta.get('whatsapp_e164') or ''})",
                    )
                )
                db.commit()
                banner = "✅ <b>SENT ON WHATSAPP · LOGGED</b>"
                toast_txt = f"✅ Marked {wa_lead.business_name} sent on WhatsApp!"
                out_action = "whatsapp_sent"
            else:
                meta["whatsapp_status"] = "whatsapp_link_invalid"
                meta["whatsapp_capable"] = False
                meta["whatsapp_reason"] = "Marked not on WhatsApp via Telegram HUD"
                wa_lead.metadata_json = meta
                db.add(
                    SendLog(
                        log_date=now_dt.strftime("%Y-%m-%d"),
                        campaign_id=wa_lead.campaign_id,
                        lead_id=wa_lead.id,
                        event_type="whatsapp_invalid",
                        detail=f"Marked not on WhatsApp via Telegram HUD (+{meta.get('whatsapp_e164') or ''})",
                    )
                )
                db.commit()
                banner = "❌ <b>NOT ON WHATSAPP · REMOVED FROM QUEUE</b>"
                toast_txt = f"❌ Removed {wa_lead.business_name} from WA queue."
                out_action = "whatsapp_invalid"

            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": toast_txt[:180]},
                transport=transport,
            )
            if cb_chat_id and cb_msg_id:
                card_html, markup = build_whatsapp_hud_card(wa_lead, status_banner=banner)
                _tg_api_post(
                    token,
                    "editMessageText",
                    {
                        "chat_id": cb_chat_id,
                        "message_id": cb_msg_id,
                        "text": card_html,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                        "reply_markup": markup,
                    },
                    transport=transport,
                )
            return {"ok": True, "action": out_action, "lead_id": wa_lead.id}

        seq_id = target_id

        seq = (
            db.execute(
                select(Sequence)
                .options(
                    joinedload(Sequence.lead).joinedload(Lead.audit),
                    joinedload(Sequence.campaign),
                    selectinload(Sequence.messages),
                )
                .where(Sequence.id == seq_id)
            )
            .unique()
            .scalar_one_or_none()
        )
        if seq is None:
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": f"Sequence #{seq_id} was already removed."},
                transport=transport,
            )
            return {"ok": True, "action": "missing_sequence"}

        def _refresh_card(banner: str | None = None, show_all: bool = False) -> None:
            if not cb_chat_id or not cb_msg_id:
                return
            db.refresh(seq)
            text_html, markup = build_draft_hud_card(
                seq, db, show_all_steps=show_all, status_banner=banner
            )
            _tg_api_post(
                token,
                "editMessageText",
                {
                    "chat_id": cb_chat_id,
                    "message_id": cb_msg_id,
                    "text": text_html,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                    "reply_markup": markup,
                },
                transport=transport,
            )

        if action == "approve":
            try:
                if seq.state == "draft":
                    approve_sequence(db, seq.id)
                _tg_api_post(
                    token,
                    "answerCallbackQuery",
                    {
                        "callback_query_id": cb_id,
                        "text": "✅ Approved! Will send automatically in local morning window.",
                    },
                    transport=transport,
                )
                _refresh_card(
                    banner=f"🟢 <b>APPROVED VIA TELEGRAM (#{seq.id}) · AUTO-SEND QUEUED</b>"
                )
                return {"ok": True, "action": "approved", "sequence_id": seq.id}
            except Exception as exc:
                _tg_api_post(
                    token,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": f"Blocked: {str(exc)[:160]}", "show_alert": True},
                    transport=transport,
                )
                return {"ok": False, "action": "approve_failed", "error": str(exc)}

        if action == "sendnow":
            try:
                res = dispatch_sequence_step_now(
                    db,
                    seq.id,
                    auto_approve=True,
                    settings=cfg,
                    transport=transport,
                )
                mode_lbl = "SIMULATED (DRY_RUN)" if res["dry_run"] else "SENT LIVE"
                _tg_api_post(
                    token,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": f"🚀 {mode_lbl} to {res['to']}!"},
                    transport=transport,
                )
                _refresh_card(
                    banner=f"🚀 <b>{mode_lbl} STEP {res['step']} TO {html.escape(res['to'])} (#{seq.id})</b>"
                )
                return {"ok": True, "action": "sent_now", "sequence_id": seq.id}
            except Exception as exc:
                _tg_api_post(
                    token,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": f"Send blocked: {str(exc)[:160]}", "show_alert": True},
                    transport=transport,
                )
                return {"ok": False, "action": "sendnow_failed", "error": str(exc)}

        if action == "steps":
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": "Showing Steps 1–3"},
                transport=transport,
            )
            _refresh_card(show_all=True)
            return {"ok": True, "action": "steps", "sequence_id": seq.id}

        if action == "card":
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": "Compact view"},
                transport=transport,
            )
            _refresh_card(show_all=False)
            return {"ok": True, "action": "card", "sequence_id": seq.id}

        if action == "edit":
            step_num = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
            target_msg = next(
                (m for m in seq.messages if m.direction == "out" and m.step == step_num),
                None,
            )
            if target_msg is None or target_msg.status == "sent":
                _tg_api_post(
                    token,
                    "answerCallbackQuery",
                    {"callback_query_id": cb_id, "text": "That step was already sent and cannot be edited.", "show_alert": True},
                    transport=transport,
                )
                return {"ok": False, "action": "edit_locked"}

            set_runtime_setting(
                db,
                "telegram_pending_edit",
                {
                    "sequence_id": seq.id,
                    "message_id": target_msg.id,
                    "step": step_num,
                    "card_message_id": cb_msg_id,
                    "business_name": seq.lead.business_name,
                },
            )
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": f"✏️ Reply with new text for Email {step_num}"},
                transport=transport,
            )
            _tg_api_post(
                token,
                "sendMessage",
                {
                    "chat_id": cb_chat_id,
                    "text": (
                        f"✏️ <b>Editing Email {step_num} for {html.escape(seq.lead.business_name)} (#{seq.id})</b>\n\n"
                        f"<b>Current Subject:</b> <code>{html.escape(target_msg.subject)}</code>\n\n"
                        "Send your updated email text in your next message.\n"
                        "<i>Tip: Put <code>Subject: new subject</code> on line 1 if you also want to change the subject, or send /cancel to keep as-is.</i>"
                    ),
                    "parse_mode": "HTML",
                    "reply_markup": {"force_reply": True, "selective": True},
                },
                transport=transport,
            )
            return {"ok": True, "action": "edit_prompted", "sequence_id": seq.id, "step": step_num}

        if action == "regen":
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": "🔄 Rewriting draft with AI…"},
                transport=transport,
            )
            if seq.lead is not None:
                await generate_drafts_for_lead(db, seq.lead, regenerate=True)
                db.commit()
            _refresh_card(banner=f"✨ <b>REWRITTEN DRAFT READY (#{seq.id})</b>")
            return {"ok": True, "action": "regenerated", "sequence_id": seq.id}

        if action == "discard":
            lead = seq.lead
            b_name = lead.business_name if lead else f"#{seq.id}"
            has_sent = any(m.status == "sent" for m in seq.messages)
            for m in list(seq.messages):
                if m.status != "sent":
                    db.delete(m)
            db.delete(seq)
            if lead is not None:
                record_lead_tombstone(
                    db, lead, reason="already_emailed" if has_sent else "deleted"
                )
                lead.status = "skipped"
            db.commit()
            _tg_api_post(
                token,
                "answerCallbackQuery",
                {"callback_query_id": cb_id, "text": f"🗑 Skipped & blocked {b_name}"},
                transport=transport,
            )
            if cb_chat_id and cb_msg_id:
                _tg_api_post(
                    token,
                    "editMessageText",
                    {
                        "chat_id": cb_chat_id,
                        "message_id": cb_msg_id,
                        "text": f"🗑 <b>SKIPPED &amp; BLOCKED:</b> {html.escape(b_name)} (#{seq_id})",
                        "parse_mode": "HTML",
                    },
                    transport=transport,
                )
            return {"ok": True, "action": "discarded", "sequence_id": seq_id}

        _tg_api_post(
            token,
            "answerCallbackQuery",
            {"callback_query_id": cb_id, "text": "Unknown action."},
            transport=transport,
        )
        return {"ok": False, "action": "unknown_callback"}

    # 2. Text Messages (Commands & Draft Edit Replies)
    msg_obj = update.get("message")
    if not isinstance(msg_obj, dict):
        return {"ok": True, "action": "ignored"}

    chat_id = str((msg_obj.get("chat") or {}).get("id") or "")
    text = str(msg_obj.get("text") or "").strip()
    if not chat_id or not text:
        return {"ok": True, "action": "empty_message"}

    if authorized_chat_id and chat_id != authorized_chat_id:
        return {"ok": False, "reason": "unauthorized_chat"}

    if not authorized_chat_id:
        set_runtime_setting(db, "telegram_chat_id", chat_id)
        authorized_chat_id = chat_id

    lower_cmd = text.lower().split()[0]
    if lower_cmd == "/cancel":
        set_runtime_setting(db, "telegram_pending_edit", None)
        send_telegram_message(
            "✖️ Edit cancelled — draft kept unchanged.",
            db=db,
            settings=cfg,
            transport=transport,
        )
        return {"ok": True, "action": "edit_cancelled"}

    if lower_cmd in ("/start", "/help"):
        set_runtime_setting(db, "telegram_pending_edit", None)
        send_telegram_message(
            "🤖 <b>Mhide Autonomous Outreach HUD Active!</b>\n\n"
            "New client drafts automatically arrive right here with 1-tap buttons:\n"
            "• <b>✅ Approve</b> — queues for prospect's local morning window\n"
            "• <b>🚀 Send Now</b> — dispatches immediately\n"
            "• <b>✏️ Edit Draft</b> — reply right in Telegram to tweak subject or body\n"
            "• <b>🔄 AI Rewrite</b> — regenerates with Gemini\n"
            "• <b>🗑 Skip</b> — deletes &amp; blocks the lead\n\n"
            "<b>Quick Commands:</b>\n"
            "/drafts — Send waiting drafts to this chat now\n"
            "/wa — Send verified 1-tap WhatsApp leads now\n"
            "/approveall — Approve all clean waiting drafts\n"
            "/status — Check today's sends, queue &amp; campaigns",
            db=db,
            settings=cfg,
            transport=transport,
        )
        pushed = push_pending_drafts_to_telegram(
            db, limit=5, force_resend=True, settings=cfg, transport=transport
        )
        return {"ok": True, "action": "help", "drafts_pushed": pushed}

    if lower_cmd == "/wa":
        pushed_wa = push_pending_whatsapp_leads_to_telegram(
            db, limit=5, force_resend=True, settings=cfg, transport=transport
        )
        if pushed_wa == 0:
            send_telegram_message(
                "💬 No un-sent verified WhatsApp leads right now — Autopilot will push new ones here automatically!",
                db=db,
                settings=cfg,
                transport=transport,
            )
        return {"ok": True, "action": "wa_pushed", "count": pushed_wa}

    if lower_cmd == "/drafts":
        pushed = push_pending_drafts_to_telegram(
            db, limit=5, force_resend=True, settings=cfg, transport=transport
        )
        if pushed == 0:
            send_telegram_message(
                "✨ No waiting unapproved drafts right now — Autopilot is actively scouting new businesses and will send fresh drafts here automatically!",
                db=db,
                settings=cfg,
                transport=transport,
            )
        return {"ok": True, "action": "drafts_pushed", "count": pushed}

    if lower_cmd == "/approveall":
        drafts = db.execute(select(Sequence).where(Sequence.state == "draft")).scalars().all()
        approved_cnt = 0
        for s in drafts:
            contact = db.get(Contact, s.contact_id) if s.contact_id else None
            flags = get_lead_quality_flags(s.lead, recipient_email=contact.email if contact else None)
            if any(f.get("level") == "danger" for f in flags):
                continue
            try:
                approve_sequence(db, s.id)
                approved_cnt += 1
            except Exception:
                continue
        send_telegram_message(
            f"🟢 Approved <b>{approved_cnt}</b> clean draft sequence(s)! Autopilot will dispatch them in each prospect's local business window.",
            db=db,
            settings=cfg,
            transport=transport,
        )
        return {"ok": True, "action": "approved_all", "approved": approved_cnt}

    if lower_cmd == "/status":
        sent_today = count_sent_today(db)
        cap = _get_effective_global_cap(db, cfg)
        camps = int(db.execute(select(func.count(Campaign.id))).scalar() or 0)
        leads_cnt = int(db.execute(select(func.count(Lead.id))).scalar() or 0)
        draft_cnt = int(
            db.execute(select(func.count(Sequence.id)).where(Sequence.state == "draft")).scalar() or 0
        )
        ready_cnt = int(
            db.execute(
                select(func.count(Sequence.id)).where(Sequence.state.in_(("approved", "active")))
            ).scalar()
            or 0
        )
        send_telegram_message(
            f"📊 <b>Mhide 24/7 Engine Status</b>\n"
            f"• <b>Sent Today:</b> {sent_today} / {cap}\n"
            f"• <b>Drafts Waiting Your Approval:</b> {draft_cnt} (/drafts)\n"
            f"• <b>Approved / Active Sequences:</b> {ready_cnt}\n"
            f"• <b>Campaigns / Leads Explored:</b> {camps} campaigns · {leads_cnt} leads\n"
            f"• <b>Dashboard:</b> {html.escape(cfg.public_base_url)}",
            db=db,
            settings=cfg,
            transport=transport,
        )
        return {"ok": True, "action": "status"}

    # Check if Mhide is replying to an active `✏️ Edit Draft` prompt
    pending = get_runtime_setting(db, "telegram_pending_edit", None)
    if isinstance(pending, dict) and pending.get("message_id"):
        target_msg_id = int(pending["message_id"])
        seq_id = int(pending.get("sequence_id") or 0)
        step_num = int(pending.get("step") or 1)
        target_msg = db.get(Message, target_msg_id)
        if target_msg is None or target_msg.status not in ("draft", "approved"):
            set_runtime_setting(db, "telegram_pending_edit", None)
            send_telegram_message(
                "⚠️ That message is no longer editable (already sent or removed).",
                db=db,
                settings=cfg,
                transport=transport,
            )
            return {"ok": False, "action": "edit_expired"}

        new_subj, new_body = _parse_telegram_edit_text(text, target_msg.subject, step_num)
        updated_msg, lint = update_draft_message(
            db,
            target_msg.id,
            subject=new_subj,
            body=new_body if new_body else None,
        )
        set_runtime_setting(db, "telegram_pending_edit", None)

        seq = (
            db.execute(
                select(Sequence)
                .options(
                    joinedload(Sequence.lead).joinedload(Lead.audit),
                    selectinload(Sequence.messages),
                )
                .where(Sequence.id == seq_id)
            )
            .unique()
            .scalar_one_or_none()
        )
        if seq is not None:
            status_note = (
                f"✏️ <b>UPDATED EMAIL {step_num} (#{seq.id}) · LINT PASS ✅</b>"
                if lint.passed
                else f"⚠️ <b>UPDATED EMAIL {step_num} (#{seq.id}) · LINT WARNING</b>"
            )
            card_html, markup = build_draft_hud_card(
                seq,
                db,
                show_all_steps=(step_num > 1),
                status_banner=status_note,
            )
            send_telegram_message(
                card_html,
                db=db,
                settings=cfg,
                reply_markup=markup,
                transport=transport,
            )
        return {
            "ok": True,
            "action": "edited",
            "sequence_id": seq_id,
            "message_id": updated_msg.id,
            "lint_passed": lint.passed,
        }

    return {"ok": True, "action": "unhandled_text"}


async def poll_telegram_updates_once(
    db: Session,
    *,
    settings: Settings | None = None,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Poll Telegram getUpdates ONLY when no HTTPS webhook is active (so local dev works without deleting Render's 24/7 webhook)."""
    cfg = settings or get_settings()
    if cfg.app_env == "test" and transport is None:
        return 0
    token, _chat_id = _resolve_bot_credentials(db, settings=cfg)
    if not token:
        return 0

    try:
        with httpx.Client(timeout=8.0, transport=transport) as client:
            wh_resp = client.get(f"https://api.telegram.org/bot{token}/getWebhookInfo")
            wh_data = wh_resp.json()
            if wh_data.get("ok") and (wh_data.get("result") or {}).get("url"):
                # Render Cloud HTTPS webhook is active — let webhook deliver updates in real time!
                return 0

            offset = int(get_runtime_setting(db, "telegram_update_offset", 0) or 0)
            params: dict[str, Any] = {"timeout": 0, "limit": 20}
            if offset > 0:
                params["offset"] = offset
            upd_resp = client.get(
                f"https://api.telegram.org/bot{token}/getUpdates", params=params
            )
            upd_data = upd_resp.json()
    except Exception as exc:
        logger.debug("Telegram poll skipped: %s", exc)
        return 0

    if not upd_data.get("ok"):
        return 0

    processed = 0
    max_update_id = 0
    for item in upd_data.get("result") or []:
        uid = int(item.get("update_id") or 0)
        if uid > max_update_id:
            max_update_id = uid
        try:
            await process_telegram_update(db, item, settings=cfg, transport=transport)
            processed += 1
        except Exception as exc:
            logger.exception("Error processing Telegram update %s: %s", uid, exc)

    if max_update_id > 0:
        set_runtime_setting(db, "telegram_update_offset", max_update_id + 1)
    return processed
