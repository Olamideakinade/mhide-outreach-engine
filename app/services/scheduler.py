"""Timezone-aware sending scheduler, daily warm-up ramp, atomic claims, and safety guards."""

from __future__ import annotations

import logging
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.adapters.base import MailerAdapter, OutgoingEmail
from app.adapters.gmail_smtp import GmailSMTPAdapter
from app.config import Settings, get_settings
from app.models import AppSetting, Campaign, Contact, Lead, Message, SendLog, Sequence
from app.services.copywriter import lint_draft
from app.services.normalization import is_suppressed

logger = logging.getLogger(__name__)


@dataclass
class SchedulerTickSummary:
    """Outcome of a single scheduler dispatch pass."""

    dry_run: bool
    paused: bool = False
    pause_reason: str | None = None
    sent_today: int = 0
    daily_cap: int = 15
    attempted: int = 0
    sent: int = 0
    failed: int = 0
    skipped_window: int = 0
    skipped_suppressed: int = 0
    skipped_lint: int = 0
    details: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def get_all_runtime_settings(db: Session) -> dict[str, Any]:
    """Fetch all runtime settings in 1 single SQL query (huge speedup over remote Postgres)."""
    rows = db.execute(select(AppSetting.key, AppSetting.value_json)).all()
    return {str(k): v for k, v in rows}


def get_runtime_setting(db: Session, key: str, default: Any = None) -> Any:
    row = db.get(AppSetting, key)
    return default if row is None else row.value_json


def set_runtime_setting(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value_json=value))
    else:
        row.value_json = value
    db.commit()


def is_in_local_send_window(
    now_utc: datetime,
    tz_name: str,
    *,
    allowed_weekdays: list[int] | None = None,
    settings: Settings | None = None,
) -> bool:
    """Check whether now_utc falls inside the lead's local morning send window."""
    cfg = settings or get_settings()
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")

    local_now = now_utc.astimezone(tz)
    weekdays = allowed_weekdays if allowed_weekdays is not None else [0, 1, 2, 3, 4]
    if local_now.weekday() not in weekdays:
        return False

    current_minutes = local_now.hour * 60 + local_now.minute
    start_minutes = cfg.send_window_start_hour * 60 + cfg.send_window_start_minute
    end_minutes = cfg.send_window_end_hour * 60 + cfg.send_window_end_minute
    return start_minutes <= current_minutes < end_minutes


def next_window_start_utc(
    base_utc: datetime,
    tz_name: str,
    *,
    min_days_ahead: int = 0,
    allowed_weekdays: list[int] | None = None,
    settings: Settings | None = None,
) -> datetime:
    """Compute next valid UTC timestamp inside the lead's morning send window."""
    cfg = settings or get_settings()
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = ZoneInfo("UTC")

    weekdays = allowed_weekdays if allowed_weekdays is not None else [0, 1, 2, 3, 4]
    local_target = (base_utc + timedelta(days=min_days_ahead)).astimezone(tz)
    local_candidate = local_target.replace(
        hour=cfg.send_window_start_hour,
        minute=cfg.send_window_start_minute,
        second=0,
        microsecond=0,
    )
    if min_days_ahead == 0 and local_candidate <= base_utc.astimezone(tz):
        local_candidate += timedelta(days=1)

    for _ in range(10):
        if local_candidate.weekday() in weekdays:
            break
        local_candidate += timedelta(days=1)

    # Small random jitter (0-45 mins) inside the window so sends look naturally paced
    jitter_minutes = random.randint(0, 45)
    return (local_candidate + timedelta(minutes=jitter_minutes)).astimezone(timezone.utc)


def count_sent_today(db: Session, *, now_utc: datetime | None = None) -> int:
    """Count outbound messages already sent/claimed today (UTC day)."""
    now = now_utc or datetime.now(timezone.utc)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    count = db.execute(
        select(func.count(Message.id)).where(
            Message.direction == "out",
            Message.status.in_(("sent", "sending")),
            Message.sent_at >= day_start,
            Message.sent_at < day_end,
        )
    ).scalar()
    return int(count or 0)


def _get_effective_global_cap(db: Session, cfg: Settings) -> int:
    from app.services.mailboxes import extras_capacity, primary_daily_cap

    return primary_daily_cap(db, cfg) + extras_capacity(db, cfg)


