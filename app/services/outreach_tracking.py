"""Phase 8: Unified outreach lifecycle tracking, manual WhatsApp/DM sent confirmation,
timezone-aware follow-up scheduling, and chronological conversation timeline.

Reuses existing Message, Sequence, SendLog, and Lead tables (zero DDL migrations).
Hard rules:
- Opening WhatsApp or copying a message NEVER marks it as sent.
- SENT_TO_PROVIDER is NEVER falsely reported as DELIVERED.
- Proxy/unreliable opens are NEVER reported as confirmed OPENED.
- Duplicate manual sends and duplicate follow-ups are prevented deterministically.
- No automatic real-world outreach is ever triggered from this module.
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Lead, Message, SendLog, Sequence, SuppressionEntry

# Canonical unified outreach lifecycle stages
CANONICAL_STAGES: tuple[str, ...] = (
    "drafted",
    "approved",
    "sent",
    "delivered",
    "opened",
    "replied",
    "interested",
    "meeting",
    "proposal",
    "bounced",
    "failed",
    "won",
    "lost",
    "not_interested",
)

SUPPORTED_CHANNELS: tuple[str, ...] = (
    "email",
    "whatsapp",
    "instagram",
    "facebook",
    "manual",
)

TERMINAL_OUTCOMES: tuple[str, ...] = ("won", "lost", "not_interested")

# Validated outcome transitions from canonical stage -> allowed manual outcomes
ALLOWED_OUTCOME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "new": ("sent", "replied", "won", "lost", "not_interested", "failed"),
    "drafted": ("approved", "sent", "replied", "won", "lost", "not_interested", "failed"),
    "approved": ("sent", "replied", "won", "lost", "not_interested", "failed"),
    "sent": ("delivered", "opened", "replied", "bounced", "failed", "won", "lost", "not_interested"),
    "delivered": ("opened", "replied", "bounced", "won", "lost", "not_interested"),
    "opened": ("replied", "won", "lost", "not_interested"),
    "replied": ("interested", "won", "lost", "not_interested"),
    "interested": ("meeting", "proposal", "won", "lost", "not_interested"),
    "meeting": ("interested", "proposal", "won", "lost", "not_interested"),
    "proposal": ("meeting", "won", "lost", "not_interested"),
    "bounced": ("lost", "not_interested"),
    "failed": ("sent", "lost", "not_interested"),
    "won": ("replied", "lost"),
    "lost": ("replied", "won"),
    "not_interested": ("replied",),
}

_PROTECTED_LEAD_STATUSES = ("replied", "won", "lost", "not_interested")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    txt = str(raw).strip()
    if txt.endswith("Z"):
        txt = txt[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(txt)
    except ValueError:
        return None
    return _as_utc(dt)


def _safe_tz(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def suggest_next_followup_utc(
    base_utc: datetime | None,
    tz_name: str | None,
    *,
    business_days_ahead: int = 3,
    local_hour: int = 10,
) -> dict[str, str]:
    """Suggest a sensible weekday morning follow-up date in the lead's local timezone."""
    base = _as_utc(base_utc) or _utcnow()
    tz = _safe_tz(tz_name)
    local_dt = base.astimezone(tz)
    added = 0
    candidate = local_dt
    target_days = max(1, min(int(business_days_ahead), 30))
    while added < target_days:
        candidate += timedelta(days=1)
        if candidate.weekday() < 5:
            added += 1
    candidate = candidate.replace(hour=max(7, min(local_hour, 18)), minute=0, second=0, microsecond=0)
    due_utc = candidate.astimezone(timezone.utc)
    return {
        "due_at": due_utc.isoformat(),
        "due_local_label": candidate.strftime("%a, %b %d · %I:%M %p %Z"),
        "timezone": tz.key,
    }


