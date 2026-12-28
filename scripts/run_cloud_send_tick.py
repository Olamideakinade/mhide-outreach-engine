"""Standalone 24/7 cloud email sender & inbox poller for GitHub Actions.

Render Free web services block outbound SMTP ports (25/465/587). GitHub Actions
Ubuntu runners allow outbound Gmail SMTP/IMAP, so running this script on a
10-minute cron keeps live email sending and reply polling working 24/7 even
when the user's PC is completely turned off.

Never prints credentials or secrets.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("cloud_send_tick")


def main() -> int:
    from app.adapters.gmail_smtp import GmailSMTPAdapter
    from app.config import get_settings
    from app.db import SessionLocal, init_db
    from app.services.autopilot import _recover_transient_failed_sends
    from app.services.inbox_monitor import poll_inbox_once
    from app.services.scheduler import get_runtime_setting, run_scheduler_tick

    cfg = get_settings()
    if cfg.is_sqlite:
        logger.error("DATABASE_URL is SQLite — refusing to run cloud send tick without shared Postgres.")
        return 1

    mailer = GmailSMTPAdapter(settings=cfg)
    if not mailer.is_configured:
        logger.warning("Gmail SMTP credentials not configured; skipping cloud send tick.")
        return 0

    init_db()
    now = datetime.now(timezone.utc)
    result: dict[str, object] = {
        "ran_at": now.isoformat(),
        "inbox_polled": False,
        "replies_matched": 0,
        "bounces_processed": 0,
        "recovered_transient": 0,
        "sent": 0,
        "failed": 0,
        "skipped_window": 0,
        "paused": False,
    }

    with SessionLocal() as db:
        # 1. Poll Gmail IMAP for replies / bounces / unsubscribes
        try:
            in_sum = poll_inbox_once(db, mailer=mailer, settings=cfg)
            result["inbox_polled"] = True
            result["replies_matched"] = in_sum.replies_matched
            result["bounces_processed"] = in_sum.bounces_processed
        except Exception as exc:
            logger.warning("Inbox poll failed: %s", exc)

        # 2. Recover messages that failed ONLY due to Render's outbound SMTP block (Errno 101)
        result["recovered_transient"] = _recover_transient_failed_sends(db)

        # 2b. Flush any standalone direct emails queued from Prospectra iOS Quick Send!
        direct_sent = 0
        direct_failed = 0
        try:
            from sqlalchemy import select
            from app.adapters.base import OutgoingEmail
            from app.models import Contact, Lead, Message, SendLog

            dry_run_direct = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
            queued_direct = (
                db.execute(
                    select(Message)
                    .where(
                        Message.sequence_id.is_(None),
                        Message.direction == "out",
                        Message.status == "approved",
                    )
                    .order_by(Message.id.asc())
                    .limit(10)
                )
                .scalars()
                .all()
            )
            for qmsg in queued_direct:
                contact = db.get(Contact, qmsg.contact_id) if qmsg.contact_id else None
                to_addr = (contact.email if contact else "") or ""
                if not to_addr and qmsg.error_message and qmsg.error_message.startswith("to:"):
                    to_addr = qmsg.error_message[3:].strip()
                if not to_addr or "@" not in to_addr:
                    qmsg.status = "failed"
                    qmsg.error_message = "Missing recipient email"
                    direct_failed += 1
                    continue
                res = mailer.send(
                    OutgoingEmail(
                        to_email=to_addr,
                        subject=qmsg.subject,
                        body=qmsg.body,
                        from_email=cfg.sender_email,
                        from_name=cfg.sender_name,
                    ),
                    dry_run=dry_run_direct,
                    socket_timeout=15.0,
                )
                if res.success:
                    qmsg.status = "sent"
                    qmsg.dry_run = bool(res.dry_run)
                    qmsg.rfc_message_id = res.rfc_message_id
                    qmsg.error_message = None
                    qmsg.sent_at = now
                    lead = db.get(Lead, qmsg.lead_id) if qmsg.lead_id else None
                    if lead is not None and lead.status not in ("replied", "won"):
                        lead.status = "sent"
                    db.add(
                        SendLog(
                            campaign_id=lead.campaign_id if lead else None,
                            lead_id=qmsg.lead_id,
                            message_id=qmsg.id,
                            log_date=now.strftime("%Y-%m-%d"),
                            event_type="quick_email_sent",
                            detail=f"Cloud-dispatched Prospectra email to {to_addr}",
                        )
                    )
                    direct_sent += 1
                else:
                    qmsg.status = "failed"
                    qmsg.error_message = res.error
                    direct_failed += 1
            if queued_direct:
                db.commit()
        except Exception as exc:
            logger.warning("Direct quick-send flush failed: %s", exc)
        result["direct_sent"] = direct_sent
        result["direct_failed"] = direct_failed

        # 3. Respect dashboard global_pause / dry_run / daily_cap / local send windows
        dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
        tick = run_scheduler_tick(
            db,
            mailer=mailer,
            now_utc=now,
            dry_run_override=dry_run,
            max_to_send_this_tick=2,
            settings=cfg,
        )
        result["dry_run"] = dry_run
        result["sent"] = tick.sent
        result["failed"] = tick.failed
        result["skipped_window"] = tick.skipped_window
        result["sent_today"] = tick.sent_today
        result["daily_cap"] = tick.daily_cap
        result["paused"] = tick.paused
        result["pause_reason"] = tick.pause_reason

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
