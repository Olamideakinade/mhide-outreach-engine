"""Recoverable database backup, campaign archiving, and safe operational reset."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import (
    AppSetting,
    ArchiveSnapshot,
    Campaign,
    Contact,
    Lead,
    Message,
    SendLog,
    Sequence,
    SuppressionEntry,
    WebsiteAudit,
)
from app.services.scheduler import set_runtime_setting

logger = logging.getLogger(__name__)

BACKUP_DIR = Path("data/backups")


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _export_fast_bulk(db: Session) -> dict[str, Any]:
    """Export full recoverable non-secret snapshot in ~8 bulk SQL queries (no N+1 lazy loads)."""
    campaigns = db.execute(select(Campaign).order_by(Campaign.id.asc())).scalars().all()
    leads = db.execute(select(Lead).order_by(Lead.id.asc())).scalars().all()
    audits = db.execute(select(WebsiteAudit).order_by(WebsiteAudit.id.asc())).scalars().all()
    contacts = db.execute(select(Contact).order_by(Contact.id.asc())).scalars().all()
    sequences = db.execute(select(Sequence).order_by(Sequence.id.asc())).scalars().all()
    messages = db.execute(select(Message).order_by(Message.id.asc())).scalars().all()
    suppressions = db.execute(select(SuppressionEntry).order_by(SuppressionEntry.id.asc())).scalars().all()
    send_logs = db.execute(select(SendLog).order_by(SendLog.id.asc())).scalars().all()

    return {
        "schema_version": 2,
        "archived_at": datetime.now(timezone.utc).isoformat(),
        "campaigns": [
            {
                "id": c.id,
                "name": c.name,
                "country_code": c.country_code,
                "city": c.city,
                "city_preset_key": c.city_preset_key,
                "timezone": c.timezone,
                "niche_key": c.niche_key,
                "sources_json": c.sources_json,
                "daily_cap": c.daily_cap,
                "review_mode": c.review_mode,
                "status": c.status,
                "last_scan_at": _iso(c.last_scan_at),
            }
            for c in campaigns
        ],
        "leads": [
            {
                "id": l.id,
                "campaign_id": l.campaign_id,
                "business_name": l.business_name,
                "normalized_name": l.normalized_name,
                "niche_key": l.niche_key,
                "city": l.city,
                "country_code": l.country_code,
                "timezone": l.timezone,
                "phone": l.phone,
                "website_url": l.website_url,
                "root_domain": l.root_domain,
                "social_url": l.social_url,
                "source": l.source,
                "source_ref": l.source_ref,
                "status": l.status,
                "need_score": l.need_score,
                "need_bucket": l.need_bucket,
                "identity_status": l.identity_status,
                "qualification_label": l.qualification_label,
                "metadata_json": l.metadata_json,
            }
            for l in leads
        ],
        "website_audits": [
            {
                "lead_id": a.lead_id,
                "final_url": a.final_url,
                "http_status": a.http_status,
                "reachable": a.reachable,
                "is_parked_or_dead": a.is_parked_or_dead,
                "need_score": a.need_score,
                "website_status": a.website_status,
                "reasons_json": a.reasons_json,
            }
            for a in audits
        ],
        "contacts": [
            {
                "lead_id": c.lead_id,
                "email": c.email,
                "source": c.source,
                "contact_type": c.contact_type,
                "mx_valid": c.mx_valid,
                "verification_status": c.verification_status,
                "email_status": c.email_status,
                "is_primary": c.is_primary,
            }
            for c in contacts
        ],
        "sequences": [
            {
                "id": s.id,
                "lead_id": s.lead_id,
                "campaign_id": s.campaign_id,
                "contact_id": s.contact_id,
                "current_step": s.current_step,
                "state": s.state,
                "stop_reason": s.stop_reason,
            }
            for s in sequences
        ],
        "messages": [
            {
                "id": m.id,
                "sequence_id": m.sequence_id,
                "lead_id": m.lead_id,
                "direction": m.direction,
                "step": m.step,
                "subject": m.subject,
                "body": m.body,
                "status": m.status,
                "sentiment": m.sentiment,
                "dry_run": m.dry_run,
                "sent_at": _iso(m.sent_at),
                "received_at": _iso(m.received_at),
            }
            for m in messages
        ],
        "suppression_list": [
            {
                "value": s.value,
                "entry_type": s.entry_type,
                "reason": s.reason,
                "notes": s.notes,
            }
            for s in suppressions
        ],
        "send_logs": [
            {
                "log_date": sl.log_date,
                "event_type": sl.event_type,
                "campaign_id": sl.campaign_id,
                "lead_id": sl.lead_id,
                "message_id": sl.message_id,
                "detail": sl.detail,
                "created_at": _iso(sl.created_at),
            }
            for sl in send_logs
        ],
    }


def write_backup_file(payload: dict[str, Any], *, label: str = "pre_reset") -> Path:
    """Write a timestamped recoverable JSON backup file under data/backups/."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safe_label = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in label)[:40]
    path = BACKUP_DIR / f"{safe_label}_{ts}.json"
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return path