def _manual_send_fingerprint(lead_id: int, channel: str, body: str, sent_dt: datetime) -> str:
    norm_body = " ".join((body or "").lower().split())[:240]
    bucket = sent_dt.strftime("%Y-%m-%dT%H")
    raw = f"{lead_id}|{channel}|{norm_body}|{bucket}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _canonical_stage_for_lead(lead: Lead, messages: list[Message]) -> str:
    """Compute honest, evidence-based canonical lifecycle stage for a lead."""
    meta = lead.metadata_json or {}
    explicit_outcome = str(meta.get("outreach_outcome") or "").lower()
    if explicit_outcome in TERMINAL_OUTCOMES:
        return explicit_outcome
    explicit_stage = str(meta.get("outreach_stage") or "").lower()
    if explicit_stage in ("interested", "meeting", "proposal"):
        return explicit_stage
    ls = (lead.status or "").lower()
    if ls in TERMINAL_OUTCOMES:
        return ls
    if ls == "replied" or any(m.direction == "in" and m.status == "received" for m in messages):
        return "replied"
    if ls == "bounced" or any(m.status == "bounced" for m in messages):
        return "bounced"
    if int(meta.get("human_opens") or 0) > 0:
        return "opened"
    if any(
        m.direction == "out"
        and m.status == "delivered"
        and bool((m.quality_report_json or {}).get("delivery_confirmed"))
        for m in messages
    ):
        return "delivered"
    if ls == "sent" or any(m.direction == "out" and m.status in ("sent", "sent_to_provider", "delivered") for m in messages):
        return "sent"
    if any(m.direction == "out" and m.status == "failed" for m in messages):
        return "failed"
    if any(m.direction == "out" and m.status == "approved" for m in messages):
        return "approved"
    if any(m.direction == "out" and m.status == "draft" for m in messages):
        return "drafted"
    return "new"


def _message_canonical_status(msg: Message) -> str:
    st = (msg.status or "").lower()
    qr = msg.quality_report_json or {}
    if msg.direction == "in":
        return "bounced" if st == "bounced" else "replied"
    if st == "bounced":
        return "bounced"
    if st == "failed":
        return "failed"
    if st == "delivered":
        return "delivered" if bool(qr.get("delivery_confirmed")) else "sent"
    if st == "opened":
        return "opened" if bool(qr.get("verified_open")) else "sent"
    if st in ("sent", "sent_to_provider"):
        return "sent"
    if st == "approved":
        return "approved"
    if st == "discarded":
        return "discarded"
    return "drafted"


def _followup_bucket(fu: dict[str, Any], now_utc: datetime) -> str:
    status = str(fu.get("status") or "scheduled").lower()
    if status in ("completed", "cancelled"):
        return status
    due_dt = _parse_iso_utc(fu.get("due_at"))
    if due_dt is None:
        return "upcoming"
    if due_dt < now_utc:
        return "overdue"
    tz = _safe_tz(fu.get("lead_timezone"))
    if due_dt.astimezone(tz).date() == now_utc.astimezone(tz).date():
        return "due_today"
    if (due_dt - now_utc) <= timedelta(hours=24):
        return "due_today"
    return "upcoming"


def _serialize_followup(fu: dict[str, Any], lead: Lead, now_utc: datetime) -> dict[str, Any]:
    due_dt = _parse_iso_utc(fu.get("due_at"))
    tz = _safe_tz(fu.get("lead_timezone") or lead.timezone)
    local_label = (
        due_dt.astimezone(tz).strftime("%a, %b %d · %I:%M %p %Z")
        if due_dt is not None
        else "Unscheduled"
    )
    bucket = _followup_bucket(fu, now_utc)
    return {
        "id": str(fu.get("id")),
        "lead_id": lead.id,
        "business_name": lead.business_name,
        "city": lead.city,
        "country_code": lead.country_code,
        "lead_timezone": tz.key,
        "channel": str(fu.get("channel") or "whatsapp"),
        "note": str(fu.get("note") or ""),
        "due_at": due_dt.isoformat() if due_dt else fu.get("due_at"),
        "due_local_label": local_label,
        "status": str(fu.get("status") or "scheduled"),
        "bucket": bucket,
        "is_overdue": bucket == "overdue",
        "is_due_today": bucket == "due_today",
        "created_at": fu.get("created_at"),
        "completed_at": fu.get("completed_at"),
        "cancelled_at": fu.get("cancelled_at"),
        "suggested_from_message_id": fu.get("suggested_from_message_id"),
    }