def _get_thread_headers(db: Session, sequence_id: int) -> tuple[str | None, str | None]:
    """Return (in_reply_to, references) from earlier sent messages in this sequence."""
    prev_msgs = (
        db.execute(
            select(Message)
            .where(
                Message.sequence_id == sequence_id,
                Message.direction == "out",
                Message.status == "sent",
                Message.rfc_message_id.is_not(None),
            )
            .order_by(Message.step.asc(), Message.id.asc())
        )
        .scalars()
        .all()
    )
    if not prev_msgs:
        return None, None
    ids = [m.rfc_message_id for m in prev_msgs if m.rfc_message_id]
    return ids[-1], " ".join(ids)


def _get_preferred_mailbox(db: Session, sequence_id: int, default_email: str) -> str | None:
    """Keep follow-ups on the same mailbox that sent Step 1."""
    first = (
        db.execute(
            select(Message)
            .where(
                Message.sequence_id == sequence_id,
                Message.direction == "out",
                Message.status == "sent",
            )
            .order_by(Message.step.asc(), Message.id.asc())
            .limit(1)
        )
        .scalars()
        .first()
    )
    if first is None:
        return None
    qr = first.quality_report_json
    if isinstance(qr, dict) and qr.get("sender_mailbox"):
        return str(qr["sender_mailbox"]).strip().lower()
    return default_email.strip().lower() or None


def _atomic_claim_message(db: Session, message_id: int, now_utc: datetime) -> bool:
    """Atomically claim an approved message for sending (prevents double-sends)."""
    result = db.execute(
        update(Message)
        .where(Message.id == message_id, Message.status == "approved")
        .values(status="sending", sent_at=now_utc)
    )
    db.commit()
    return (result.rowcount or 0) == 1


def recover_stale_sending_claims(
    db: Session,
    *,
    now_utc: datetime | None = None,
    stale_after_minutes: int = 10,
) -> int:
    """Reset messages stuck in 'sending' (e.g. after a crash/restart) back to 'approved'."""
    now = now_utc or datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=stale_after_minutes)
    stuck = (
        db.execute(
            select(Message).where(
                Message.direction == "out",
                Message.status == "sending",
                Message.sent_at.is_not(None),
            )
        )
        .scalars()
        .all()
    )
    recovered = 0
    for msg in stuck:
        claimed_at = msg.sent_at
        if claimed_at is None:
            continue
        if claimed_at.tzinfo is None:
            claimed_at = claimed_at.replace(tzinfo=timezone.utc)
        if claimed_at <= cutoff:
            msg.status = "approved"
            msg.sent_at = None
            recovered += 1
    if recovered:
        db.add(
            SendLog(
                log_date=now.strftime("%Y-%m-%d"),
                event_type="recovery",
                detail=f"Recovered {recovered} message(s) stuck in 'sending' state.",
            )
        )
        db.commit()
    return recovered


