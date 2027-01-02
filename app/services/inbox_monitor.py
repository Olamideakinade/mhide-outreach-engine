"""Inbound reply, unsubscribe, and hard-bounce watcher with 5% bounce circuit breaker."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.base import IncomingEmail, MailerAdapter
from app.adapters.gmail_smtp import GmailSMTPAdapter
from app.config import Settings, get_settings
from app.models import Contact, Lead, Message, SendLog, Sequence, SuppressionEntry
from app.services.normalization import normalize_email
from app.services.scheduler import get_runtime_setting, set_runtime_setting
from app.services.telegram_notifier import format_reply_alert, send_telegram_alert

logger = logging.getLogger(__name__)

_EMAIL_EXTRACT_RE = re.compile(r"\b([a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24})\b")

_UNSUB_RE = re.compile(
    r"(^\s*no\b[\s.!,]*$|\bunsubscribe\b|\bremove me\b|\btake me off\b|"
    r"\bstop emailing\b|\bdon'?t contact\b|\bdo not contact\b|\bopt[- ]?out\b)",
    re.IGNORECASE | re.MULTILINE,
)
_OOO_RE = re.compile(
    r"\b(out of office|automatic reply|auto[- ]reply|on vacation|away from (?:the )?office|"
    r"annual leave|will respond when i return|automatische antwort|abwesenheitsnotiz|"
    r"r[eé]ponse automatique|respuesta autom[aá]tica|risposta automatica)\b",
    re.IGNORECASE,
)
_NOT_INTERESTED_RE = re.compile(
    r"\b(not interested|no thanks|no thank you|we'?re all set|already have a web|"
    r"don'?t need a website|not looking right now|no need to outsource|"
    r"handles all of that|we have a webmaster|we have someone|"
    r"no budget|nor any kind of budget|not in the budget|in[- ]house team)\b",
    re.IGNORECASE,
)
_POSITIVE_RE = re.compile(
    r"\b(interested|sounds good|send it over|love to see|would love|let'?s chat|"
    r"let'?s talk|yes please|sure thing|go ahead|happy to take a look|free to jump on a call)\b",
    re.IGNORECASE,
)
_QUESTION_RE = re.compile(
    r"(\?|how much|what'?s the cost|pricing|price|timeline|how long|examples|portfolio)",
    re.IGNORECASE,
)


@dataclass
class InboxPollSummary:
    """Metrics returned after processing inbound replies and bounces."""

    fetched: int = 0
    replies_matched: int = 0
    bounces_processed: int = 0
    unsubscribes_processed: int = 0
    duplicates_ignored: int = 0
    circuit_breaker_tripped: bool = False
    bounce_rate: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_reply_sentiment(body: str, subject: str = "") -> str:
    """Classify an inbound reply deterministically so urgent leads surface immediately."""
    # Strip quoted lines starting with '>' so we don't trigger on our own opt-out line!
    unquoted_lines = [
        line for line in (body or "").splitlines() if not line.lstrip().startswith(">")
    ]
    clean_body = "\n".join(unquoted_lines).strip()
    # Also stop before standard "On ... wrote:" reply quote header
    clean_body = re.split(r"\nOn .+ wrote:\s*$", clean_body, maxsplit=1)[0].strip()
    combined = f"{subject}\n{clean_body}".strip()

    if _OOO_RE.search(combined):
        return "ooo"
    if _UNSUB_RE.search(clean_body):
        return "unsubscribe"
    if _NOT_INTERESTED_RE.search(clean_body):
        return "not_interested"
    if _POSITIVE_RE.search(clean_body):
        return "positive"
    if _QUESTION_RE.search(clean_body):
        return "question"
    return "unknown"


def _add_suppression(db: Session, email_addr: str, *, reason: str, notes: str = "") -> None:
    clean = normalize_email(email_addr)
    if not clean:
        return
    exists = db.execute(
        select(SuppressionEntry.id).where(SuppressionEntry.value == clean).limit(1)
    ).scalar_one_or_none()
    if exists is None:
        db.add(
            SuppressionEntry(
                value=clean,
                entry_type="email",
                reason=reason,
                notes=notes[:300] if notes else None,
            )
        )


_SMTP_CODE_RE = re.compile(
    r"\b([45]\d{2}(?:\s+[45]\.\d+\.\d+)?)\s*([^\r\n]{0,140})",
    re.IGNORECASE,
)


def extract_bounce_reason(subject: str, body: str) -> str:
    """Extract a concise, human-readable SMTP DSN bounce reason so error_message is never NULL."""
    raw_body = (body or "").strip()
    m = _SMTP_CODE_RE.search(raw_body)
    if m:
        code = m.group(1).strip()
        detail = re.sub(r"\s+", " ", m.group(2)).strip(" .:-")
        return f"{code} {detail}".strip()[:240]
    low = f"{subject}\n{raw_body}".lower()
    if "address not found" in low or "does not exist" in low or "user unknown" in low:
        return "550 5.1.1 Address not found"
    if "domain" in low and ("not found" in low or "couldn't be found" in low or "nxdomain" in low):
        return "550 Domain not found"
    if "mailbox full" in low or "over quota" in low:
        return "552 Mailbox full / over quota"
    if "blocked" in low or "rejected" in low or "spam" in low or "policy" in low:
        return "550 Message rejected by recipient server policy"
    clean_subj = (subject or "").strip()
    return f"Delivery failure: {clean_subj[:180]}" if clean_subj else "Delivery failure (DSN received without status code)"


def _match_bounce_recipient(db: Session, body: str) -> tuple[Contact, Lead] | None:
    """Locate the contacted lead referenced inside a bounce DSN body."""
    candidates = {
        e.lower()
        for e in _EMAIL_EXTRACT_RE.findall(body or "")
        if "mailer-daemon" not in e.lower() and "postmaster" not in e.lower()
    }
    if not candidates:
        return None
    contact = db.execute(
        select(Contact).where(Contact.email.in_(candidates)).limit(1)
    ).scalar_one_or_none()
    if contact is None:
        # Fallback: match contacts that had stray spaces inside the email (e.g. "cordova@gmail. com")
        contact = db.execute(
            select(Contact)
            .where(func.replace(func.lower(Contact.email), " ", "").in_(candidates))
            .limit(1)
        ).scalar_one_or_none()
    if contact is None:
        return None
    lead = db.get(Lead, contact.lead_id)
    if lead is None:
        return None
    return contact, lead


def _match_reply_target(db: Session, incoming: IncomingEmail) -> tuple[Lead, Sequence | None, Contact | None] | None:
    """Match an inbound reply by RFC thread headers first, then by sender email."""
    header_ids: list[str] = []
    if incoming.in_reply_to:
        header_ids.append(incoming.in_reply_to.strip())
    if incoming.references:
        header_ids.extend(tok.strip() for tok in incoming.references.split() if tok.strip())

    if header_ids:
        orig_msg = db.execute(
            select(Message).where(Message.rfc_message_id.in_(header_ids)).limit(1)
        ).scalar_one_or_none()
        if orig_msg is not None:
            lead = db.get(Lead, orig_msg.lead_id)
            seq = db.get(Sequence, orig_msg.sequence_id) if orig_msg.sequence_id else None
            contact = db.get(Contact, orig_msg.contact_id) if orig_msg.contact_id else None
            if lead is not None:
                return lead, seq, contact

    sender = normalize_email(incoming.from_email)
    if sender:
        contact = db.execute(
            select(Contact).where(Contact.email == sender).limit(1)
        ).scalar_one_or_none()
        if contact is not None:
            lead = db.get(Lead, contact.lead_id)
            if lead is not None:
                seq = db.execute(
                    select(Sequence).where(Sequence.lead_id == lead.id).limit(1)
                ).scalar_one_or_none()
                return lead, seq, contact
    return None


def _cancel_pending_outbound(db: Session, seq: Sequence | None, *, new_state: str, reason: str) -> None:
    if seq is None:
        return
    seq.state = new_state
    seq.stop_reason = reason
    seq.next_send_at = None
    for m in seq.messages:
        if m.direction == "out" and m.status in ("draft", "approved"):
            m.status = "discarded"


def reclassify_unknown_reply(db: Session, message: Message) -> dict[str, Any]:
    """Recheck one ambiguous inbox reply without sending; preserve opt-out safety actions."""
    if message.direction != "in" or message.status != "received":
        raise ValueError("Only received inbound replies can be reclassified.")
    if (message.sentiment or "unknown").lower() != "unknown":
        raise ValueError("Only replies with unknown sentiment can be reclassified.")

    sentiment = classify_reply_sentiment(message.body, message.subject)
    if sentiment == "unknown":
        return {
            "message_id": message.id,
            "sentiment": sentiment,
            "changed": False,
            "lead_status": None,
        }

    lead = db.get(Lead, message.lead_id)
    if lead is None:
        raise LookupError(f"Lead {message.lead_id} for inbox message {message.id} was not found.")
    contact = db.get(Contact, message.contact_id) if message.contact_id else None
    if contact is None:
        contact = db.execute(
            select(Contact)
            .where(Contact.lead_id == lead.id, Contact.is_primary.is_(True))
            .limit(1)
        ).scalar_one_or_none()
    seq = db.execute(
        select(Sequence).where(Sequence.lead_id == lead.id).limit(1)
    ).scalar_one_or_none()

    message.sentiment = sentiment
    now = datetime.now(timezone.utc)
    if sentiment == "unsubscribe":
        _cancel_pending_outbound(db, seq, new_state="stopped", reason="unsubscribe")
        lead.status = "suppressed"
        if contact:
            _add_suppression(db, contact.email, reason="unsubscribe", notes=message.body[:200])
    elif sentiment == "not_interested":
        _cancel_pending_outbound(db, seq, new_state="stopped", reason="not_interested")
        if lead.status not in ("won", "lost", "suppressed"):
            lead.status = "replied"
        if contact:
            _add_suppression(db, contact.email, reason="not_interested", notes=message.body[:200])
    elif sentiment == "ooo":
        if seq is not None and seq.state in ("active", "replied"):
            seq.state = "paused"
            seq.stop_reason = "out_of_office"
            seq.next_send_at = None
    else:
        _cancel_pending_outbound(
            db, seq, new_state="replied", reason=f"replied:{sentiment}"
        )
        if lead.status not in ("won", "lost", "suppressed"):
            lead.status = "replied"

    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type="reply_reclassified",
            campaign_id=lead.campaign_id,
            lead_id=lead.id,
            message_id=message.id,
            detail=f"Reply sentiment rechecked: {sentiment}",
        )
    )
    db.commit()
    return {
        "message_id": message.id,
        "sentiment": sentiment,
        "changed": True,
        "lead_status": lead.status,
    }


def evaluate_bounce_circuit_breaker(
    db: Session,
    *,
    settings: Settings | None = None,
    window_days: int = 14,
) -> tuple[bool, float]:
    """Trip global pause if rolling real-send bounce rate exceeds configured threshold."""
    cfg = settings or get_settings()
    cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
    raw_reset = str(get_runtime_setting(db, "circuit_breaker_reset_at", "") or "").strip()
    if raw_reset:
        try:
            reset_dt = datetime.fromisoformat(raw_reset)
            if reset_dt.tzinfo is None:
                reset_dt = reset_dt.replace(tzinfo=timezone.utc)
            if reset_dt > cutoff:
                cutoff = reset_dt
        except ValueError:
            pass

    # Count UNIQUE recipient emails when known (falls back to msg:<id> when unattached)
    # so a double-send to the exact same email doesn't artificially double the bounce rate.
    sent_rows = db.execute(
        select(Message.id, Message.status, Contact.email)
        .outerjoin(Contact, Contact.id == Message.contact_id)
        .where(
            Message.direction == "out",
            Message.dry_run.is_(False),
            Message.status.in_(("sent", "bounced")),
            Message.sent_at >= cutoff,
        )
    ).all()
    unique_sent: set[str] = set()
    unique_bounced: set[str] = set()
    for mid, st, em in sent_rows:
        key = (em or "").strip().lower() or f"msg:{mid}"
        unique_sent.add(key)
        if st == "bounced":
            unique_bounced.add(key)

    total_sent = len(unique_sent)
    total_bounced = len(unique_bounced)

    if total_sent == 0:
        return False, 0.0

    rate = total_bounced / total_sent
    if total_sent >= cfg.bounce_min_sent_sample and rate > cfg.bounce_rate_pause_threshold:
        reason = (
            f"Bounce rate {rate:.1%} ({total_bounced}/{total_sent}) exceeded "
            f"{cfg.bounce_rate_pause_threshold:.1%} limit — sending auto-paused."
        )
        set_runtime_setting(db, "circuit_breaker_tripped", True)
        set_runtime_setting(db, "circuit_breaker_reason", reason)
        db.add(
            SendLog(
                log_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                event_type="circuit_breaker",
                detail=reason,
            )
        )
        db.commit()
        logger.error(reason)
        send_telegram_alert(
            f"⚠️ <b>BOUNCE CIRCUIT BREAKER TRIPPED</b>\n{reason}\nCheck Settings & Safety on {cfg.public_base_url}",
            db=db,
            settings=cfg,
        )
        return True, rate

    return False, rate


def process_inbound_messages(
    db: Session,
    messages: list[IncomingEmail],
    *,
    settings: Settings | None = None,
) -> InboxPollSummary:
    """Apply reply stops, unsubscribes, hard bounces, and circuit breaker checks."""
    summary = InboxPollSummary(fetched=len(messages))
    now = datetime.now(timezone.utc)

    for incoming in messages:
        # Deduplicate already-ingested inbound emails by RFC Message-ID
        if incoming.rfc_message_id:
            dup = db.execute(
                select(Message.id)
                .where(Message.rfc_message_id == incoming.rfc_message_id)
                .limit(1)
            ).scalar_one_or_none()
            if dup is not None:
                summary.duplicates_ignored += 1
                continue

        if incoming.is_bounce:
            # Ignore temporary delay warnings ("Delivery incomplete" / "will retry") so only real bounces stop a lead
            subj_low = (incoming.subject or "").lower()
            body_low = (incoming.body or "").lower()
            if "delay" in subj_low or "delivery incomplete" in body_low or "will retry" in body_low:
                summary.duplicates_ignored += 1
                continue
            match = _match_bounce_recipient(db, incoming.body)
            if match is None:
                continue
            contact, lead = match
            already_bounced = db.execute(
                select(Message.id)
                .where(
                    Message.lead_id == lead.id,
                    Message.direction == "in",
                    Message.status == "bounced",
                )
                .limit(1)
            ).scalar_one_or_none()
            if already_bounced is not None and contact.verification_status == "bounced":
                summary.duplicates_ignored += 1
                continue
            contact.verification_status = "bounced"
            lead.status = "bounced"
            seq = db.execute(
                select(Sequence).where(Sequence.lead_id == lead.id).limit(1)
            ).scalar_one_or_none()
            _cancel_pending_outbound(db, seq, new_state="stopped", reason="hard_bounce")
            # Mark most recent outbound message as bounced
            last_out = db.execute(
                select(Message)
                .where(
                    Message.lead_id == lead.id,
                    Message.direction == "out",
                    Message.status == "sent",
                )
                .order_by(Message.sent_at.desc().nulls_last(), Message.id.desc())
                .limit(1)
            ).scalar_one_or_none()
            # Always extract and persist the exact DSN bounce reason on BOTH outbound and inbound records
            bounce_reason = extract_bounce_reason(incoming.subject or "", incoming.body or "")
            if last_out is not None:
                last_out.status = "bounced"
                last_out.error_message = bounce_reason

            # Auto-propagate hard bounce across ALL duplicate/branch leads sharing this exact email
            # so a twin sent row never stays counted as 'sent' or consumes daily quota!
            bounced_addr = (contact.email or "").strip().lower()
            if bounced_addr:
                twin_contacts = (
                    db.execute(
                        select(Contact).where(
                            func.lower(Contact.email) == bounced_addr,
                            Contact.id != contact.id,
                        )
                    )
                    .scalars()
                    .all()
                )
                for tc in twin_contacts:
                    tc.verification_status = "bounced"
                    twin_lead = db.get(Lead, tc.lead_id)
                    if twin_lead is not None and twin_lead.status not in ("replied", "won"):
                        twin_lead.status = "bounced"
                    twin_seq = db.execute(
                        select(Sequence).where(Sequence.lead_id == tc.lead_id).limit(1)
                    ).scalar_one_or_none()
                    if twin_seq is not None:
                        _cancel_pending_outbound(db, twin_seq, new_state="stopped", reason="hard_bounce")
                    twin_outs = (
                        db.execute(
                            select(Message).where(
                                Message.contact_id == tc.id,
                                Message.direction == "out",
                                Message.status.in_(("sent", "sending")),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    for tm in twin_outs:
                        tm.status = "bounced"
                        tm.error_message = f"{bounce_reason} (bounced address {bounced_addr})"
                # Also catch any standalone Quick Send rows matching error_message='to:<addr>'
                orphan_outs = (
                    db.execute(
                        select(Message).where(
                            Message.sequence_id.is_(None),
                            Message.direction == "out",
                            Message.status.in_(("sent", "sending", "approved")),
                            func.lower(Message.error_message) == f"to:{bounced_addr}",
                        )
                    )
                    .scalars()
                    .all()
                )
                for om in orphan_outs:
                    om.status = "bounced"
                    om.error_message = f"{bounce_reason} (bounced address {bounced_addr})"

            _add_suppression(db, contact.email, reason="hard_bounce", notes=bounce_reason)
            db.add(
                Message(
                    sequence_id=seq.id if seq else None,
                    lead_id=lead.id,
                    contact_id=contact.id,
                    direction="in",
                    step=seq.current_step if seq else 0,
                    subject=incoming.subject[:300] or "Delivery failure",
                    body=incoming.body[:4000],
                    rfc_message_id=incoming.rfc_message_id,
                    in_reply_to=incoming.in_reply_to,
                    status="bounced",
                    error_message=bounce_reason,
                    received_at=incoming.received_at or now,
                )
            )
            db.add(
                SendLog(
                    log_date=now.strftime("%Y-%m-%d"),
                    event_type="hard_bounce",
                    lead_id=lead.id,
                    detail=f"bounced={contact.email} reason={bounce_reason}",
                )
            )
            summary.bounces_processed += 1
            db.commit()
            continue

        target = _match_reply_target(db, incoming)
        if target is None:
            continue

        lead, seq, contact = target
        sentiment = classify_reply_sentiment(incoming.body, incoming.subject)
        db.add(
            Message(
                sequence_id=seq.id if seq else None,
                lead_id=lead.id,
                contact_id=contact.id if contact else None,
                direction="in",
                step=seq.current_step if seq else 0,
                subject=incoming.subject[:300] or "(no subject)",
                body=incoming.body[:4000],
                rfc_message_id=incoming.rfc_message_id,
                in_reply_to=incoming.in_reply_to,
                thread_ref=incoming.references,
                status="received",
                sentiment=sentiment,
                received_at=incoming.received_at or now,
            )
        )

        if sentiment == "unsubscribe":
            _cancel_pending_outbound(db, seq, new_state="stopped", reason="unsubscribe")
            lead.status = "suppressed"
            if contact:
                _add_suppression(db, contact.email, reason="unsubscribe", notes=incoming.body[:200])
            summary.unsubscribes_processed += 1
        elif sentiment == "not_interested":
            _cancel_pending_outbound(db, seq, new_state="stopped", reason="not_interested")
            lead.status = "replied"
            if contact:
                _add_suppression(db, contact.email, reason="not_interested", notes=incoming.body[:200])
        elif sentiment == "ooo":
            # Keep sequence paused gently rather than marking a hard stop
            if seq is not None and seq.state == "active":
                seq.state = "paused"
                seq.stop_reason = "out_of_office"
        else:
            # Real human reply — stop follow-ups immediately so the user replies personally!
            _cancel_pending_outbound(db, seq, new_state="replied", reason=f"replied:{sentiment}")
            lead.status = "replied"

        db.add(
            SendLog(
                log_date=now.strftime("%Y-%m-%d"),
                event_type="reply",
                lead_id=lead.id,
                detail=f"sentiment={sentiment} from={incoming.from_email}",
            )
        )
        summary.replies_matched += 1
        db.commit()
        if sentiment in ("positive", "question", "unknown", "not_interested"):
            cfg = settings or get_settings()
            send_telegram_alert(
                format_reply_alert(
                    business_name=lead.business_name,
                    from_email=incoming.from_email,
                    sentiment=sentiment,
                    subject=incoming.subject or "(no subject)",
                    snippet=incoming.body or "",
                    dashboard_url=cfg.public_base_url,
                ),
                db=db,
                settings=cfg,
            )

    tripped, rate = evaluate_bounce_circuit_breaker(db, settings=settings)
    summary.circuit_breaker_tripped = tripped
    summary.bounce_rate = round(rate, 4)
    return summary


def poll_inbox_once(
    db: Session,
    *,
    mailer: MailerAdapter | None = None,
    since_hours: int = 72,
    settings: Settings | None = None,
) -> InboxPollSummary:
    """Poll the configured mailbox once and process new replies/bounces."""
    cfg = settings or get_settings()
    if mailer is not None:
        active_mailer = mailer
    else:
        from app.services.mailboxes import build_mailer

        active_mailer = build_mailer(db, cfg)
    since = datetime.now(timezone.utc) - timedelta(hours=since_hours)
    inbound = active_mailer.fetch_recent_inbound(since=since)
    return process_inbound_messages(db, inbound, settings=cfg)