def _cancel_open_followups(meta: dict[str, Any], now_iso: str, reason: str) -> int:
    existing = list(meta.get("follow_ups") or [])
    changed = 0
    for item in existing:
        if isinstance(item, dict) and str(item.get("status") or "scheduled") == "scheduled":
            item["status"] = "cancelled"
            item["cancelled_at"] = now_iso
            item["cancel_reason"] = reason
            changed += 1
    meta["follow_ups"] = existing
    return changed


def _cancel_pipeline_followups(meta: dict[str, Any], now_iso: str) -> None:
    followups = list(meta.get("follow_ups") or [])
    for item in followups:
        if (
            isinstance(item, dict)
            and str(item.get("status") or "scheduled") == "scheduled"
            and str(item.get("note") or "").startswith("Pipeline next action:")
        ):
            item["status"] = "cancelled"
            item["cancelled_at"] = now_iso
            item["cancel_reason"] = "pipeline_stage_advanced"
    meta["follow_ups"] = followups


def confirm_manual_outreach_sent(
    db: Session,
    lead: Lead,
    *,
    channel: str,
    body: str,
    subject: str | None = None,
    sent_at: datetime | None = None,
    schedule_followup_days: int | None = None,
    followup_note: str | None = None,
) -> dict[str, Any]:
    """Explicitly record a manually confirmed outbound WhatsApp/IG/FB/manual send.

    Prevents duplicates via deterministic (lead, channel, body, hour) fingerprint.
    Never called automatically when merely opening WhatsApp or copying text.
    """
    norm_channel = (channel or "whatsapp").strip().lower()
    if norm_channel not in SUPPORTED_CHANNELS or norm_channel == "email":
        raise ValueError(f"Manual confirmation supports: whatsapp, instagram, facebook, manual (got {channel!r}).")
    clean_body = (body or "").strip()
    if not clean_body:
        raise ValueError("Message content is required to confirm a sent message.")

    now = _utcnow()
    eff_sent = _as_utc(sent_at) or now
    fp = _manual_send_fingerprint(lead.id, norm_channel, clean_body, eff_sent)

    # Duplicate check against existing outbound manual messages on this lead
    existing_msgs = (
        db.execute(
            select(Message).where(
                Message.lead_id == lead.id,
                Message.direction == "out",
                Message.channel == norm_channel,
            )
        )
        .scalars()
        .all()
    )
    for em in existing_msgs:
        qr = em.quality_report_json or {}
        if qr.get("fingerprint") == fp:
            suggested = suggest_next_followup_utc(em.sent_at or eff_sent, lead.timezone)
            return {
                "recorded": False,
                "duplicate_prevented": True,
                "message_id": em.id,
                "channel": norm_channel,
                "status": "sent",
                "sent_at": (em.sent_at or eff_sent).isoformat(),
                "lead_status": lead.status,
                "suggested_followup": suggested,
                "followup": None,
            }

    step_num = len(existing_msgs) + 1
    clean_subject = (subject or f"{norm_channel.title()} outreach · {lead.business_name}").strip()[:300]
    msg = Message(
        sequence_id=None,
        lead_id=lead.id,
        contact_id=None,
        direction="out",
        channel=norm_channel,
        language_code=lead.preferred_language,
        step=step_num,
        subject=clean_subject,
        body=clean_body,
        status="sent",
        dry_run=False,
        sent_at=eff_sent,
        quality_report_json={
            "confirmation_source": "manual_user_confirmed",
            "delivery_confirmed": False,  # Honest: user sent outside Prospecta; delivery receipt not confirmed
            "verified_open": False,
            "fingerprint": fp,
        },
    )
    db.add(msg)
    db.flush()

    prev_status = lead.status
    if (lead.status or "").lower() not in _PROTECTED_LEAD_STATUSES:
        lead.status = "sent"

    meta = dict(lead.metadata_json or {})
    meta["last_manual_outreach_at"] = eff_sent.isoformat()
    meta["last_manual_outreach_channel"] = norm_channel
    meta["manual_outreach_count"] = int(meta.get("manual_outreach_count") or 0) + 1
    lead.metadata_json = meta

    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type=f"{norm_channel}_sent",
            campaign_id=lead.campaign_id,
            lead_id=lead.id,
            message_id=msg.id,
            detail=f"Manually confirmed {norm_channel.upper()} sent to {lead.business_name} (status: {prev_status} → {lead.status})",
        )
    )
    db.commit()

    suggested = suggest_next_followup_utc(eff_sent, lead.timezone)
    scheduled_fu = None
    if schedule_followup_days is not None and int(schedule_followup_days) > 0:
        sug_custom = suggest_next_followup_utc(eff_sent, lead.timezone, business_days_ahead=int(schedule_followup_days))
        scheduled_fu = schedule_followup(
            db,
            lead,
            channel=norm_channel,
            due_at=sug_custom["due_at"],
            note=followup_note or f"Follow up on {norm_channel.title()} message",
            suggested_from_message_id=msg.id,
        )["followup"]

    return {
        "recorded": True,
        "duplicate_prevented": False,
        "message_id": msg.id,
        "channel": norm_channel,
        "status": "sent",
        "sent_at": eff_sent.isoformat(),
        "lead_status": lead.status,
        "suggested_followup": suggested,
        "followup": scheduled_fu,
    }