def run_scheduler_tick(
    db: Session,
    *,
    mailer: MailerAdapter | None = None,
    now_utc: datetime | None = None,
    dry_run_override: bool | None = None,
    ignore_time_window: bool = False,
    max_to_send_this_tick: int = 1,
    settings: Settings | None = None,
) -> SchedulerTickSummary:
    """Evaluate safety guards, pick due follow-ups first, claim atomically, and send."""
    cfg = settings or get_settings()
    now = now_utc or datetime.now(timezone.utc)
    recover_stale_sending_claims(db, now_utc=now)
    dry_run = (
        bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
        if dry_run_override is None
        else dry_run_override
    )
    daily_cap = _get_effective_global_cap(db, cfg)
    sent_today = count_sent_today(db, now_utc=now)

    summary = SchedulerTickSummary(
        dry_run=dry_run,
        sent_today=sent_today,
        daily_cap=daily_cap,
    )

    from app.services.mailboxes import MailboxRouter, build_mailer, has_enabled_extras

    if bool(get_runtime_setting(db, "global_pause", False)):
        summary.paused = True
        summary.pause_reason = "global_pause_enabled"
        return summary

    cb_tripped = bool(get_runtime_setting(db, "circuit_breaker_tripped", False))
    if cb_tripped:
        if has_enabled_extras(db):
            # Allow a clean backup mailbox to keep working while the burned mailbox rests.
            probe_router = mailer if mailer is not None else MailboxRouter(db, cfg, now=now)
            if not getattr(probe_router, "has_capacity", lambda: False)():
                summary.paused = True
                summary.pause_reason = str(
                    get_runtime_setting(db, "circuit_breaker_reason", "bounce_circuit_breaker")
                )
                return summary
            active_mailer = probe_router
        else:
            summary.paused = True
            summary.pause_reason = str(
                get_runtime_setting(db, "circuit_breaker_reason", "bounce_circuit_breaker")
            )
            return summary
    else:
        active_mailer = mailer or build_mailer(db, cfg)

    if hasattr(active_mailer, "remaining_capacity"):
        remaining = int(active_mailer.remaining_capacity())
    else:
        remaining = daily_cap - sent_today
    if remaining <= 0:
        summary.paused = True
        summary.pause_reason = f"daily_cap_reached ({sent_today}/{daily_cap})"
        return summary

    # Candidate sequences: active follow-ups (including hot-open escalated follow-ups) FIRST,
    # then highest reply-likelihood leads (direct owner/personal inboxes, owner-operated niches,
    # broken/no-website/marketplace-trapped pain, and 4.0★+ review businesses ahead of front-desk gatekeepers!).
    candidates = (
        db.execute(
            select(Sequence)
            .join(Campaign, Sequence.campaign_id == Campaign.id)
            .join(Lead, Sequence.lead_id == Lead.id)
            .where(
                Sequence.state.in_(("active", "approved")),
                # Active follow-up sequences preserved during campaign cleanup must still finish their steps!
                (Campaign.status == "active") | (Sequence.state == "active"),
            )
            .order_by(
                # step > 1 (follow-ups) before step == 1
                (Sequence.current_step == 1).asc(),
                # Highest score (includes +10/+15 Google review revenue boost) first!
                Lead.need_score.desc().nulls_last(),
                Sequence.next_send_at.asc().nulls_first(),
                Sequence.id.asc(),
            )
            .limit(80)
        )
        .scalars()
        .all()
    )

    _OWNER_FAST_REPLY_NICHES = {
        "roofer_contractor",
        "salon_spa",
        "med_spa",
        "interior_design",
        "gym_fitness",
        "plumber",
        "hvac",
        "auto_detailing",
        "wedding_events",
        "photography_studio",
        "landscaping",
        "boutique_hotel",
    }
    _GATEKEEPER_PREFIXES = (
        "reception",
        "frontdesk",
        "concierge",
        "checkin",
        "appointments",
        "patients",
        "billing",
        "accounts",
        "admin",
        "office",
    )

    _LOW_REPLY_GATEKEEPER_NICHES = {
        "law_firm",
        "accountant",
        "clinic",
        "dentist",
        "real_estate",
    }

    def _reply_priority_key(seq_item: Sequence) -> tuple[int, float, int]:
        is_step1 = 1 if seq_item.current_step == 1 else 0
        ld = seq_item.lead
        ct = db.get(Contact, seq_item.contact_id)
        score = float(ld.need_score or 0)
        if ld.niche_key in _OWNER_FAST_REPLY_NICHES:
            score += 20.0
        elif ld.niche_key in _LOW_REPLY_GATEKEEPER_NICHES:
            score -= 18.0
        opp = ((ld.opportunity_type or "") + " " + str((ld.metadata_json or {}).get("situation_code") or "")).upper()
        if any(k in opp for k in ("NO_WEBSITE", "SOCIAL_ONLY", "BROKEN", "SSL", "OFFLINE", "DEAD")):
            score += 16.0
        soc = (ld.social_url or "").lower()
        if any(m in soc for m in ("treatwell", "fresha", "booksy", "vagaro", "mindbody")):
            score += 18.0
        if ct is not None:
            local = (ct.local_part or ct.email.split("@", 1)[0]).lower()
            if ct.contact_type == "personal" or any(
                k in local for k in ("owner", "founder", "director", "studio", "manager")
            ):
                score += 18.0
            elif local.startswith(_GATEKEEPER_PREFIXES):
                score -= 22.0
        return (is_step1, -score, int(seq_item.id))

    candidates.sort(key=_reply_priority_key)

    tick_limit = min(remaining, max(1, max_to_send_this_tick))
    for seq in candidates:
        if summary.sent >= tick_limit:
            break

        if seq.next_send_at is not None:
            due_at = seq.next_send_at
            if due_at.tzinfo is None:
                due_at = due_at.replace(tzinfo=timezone.utc)
            if due_at > now:
                continue

        campaign = seq.campaign
        lead = seq.lead
        contact = db.get(Contact, seq.contact_id)
        if contact is None:
            seq.state = "stopped"
            seq.stop_reason = "missing_contact"
            db.commit()
            continue

        # Never send to suppressed email/domain or confirmed invalid/conflicting email statuses
        if is_suppressed(db, email=contact.email, domain=lead.root_domain):
            seq.state = "stopped"
            seq.stop_reason = "suppressed"
            lead.status = "suppressed"
            for m in seq.messages:
                if m.direction == "out" and m.status in ("draft", "approved"):
                    m.status = "discarded"
            db.commit()
            summary.skipped_suppressed += 1
            continue

        # Deliverability shield: never auto-send to bounced/invalid contacts, dead MX,
        # or unconfirmed/risky mailbox guesses before SMTP.
        if (
            (contact.verification_status or "").lower() in ("bounced", "invalid")
            or contact.mx_valid is False
            or (contact.email_status or "").upper() in (
                "DOMAIN_NOT_FOUND",
                "INVALID_SYNTAX",
                "CONFLICTING_EMAIL",
                "MX_AVAILABLE_UNCONFIRMED_MAILBOX",
            )
        ):
            block_tag = (
                contact.verification_status
                if (contact.verification_status or "").lower() in ("bounced", "invalid")
                else ("mx_invalid" if contact.mx_valid is False else (contact.email_status or "").lower())
            )
            seq.state = "stopped"
            seq.stop_reason = f"blocked_{block_tag}"
            for m in seq.messages:
                if m.direction == "out" and m.status in ("draft", "approved"):
                    m.status = "discarded"
            db.commit()
            summary.skipped_suppressed += 1
            continue

        # Cross-lead duplicate email guard (prevents emailing two branches sharing info@same.com)
        if seq.current_step == 1 and contact.email:
            norm_addr = contact.email.strip().lower()
            already_sent_other = db.execute(
                select(Message.id)
                .join(Contact, Contact.id == Message.contact_id)
                .where(
                    func.lower(Contact.email) == norm_addr,
                    Message.lead_id != lead.id,
                    Message.direction == "out",
                    Message.status.in_(("sent", "sent_to_provider", "delivered", "bounced")),
                )
                .limit(1)
            ).scalar_one_or_none()
            if already_sent_other is not None:
                seq.state = "stopped"
                seq.stop_reason = "duplicate_recipient_email"
                for m in seq.messages:
                    if m.direction == "out" and m.status in ("draft", "approved"):
                        m.status = "discarded"
                db.add(
                    SendLog(
                        log_date=now.strftime("%Y-%m-%d"),
                        event_type="skipped_duplicate_email",
                        campaign_id=campaign.id,
                        lead_id=lead.id,
                        detail=f"Prevented duplicate send to {norm_addr} (already contacted on another lead/branch)",
                    )
                )
                db.commit()
                summary.skipped_suppressed += 1
                continue

        # Block non-SMB entities (directories, comparison portals, media, events, universities)
        # and obvious cross-country Search API mismatches before wasting daily email quota.
        if seq.current_step == 1:
            from app.services.data_quality import (
                detect_location_mismatch,
                detect_non_target_entity,
            )

            is_non_target, nt_reason = detect_non_target_entity(
                lead.business_name, lead.website_url, lead.root_domain
            )
            if is_non_target:
                seq.state = "stopped"
                seq.stop_reason = f"non_target:{nt_reason}"[:120]
                for m in seq.messages:
                    if m.direction == "out" and m.status in ("draft", "approved"):
                        m.status = "discarded"
                db.add(
                    SendLog(
                        log_date=now.strftime("%Y-%m-%d"),
                        event_type="skipped_non_target",
                        campaign_id=campaign.id,
                        lead_id=lead.id,
                        detail=f"Blocked non-SMB entity ({nt_reason}): {lead.business_name}",
                    )
                )
                db.commit()
                summary.skipped_suppressed += 1
                continue

            is_loc_bad, loc_reason = detect_location_mismatch(
                lead.business_name,
                lead.city,
                lead.country_code,
                website_url=lead.website_url,
                phone=lead.phone,
                email=contact.email,
            )
            if is_loc_bad:
                seq.state = "stopped"
                seq.stop_reason = f"location_mismatch:{loc_reason}"[:120]
                for m in seq.messages:
                    if m.direction == "out" and m.status in ("draft", "approved"):
                        m.status = "discarded"
                db.add(
                    SendLog(
                        log_date=now.strftime("%Y-%m-%d"),
                        event_type="skipped_location_mismatch",
                        campaign_id=campaign.id,
                        lead_id=lead.id,
                        detail=f"Blocked location mismatch ({loc_reason}): {lead.business_name} ({lead.city}, {lead.country_code})",
                    )
                )
                db.commit()
                summary.skipped_suppressed += 1
                continue

        # Respect lead's local morning window unless explicitly overridden for a manual test
        if not ignore_time_window and not is_in_local_send_window(
            now,
            lead.timezone,
            allowed_weekdays=campaign.send_weekdays_json,
            settings=cfg,
        ):
            summary.skipped_window += 1
            continue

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
            has_pending_or_failed = db.execute(
                select(Message.id)
                .where(
                    Message.sequence_id == seq.id,
                    Message.direction == "out",
                    Message.step == seq.current_step,
                    Message.status.in_(("failed", "sending", "draft")),
                )
                .limit(1)
            ).scalar_one_or_none()
            if has_pending_or_failed is None:
                seq.state = "completed"
                seq.next_send_at = None
                db.commit()
            continue

        # Final lint check right before send
        lint = lint_draft(msg.step, msg.subject, msg.body)
        if not lint.passed:
            summary.skipped_lint += 1
            summary.details.append(f"seq {seq.id} step {msg.step} blocked by lint: {lint.issues}")
            continue

        # Atomic DB claim prevents double-sends on restart or concurrent ticks
        if not _atomic_claim_message(db, msg.id, now):
            continue

        summary.attempted += 1
        in_reply_to, references = _get_thread_headers(db, seq.id)
        preferred_mb = _get_preferred_mailbox(db, seq.id, cfg.sender_email)
        html_body: str | None = None
        if bool(get_runtime_setting(db, "open_tracking_enabled", False)):
            from app.services.open_tracker import (
                build_open_pixel_url,
                build_tracked_html_body,
                should_attach_open_pixel,
            )

            track_mode = get_runtime_setting(db, "open_tracking_mode", "off")
            if should_attach_open_pixel(msg.id, track_mode):
                pixel_url = build_open_pixel_url(msg.id, settings=cfg)
                html_body = build_tracked_html_body(msg.body, pixel_url)

        payload = OutgoingEmail(
            to_email=contact.email,
            subject=msg.subject,
            body=msg.body,
            from_email=preferred_mb or cfg.sender_email,
            from_name=cfg.sender_name,
            in_reply_to=in_reply_to,
            references=references,
            html_body=html_body,
            preferred_mailbox=preferred_mb,
        )

        result = active_mailer.send(payload, dry_run=dry_run)
        if not result.success and (result.error or "").startswith("no_mailbox_available"):
            # Release claim cleanly — every mailbox is full/resting today, not a bad recipient.
            msg.status = "approved"
            msg.sent_at = None
            summary.paused = True
            summary.pause_reason = result.error
            db.commit()
            break
        if result.success:
            msg.status = "sent"
            msg.dry_run = result.dry_run
            msg.rfc_message_id = result.rfc_message_id
            msg.in_reply_to = in_reply_to
            msg.thread_ref = result.thread_ref
            msg.sent_at = now
            msg.error_message = None
            used_mailbox = (result.sender_mailbox or payload.from_email or cfg.sender_email).strip().lower()
            qr = dict(msg.quality_report_json or {})
            qr["sender_mailbox"] = used_mailbox
            msg.quality_report_json = qr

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
            delivery_state = "DRY_RUN" if result.dry_run else "SENT_TO_PROVIDER"
            db.add(
                SendLog(
                    log_date=now.strftime("%Y-%m-%d"),
                    event_type=event_type,
                    campaign_id=campaign.id,
                    lead_id=lead.id,
                    message_id=msg.id,
                    detail=f"step={msg.step} to={contact.email} from={used_mailbox} delivery_state={delivery_state}",
                )
            )
            summary.sent += 1
            summary.sent_today += 1
            summary.details.append(f"{event_type} seq={seq.id} step={msg.step} to={contact.email}")
            if not result.dry_run:
                from app.services.discovery import record_lead_tombstone

                record_lead_tombstone(db, lead, reason="already_emailed")
        else:
            msg.status = "failed"
            msg.error_message = result.error
            db.add(
                SendLog(
                    log_date=now.strftime("%Y-%m-%d"),
                    event_type="send_failed",
                    campaign_id=campaign.id,
                    lead_id=lead.id,
                    message_id=msg.id,
                    detail=result.error,
                )
            )
            summary.failed += 1
            summary.details.append(f"failed seq={seq.id} step={msg.step}: {result.error}")

        db.commit()
        if result.success and not result.dry_run:
            from app.services.telegram_notifier import format_sent_alert, send_telegram_alert

            send_telegram_alert(
                format_sent_alert(
                    business_name=lead.business_name,
                    city=lead.city,
                    to_email=contact.email,
                    step=msg.step,
                    sent_today=summary.sent_today,
                    daily_cap=daily_cap,
                ),
                db=db,
                settings=cfg,
            )

    return summary