def archive_and_reset_campaigns(
    db: Session,
    *,
    reason: str = "rebuild_fresh_start",
    write_file: bool = True,
    pause_sending: bool = True,
    backup_dir: Path | None = None,
) -> dict[str, Any]:
    """Create a full recoverable archive, then clear stale active/queued campaigns while preserving ALL historical outreach.

    PRESERVED (never deleted):
      - Historical outreach records (leads/sequences/messages with sent, replied, won, or bounced history)
      - Email sending history & replies
      - Global suppression list & permanent tombstones
      - ArchiveSnapshot copy inside DB + JSON backup file on disk
      - All API keys, credentials, .env secrets, and application settings

    CLEARED:
      - Unapproved / draft / queued / stale active leads without sent outreach history
      - Stale website audits & unverified contacts on cleared operational leads
      - Campaigns with zero historical outreach records (archived campaigns with historical outreach are marked status='archived')
    """
    payload = _export_fast_bulk(db)

    backup_path_str: str | None = None
    if write_file:
        target_dir = backup_dir if backup_dir is not None else BACKUP_DIR
        target_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_path = target_dir / f"archive_before_reset_{ts}.json"
        out_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        backup_path_str = str(out_path)

    # Identify every lead that has real historical outreach that MUST be preserved forever
    historical_lead_ids: set[int] = set(
        db.execute(
            select(Lead.id).where(
                Lead.status.in_(("sent", "replied", "won", "bounced", "suppressed"))
            )
        ).scalars().all()
    )
    historical_lead_ids.update(
        db.execute(
            select(Message.lead_id)
            .where(Message.status.in_(("sent", "bounced", "received")))
            .distinct()
        ).scalars().all()
    )
    historical_lead_ids.update(
        db.execute(
            select(Sequence.lead_id).where(
                Sequence.state.in_(("replied", "completed"))
            )
        ).scalars().all()
    )

    all_leads = db.execute(select(Lead.id, Lead.campaign_id)).all()
    clear_lead_ids: list[int] = []
    campaigns_with_history: set[int] = set()
    for lid, cid in all_leads:
        if lid in historical_lead_ids:
            campaigns_with_history.add(int(cid))
        else:
            clear_lead_ids.append(int(lid))

    total_campaigns_before = len(payload.get("campaigns") or [])
    total_leads_before = len(payload.get("leads") or [])

    # Delete stale non-historical leads (cascading stale audits, unverified contacts, draft sequences)
    for start in range(0, len(clear_lead_ids), 250):
        chunk = clear_lead_ids[start : start + 250]
        db.execute(delete(Message).where(Message.lead_id.in_(chunk)))
        db.execute(delete(Sequence).where(Sequence.lead_id.in_(chunk)))
        db.execute(delete(Contact).where(Contact.lead_id.in_(chunk)))
        db.execute(delete(WebsiteAudit).where(WebsiteAudit.lead_id.in_(chunk)))
        db.execute(delete(Lead).where(Lead.id.in_(chunk)))

    # Archive campaigns that have historical outreach; delete empty stale campaigns
    campaigns_archived = 0
    campaigns_deleted = 0
    for camp in db.execute(select(Campaign)).scalars().all():
        if camp.id in campaigns_with_history:
            camp.status = "archived"
            camp.last_scan_at = None
            campaigns_archived += 1
        else:
            db.delete(camp)
            campaigns_deleted += 1

    # Also cancel any leftover non-sent draft/approved messages on archived historical sequences (bulk, no lazy loads)
    remaining_msgs = db.execute(select(Message)).scalars().all()
    sent_seq_ids = {m.sequence_id for m in remaining_msgs if m.sequence_id and m.status == "sent"}
    cancelled_pending_msgs = 0
    for m in remaining_msgs:
        if m.status in ("draft", "approved", "sending"):
            m.status = "discarded"
            cancelled_pending_msgs += 1
    for seq in db.execute(select(Sequence)).scalars().all():
        if seq.state in ("draft", "approved", "active"):
            if seq.id not in sent_seq_ids:
                seq.state = "stopped"
                seq.stop_reason = "archived_during_rebuild"
            else:
                seq.state = "paused"
                seq.next_send_at = None
                seq.stop_reason = "archived_during_rebuild"

    summary = {
        "campaigns_before": total_campaigns_before,
        "leads_before": total_leads_before,
        "campaigns_deleted": campaigns_deleted,
        "campaigns_archived_with_history": campaigns_archived,
        "stale_leads_cleared": len(clear_lead_ids),
        "historical_leads_preserved": len(historical_lead_ids),
        "pending_messages_paused": cancelled_pending_msgs,
        "backup_file": backup_path_str,
    }

    snap = ArchiveSnapshot(
        label=f"Pre-Rebuild Archive ({datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})",
        reason=reason,
        summary_json=summary,
        payload_json=payload,
        backup_file=backup_path_str,
    )
    db.add(snap)

    if pause_sending:
        set_runtime_setting(db, "global_pause", True)
        set_runtime_setting(db, "autopilot_enabled", False)

    db.add(
        SendLog(
            log_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            event_type="archive_reset",
            detail=(
                f"Archived snapshot #{snap.id or 'new'}: cleared {len(clear_lead_ids)} stale leads, "
                f"deleted {campaigns_deleted} empty campaigns, archived {campaigns_archived} historical campaigns "
                f"(preserved {len(historical_lead_ids)} contacted leads)."
            ),
        )
    )
    db.commit()
    db.refresh(snap)

    return {
        "ok": True,
        "archive_id": snap.id,
        "sending_paused": pause_sending,
        **summary,
    }


def list_archives(db: Session, *, limit: int = 20) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            select(ArchiveSnapshot)
            .order_by(ArchiveSnapshot.id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [
        {
            "id": r.id,
            "label": r.label,
            "reason": r.reason,
            "summary": r.summary_json,
            "backup_file": r.backup_file,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