def validate_and_apply_outcome(
    db: Session,
    lead: Lead,
    *,
    outcome: str,
    channel: str | None = None,
    reply_text: str | None = None,
    note: str | None = None,
    loss_reason: str | None = None,
    next_action: str | None = None,
    next_action_channel: str | None = None,
    next_action_due_at: str | None = None,
    delivery_confirmed: bool = False,
) -> dict[str, Any]:
    """Validate and apply an outreach status/outcome transition with honest evidence tracking."""
    target = (outcome or "").strip().lower()
    if target not in CANONICAL_STAGES:
        raise ValueError(f"Unsupported outcome {outcome!r}. Allowed: {', '.join(CANONICAL_STAGES)}.")

    messages = (
        db.execute(select(Message).where(Message.lead_id == lead.id))
        .scalars()
        .all()
    )
    current = _canonical_stage_for_lead(lead, messages)
    allowed = ALLOWED_OUTCOME_TRANSITIONS.get(current, ())
    if target != current and target not in allowed:
        raise ValueError(
            f"Invalid transition from '{current}' to '{target}'. Allowed next states: {', '.join(allowed) or 'none'}."
        )

    if target == "delivered" and not delivery_confirmed:
        raise ValueError("Cannot mark 'delivered' without delivery confirmation.")
    clean_loss_reason = (loss_reason or "").strip()
    if target == "lost" and not clean_loss_reason:
        raise ValueError("A reason is required when marking a lead lost.")
    if target != "lost" and clean_loss_reason:
        raise ValueError("loss_reason can only be provided when outcome is 'lost'.")

    now = _utcnow()
    now_iso = now.isoformat()
    meta = dict(lead.metadata_json or {})
    norm_channel = (channel or str(meta.get("last_manual_outreach_channel") or "whatsapp")).strip().lower()
    if norm_channel not in SUPPORTED_CHANNELS:
        norm_channel = "manual"

    created_msg_id: int | None = None
    if target == "replied" and reply_text and reply_text.strip():
        clean_reply = reply_text.strip()
        in_msg = Message(
            sequence_id=None,
            lead_id=lead.id,
            contact_id=None,
            direction="in",
            channel=norm_channel,
            step=1,
            subject=f"{norm_channel.title()} reply · {lead.business_name}",
            body=clean_reply,
            status="received",
            sentiment="unknown",
            dry_run=False,
            received_at=now,
            quality_report_json={"confirmation_source": "manual_reply_logged"},
        )
        db.add(in_msg)
        db.flush()
        created_msg_id = in_msg.id

    if target == "delivered" and delivery_confirmed:
        # Mark most recent outbound message as confirmed delivered
        out_msgs = sorted(
            [m for m in messages if m.direction == "out" and m.status in ("sent", "sent_to_provider")],
            key=lambda m: m.id,
            reverse=True,
        )
        if out_msgs:
            latest = out_msgs[0]
            latest.status = "delivered"
            qr = dict(latest.quality_report_json or {})
            qr["delivery_confirmed"] = True
            qr["delivery_confirmed_at"] = now_iso
            latest.quality_report_json = qr

    # Update lead status & outcome cleanly
    if target in ("won", "lost", "not_interested"):
        meta["outreach_outcome"] = target
        meta["outreach_outcome_at"] = now_iso
        meta.pop("outreach_stage", None)
        if target == "lost":
            meta["loss_reason"] = clean_loss_reason[:500]
        else:
            meta.pop("loss_reason", None)
        if note:
            meta["outreach_outcome_note"] = note.strip()[:500]
        if target == "won":
            lead.status = "won"
        elif target == "not_interested":
            lead.status = "suppressed"
        else:
            lead.status = "skipped"
        _cancel_open_followups(meta, now_iso, reason=f"outcome_{target}")

        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead.id)).scalar_one_or_none()
        if seq is not None and seq.state in ("draft", "approved", "active", "paused"):
            seq.state = "stopped"
            seq.stop_reason = f"outcome_{target}"

        if target == "not_interested":
            # Add primary email (if any) to suppression list so we never email them again
            primary_c = next((c for c in (lead.contacts or []) if c.is_primary), None)
            if primary_c and primary_c.email:
                val = primary_c.email.strip().lower()
                if db.execute(select(SuppressionEntry.id).where(SuppressionEntry.value == val)).first() is None:
                    db.add(SuppressionEntry(value=val, entry_type="email", reason="not_interested", notes=note or "Marked not interested in Phase 8"))
    elif target == "replied":
        meta.pop("outreach_outcome", None)
        meta.pop("loss_reason", None)
        meta["outreach_stage"] = "replied"
        lead.status = "replied"
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead.id)).scalar_one_or_none()
        if seq is not None and seq.state in ("draft", "approved", "active", "paused"):
            seq.state = "replied"
            seq.stop_reason = "manual_reply_logged"
    elif target in ("interested", "meeting", "proposal"):
        meta.pop("outreach_outcome", None)
        meta.pop("loss_reason", None)
        meta["outreach_stage"] = target
    elif target == "bounced":
        lead.status = "bounced"
        _cancel_open_followups(meta, now_iso, reason="bounced")
    elif target == "sent":
        if (lead.status or "").lower() not in _PROTECTED_LEAD_STATUSES:
            lead.status = "sent"

    lead.metadata_json = meta
    detail = f"Outcome changed: {current} → {target} ({norm_channel})"
    if note and note.strip():
        detail += f" — {note.strip()[:200]}"
    if target == "lost":
        detail += f" — Lost reason: {clean_loss_reason[:200]}"
    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type="outcome_updated",
            campaign_id=lead.campaign_id,
            lead_id=lead.id,
            message_id=created_msg_id,
            detail=detail,
        )
    )

    next_action_reminder: dict[str, Any] | None = None
    if target in ("interested", "meeting", "proposal"):
        _cancel_pipeline_followups(meta, now_iso)
        lead.metadata_json = meta
        default_actions = {
            "interested": "Follow up with interested lead",
            "meeting": "Prepare for or follow up after meeting",
            "proposal": "Follow up on proposal",
        }
        action = (next_action or "").strip() or default_actions[target]
        action = action[:250]
        reminder_channel = (
            (next_action_channel or norm_channel or "email").strip().lower()
        )
        reminder = schedule_followup(
            db,
            lead,
            channel=reminder_channel,
            due_at=next_action_due_at,
            note=f"Pipeline next action: {action}",
        )
        next_action_reminder = reminder["followup"]
        meta = dict(lead.metadata_json or {})

    db.commit()

    return {
        "lead_id": lead.id,
        "previous_stage": current,
        "canonical_stage": target,
        "lead_status": lead.status,
        "allowed_next_outcomes": list(ALLOWED_OUTCOME_TRANSITIONS.get(target, ())),
        "reply_message_id": created_msg_id,
        "loss_reason": meta.get("loss_reason") if target == "lost" else None,
        "next_action_reminder": next_action_reminder,
    }


def schedule_followup(
    db: Session,
    lead: Lead,
    *,
    channel: str = "whatsapp",
    due_at: str | None = None,
    note: str = "",
    suggested_from_message_id: int | None = None,
) -> dict[str, Any]:
    """Schedule a manual follow-up with duplicate prevention and timezone-aware ISO storage."""
    norm_channel = (channel or "whatsapp").strip().lower()
    if norm_channel not in SUPPORTED_CHANNELS:
        raise ValueError(f"Unsupported follow-up channel: {channel!r}")

    now = _utcnow()
    if due_at:
        due_dt = _parse_iso_utc(due_at)
        if due_dt is None:
            raise ValueError("Invalid due_at timestamp; expected ISO-8601 date/time.")
    else:
        due_dt = _parse_iso_utc(suggest_next_followup_utc(now, lead.timezone)["due_at"])
        assert due_dt is not None

    meta = dict(lead.metadata_json or {})
    followups = [f for f in (meta.get("follow_ups") or []) if isinstance(f, dict)]

    # Prevent duplicate active follow-ups for same lead & channel within 12 hours
    for existing in followups:
        if (
            str(existing.get("status") or "scheduled") == "scheduled"
            and str(existing.get("channel") or "").lower() == norm_channel
        ):
            ex_dt = _parse_iso_utc(existing.get("due_at"))
            if ex_dt is not None and abs((ex_dt - due_dt).total_seconds()) <= 12 * 3600:
                return {
                    "created": False,
                    "duplicate_prevented": True,
                    "followup": _serialize_followup(existing, lead, now),
                }

    fu_id = f"fu_{uuid.uuid4().hex[:12]}"
    entry: dict[str, Any] = {
        "id": fu_id,
        "channel": norm_channel,
        "due_at": due_dt.isoformat(),
        "lead_timezone": _safe_tz(lead.timezone).key,
        "note": (note or f"Follow up via {norm_channel.title()}").strip()[:300],
        "status": "scheduled",
        "created_at": now.isoformat(),
        "completed_at": None,
        "cancelled_at": None,
        "suggested_from_message_id": suggested_from_message_id,
    }
    followups.append(entry)
    meta["follow_ups"] = followups
    lead.metadata_json = meta

    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type="followup_scheduled",
            campaign_id=lead.campaign_id,
            lead_id=lead.id,
            message_id=suggested_from_message_id,
            detail=f"Follow-up scheduled ({norm_channel}) for {due_dt.strftime('%Y-%m-%d %H:%M UTC')}: {entry['note']}",
        )
    )
    db.commit()

    return {
        "created": True,
        "duplicate_prevented": False,
        "followup": _serialize_followup(entry, lead, now),
    }


def update_followup(
    db: Session,
    lead: Lead,
    followup_id: str,
    *,
    action: str,  # complete | cancel | reschedule
    due_at: str | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Complete, cancel, or reschedule an existing follow-up."""
    act = (action or "").strip().lower()
    if act not in ("complete", "cancel", "reschedule"):
        raise ValueError(f"Unsupported follow-up action: {action!r}")

    now = _utcnow()
    meta = dict(lead.metadata_json or {})
    followups = [f for f in (meta.get("follow_ups") or []) if isinstance(f, dict)]
    target = next((f for f in followups if str(f.get("id")) == followup_id), None)
    if target is None:
        raise LookupError(f"Follow-up {followup_id} not found for lead {lead.id}.")

    if act == "complete":
        target["status"] = "completed"
        target["completed_at"] = now.isoformat()
        ev = "followup_completed"
        det = f"Completed {target.get('channel', 'outreach')} follow-up: {target.get('note', '')}"
    elif act == "cancel":
        target["status"] = "cancelled"
        target["cancelled_at"] = now.isoformat()
        ev = "followup_cancelled"
        det = f"Cancelled {target.get('channel', 'outreach')} follow-up: {target.get('note', '')}"
    else:
        new_dt = _parse_iso_utc(due_at)
        if new_dt is None:
            raise ValueError("Reschedule requires a valid ISO-8601 due_at timestamp.")
        target["status"] = "scheduled"
        target["due_at"] = new_dt.isoformat()
        if note is not None and note.strip():
            target["note"] = note.strip()[:300]
        ev = "followup_rescheduled"
        det = f"Rescheduled {target.get('channel', 'outreach')} follow-up to {new_dt.strftime('%Y-%m-%d %H:%M UTC')}"

    meta["follow_ups"] = followups
    lead.metadata_json = meta
    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type=ev,
            campaign_id=lead.campaign_id,
            lead_id=lead.id,
            detail=det[:350],
        )
    )
    db.commit()
    return {"followup": _serialize_followup(target, lead, now)}


def list_followups(
    db: Session,
    *,
    scope: str = "active",  # active | overdue | due_today | upcoming | completed | cancelled | all
    lead_id: int | None = None,
    limit: int = 40,
    offset: int = 0,
) -> dict[str, Any]:
    """List paginated follow-ups across leads with live overdue/due_today/upcoming counts."""
    now = _utcnow()
    stmt = select(Lead)
    if lead_id is not None:
        stmt = stmt.where(Lead.id == lead_id)
    leads = db.execute(stmt).scalars().all()

    counts = {"overdue": 0, "due_today": 0, "upcoming": 0, "completed": 0, "cancelled": 0, "active": 0}
    all_items: list[dict[str, Any]] = []
    for lead in leads:
        raw_fus = (lead.metadata_json or {}).get("follow_ups") or []
        if not isinstance(raw_fus, list):
            continue
        for fu in raw_fus:
            if not isinstance(fu, dict) or not fu.get("id"):
                continue
            item = _serialize_followup(fu, lead, now)
            bkt = item["bucket"]
            if bkt in counts:
                counts[bkt] += 1
            if item["status"] == "scheduled":
                counts["active"] += 1
            all_items.append(item)

    norm_scope = (scope or "active").strip().lower()
    if norm_scope == "active":
        filtered = [i for i in all_items if i["status"] == "scheduled"]
    elif norm_scope in ("overdue", "due_today", "upcoming", "completed", "cancelled"):
        filtered = [i for i in all_items if i["bucket"] == norm_scope]
    else:
        filtered = list(all_items)

    # Sort overdue first, then earliest due_at ascending
    filtered.sort(
        key=lambda x: (
            0 if x["bucket"] == "overdue" else (1 if x["bucket"] == "due_today" else (2 if x["bucket"] == "upcoming" else 3)),
            str(x.get("due_at") or "9999"),
        )
    )
    safe_limit = max(1, min(int(limit), 100))
    safe_offset = max(0, int(offset))
    page = filtered[safe_offset : safe_offset + safe_limit]

    return {
        "scope": norm_scope,
        "total": len(filtered),
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(page)) < len(filtered),
        "counts": counts,
        "items": page,
    }


def get_lead_timeline(
    db: Session,
    lead: Lead,
    *,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Build a unified chronological conversation & activity timeline for one lead."""
    now = _utcnow()
    messages = (
        db.execute(
            select(Message)
            .where(Message.lead_id == lead.id)
            .order_by(Message.id.desc())
        )
        .scalars()
        .all()
    )
    logs = (
        db.execute(
            select(SendLog)
            .where(SendLog.lead_id == lead.id)
            .order_by(SendLog.id.desc())
            .limit(120)
        )
        .scalars()
        .all()
    )

    events: list[dict[str, Any]] = []
    counts_by_channel: dict[str, int] = {}
    msg_ids_seen: set[int] = set()

    for m in messages:
        msg_ids_seen.add(m.id)
        ch = (m.channel or "email").lower()
        counts_by_channel[ch] = counts_by_channel.get(ch, 0) + 1
        ts = _as_utc(m.received_at or m.sent_at or m.scheduled_for or m.created_at) or now
        cstatus = _message_canonical_status(m)
        qr = m.quality_report_json or {}
        events.append(
            {
                "id": f"msg_{m.id}",
                "kind": "message",
                "message_id": m.id,
                "direction": m.direction,
                "channel": ch,
                "status": cstatus,
                "raw_status": m.status,
                "confirmation_source": qr.get("confirmation_source"),
                "delivery_confirmed": bool(qr.get("delivery_confirmed")),
                "title": m.subject or f"{ch.title()} {'reply' if m.direction == 'in' else 'message'}",
                "body": m.body,
                "error_message": m.error_message,
                "timestamp": ts.isoformat(),
            }
        )

    raw_fus = (lead.metadata_json or {}).get("follow_ups") or []
    serialized_fus: list[dict[str, Any]] = []
    for fu in raw_fus if isinstance(raw_fus, list) else []:
        if not isinstance(fu, dict) or not fu.get("id"):
            continue
        sfu = _serialize_followup(fu, lead, now)
        serialized_fus.append(sfu)
        ts = _parse_iso_utc(sfu.get("completed_at") or sfu.get("cancelled_at") or sfu.get("due_at")) or now
        events.append(
            {
                "id": f"fu_{sfu['id']}",
                "kind": "followup",
                "followup_id": sfu["id"],
                "direction": "internal",
                "channel": sfu["channel"],
                "status": sfu["bucket"],
                "raw_status": sfu["status"],
                "title": f"Follow-up ({sfu['channel'].title()}) · {sfu['due_local_label']}",
                "body": sfu["note"],
                "error_message": None,
                "timestamp": ts.isoformat(),
            }
        )

    _RELEVANT_LOG_EVENTS = {
        "email_open",
        "audit_view",
        "outcome_updated",
        "bounce",
        "whatsapp_sent",
        "instagram_sent",
        "facebook_sent",
        "manual_sent",
        "followup_scheduled",
        "followup_completed",
        "followup_rescheduled",
        "followup_cancelled",
    }
    for lg in logs:
        if lg.event_type not in _RELEVANT_LOG_EVENTS:
            continue
        # Avoid double-showing a manual send event right beside its Message row
        if lg.message_id in msg_ids_seen and lg.event_type in ("whatsapp_sent", "instagram_sent", "facebook_sent", "manual_sent"):
            continue
        ts = _as_utc(lg.created_at) or now
        events.append(
            {
                "id": f"log_{lg.id}",
                "kind": "event",
                "direction": "system",
                "channel": "system",
                "status": lg.event_type,
                "raw_status": lg.event_type,
                "title": lg.event_type.replace("_", " ").title(),
                "body": lg.detail or "",
                "error_message": None,
                "timestamp": ts.isoformat(),
            }
        )

    events.sort(key=lambda e: str(e.get("timestamp") or ""), reverse=True)
    safe_limit = max(1, min(int(limit), 100))
    safe_offset = max(0, int(offset))
    page = events[safe_offset : safe_offset + safe_limit]

    canonical_stage = _canonical_stage_for_lead(lead, messages)
    open_fus = [f for f in serialized_fus if f["status"] == "scheduled"]
    open_fus.sort(key=lambda x: str(x.get("due_at") or "9999"))

    return {
        "lead_id": lead.id,
        "business_name": lead.business_name,
        "timezone": _safe_tz(lead.timezone).key,
        "canonical_stage": canonical_stage,
        "lead_status": lead.status,
        "loss_reason": (lead.metadata_json or {}).get("loss_reason"),
        "outreach_outcome_note": (lead.metadata_json or {}).get("outreach_outcome_note"),
        "allowed_next_outcomes": list(ALLOWED_OUTCOME_TRANSITIONS.get(canonical_stage, ())),
        "suggested_followup": suggest_next_followup_utc(now, lead.timezone),
        "open_followups_count": len(open_fus),
        "followups": serialized_fus,
        "counts_by_channel": counts_by_channel,
        "total": len(events),
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(page)) < len(events),
        "items": page,
    }
