"""Portable, idempotent 2-way PC <-> Cloud database sync (JSON snapshot export/import)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    AppSetting,
    Campaign,
    Contact,
    Lead,
    Message,
    Sequence,
    SuppressionEntry,
    WebsiteAudit,
)

_SYNCABLE_SETTING_KEYS = {
    "autopilot_enabled",
    "autopilot_interval_minutes",
    "autopilot_auto_replenish",
    "autopilot_auto_approve_clean",
    "autopilot_min_queue",
    "daily_cap",
    "dry_run",
    "review_mode",
    "global_pause",
    "open_tracking_enabled",
    "telegram_chat_id",
}

_SEQ_STATE_RANK = {
    "draft": 1,
    "approved": 2,
    "paused": 2,
    "active": 3,
    "completed": 4,
    "replied": 5,
    "stopped": 5,
}

_CAMPAIGN_STATUS_RANK = {"active": 1, "archived": 2}

_CONTACT_VERIFICATION_RANK = {
    "unverified": 0,
    "catch_all": 1,
    "valid": 2,
    "risky": 3,
    "invalid": 4,
    "bounced": 5,
}

_MESSAGE_STATUS_RANK = {
    "draft": 0,
    "approved": 1,
    "sending": 2,
    "failed": 3,
    "sent": 4,
    "received": 4,
    "discarded": 4,
    "bounced": 5,
}

_LEAD_STATUS_RANK = {
    "new": 0,
    "warm": 1,
    "qualified": 2,
    "no_email": 2,
    "queued": 3,
    "sent": 4,
    "replied": 5,
    "won": 6,
    "bounced": 6,
    "suppressed": 7,
    "skipped": 5,
}


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def _merge_synced_message(existing: Message, incoming: dict[str, Any]) -> bool:
    """Merge message progress without allowing an older snapshot to undo a send."""
    changed = False
    incoming_status = str(incoming.get("status") or "draft")
    current_rank = _MESSAGE_STATUS_RANK.get(existing.status, -1)
    incoming_rank = _MESSAGE_STATUS_RANK.get(incoming_status, -1)
    status_advanced = incoming_rank > current_rank

    incoming_updated_at = _parse_dt(incoming.get("updated_at"))
    existing_updated_at = existing.updated_at
    if existing_updated_at.tzinfo is None:
        existing_updated_at = existing_updated_at.replace(tzinfo=timezone.utc)
    content_is_newer = (
        incoming_updated_at is not None and incoming_updated_at > existing_updated_at
    )

    if status_advanced:
        existing.status = incoming_status
        existing.dry_run = bool(incoming.get("dry_run", existing.dry_run))
        existing.error_message = incoming.get("error_message")
        changed = True

    if status_advanced or content_is_newer:
        for field in ("subject", "body"):
            value = str(incoming.get(field) or "")
            if value != getattr(existing, field):
                setattr(existing, field, value)
                changed = True
        if incoming_updated_at is not None and content_is_newer:
            existing.updated_at = incoming_updated_at
            changed = True

    for field in ("rfc_message_id", "in_reply_to", "thread_ref"):
        value = incoming.get(field)
        if value and value != getattr(existing, field):
            setattr(existing, field, value)
            changed = True

    for field in ("scheduled_for", "sent_at", "received_at"):
        value = _parse_dt(incoming.get(field))
        current = getattr(existing, field)
        if current is not None and current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        if value is not None and (current is None or value > current):
            setattr(existing, field, value)
            changed = True

    sentiment = incoming.get("sentiment")
    if sentiment and sentiment != existing.sentiment:
        existing.sentiment = str(sentiment)
        changed = True

    if (
        existing.status == "failed"
        and incoming_status == "failed"
        and incoming.get("error_message")
    ):
        error_message = str(incoming["error_message"])
        if existing.error_message != error_message:
            existing.error_message = error_message
            changed = True

    return changed


def export_full_snapshot(db: Session) -> dict[str, Any]:
    """Export all outreach data (zero secrets) into a portable JSON snapshot."""
    campaigns = db.execute(select(Campaign).order_by(Campaign.id.asc())).scalars().all()
    camp_id_to_idx = {c.id: idx for idx, c in enumerate(campaigns)}

    camp_rows = [
        {
            "name": c.name,
            "country_code": c.country_code,
            "city": c.city,
            "city_preset_key": c.city_preset_key,
            "timezone": c.timezone,
            "niche_key": c.niche_key,
            "sources_json": c.sources_json or ["overpass", "search_api"],
            "daily_cap": c.daily_cap,
            "review_mode": c.review_mode,
            "send_weekdays_json": c.send_weekdays_json or [0, 1, 2, 3, 4],
            "seq_delay_step2_days": c.seq_delay_step2_days,
            "seq_delay_step3_days": c.seq_delay_step3_days,
            "status": c.status,
            "last_scan_at": _iso(c.last_scan_at),
        }
        for c in campaigns
    ]

    leads = db.execute(select(Lead).order_by(Lead.id.asc())).scalars().all()
    lead_rows: list[dict[str, Any]] = []
    for lead in leads:
        c_idx = camp_id_to_idx.get(lead.campaign_id)
        if c_idx is None:
            continue

        audit_dict = None
        if lead.audit is not None:
            a = lead.audit
            audit_dict = {
                "scanned_at": _iso(a.scanned_at),
                "final_url": a.final_url,
                "http_status": a.http_status,
                "reachable": a.reachable,
                "is_parked_or_dead": a.is_parked_or_dead,
                "redirects_to_social": a.redirects_to_social,
                "has_https": a.has_https,
                "ssl_valid": a.ssl_valid,
                "ssl_error": a.ssl_error,
                "has_mobile_viewport": a.has_mobile_viewport,
                "mobile_pagespeed_score": a.mobile_pagespeed_score,
                "mobile_lcp_ms": a.mobile_lcp_ms,
                "copyright_year": a.copyright_year,
                "has_contact_form": a.has_contact_form,
                "has_booking_cta": a.has_booking_cta,
                "has_title": a.has_title,
                "has_meta_description": a.has_meta_description,
                "has_h1": a.has_h1,
                "has_og_tags": a.has_og_tags,
                "detected_tech": a.detected_tech,
                "need_score": a.need_score,
                "reasons_json": a.reasons_json or [],
                "raw_excerpt": a.raw_excerpt,
            }

        contact_map: dict[int, str] = {}
        contacts_list: list[dict[str, Any]] = []
        for ct in lead.contacts:
            contact_map[ct.id] = ct.email
            contacts_list.append(
                {
                    "email": ct.email,
                    "local_part": ct.local_part,
                    "domain": ct.domain,
                    "source": ct.source,
                    "contact_type": ct.contact_type,
                    "rank_score": ct.rank_score,
                    "syntax_valid": ct.syntax_valid,
                    "is_disposable": ct.is_disposable,
                    "mx_valid": ct.mx_valid,
                    "mx_hosts_json": ct.mx_hosts_json or [],
                    "verification_status": ct.verification_status,
                    "email_status": ct.email_status,
                    "source_url": ct.source_url,
                    "ownership_confidence": ct.ownership_confidence,
                    "evidence_note": ct.evidence_note,
                    "verified_at": _iso(ct.verified_at),
                    "is_primary": ct.is_primary,
                }
            )

        seq_dict = None
        if lead.sequence is not None:
            seq = lead.sequence
            seq_msgs = sorted(seq.messages, key=lambda m: (m.direction, m.step, m.id))
            seq_dict = {
                "contact_email": contact_map.get(seq.contact_id),
                "current_step": seq.current_step,
                "max_steps": seq.max_steps,
                "state": seq.state,
                "next_send_at": _iso(seq.next_send_at),
                "stop_reason": seq.stop_reason,
                "messages": [
                    {
                        "contact_email": contact_map.get(m.contact_id) if m.contact_id else None,
                        "direction": m.direction,
                        "step": m.step,
                        "subject": m.subject,
                        "body": m.body,
                        "rfc_message_id": m.rfc_message_id,
                        "in_reply_to": m.in_reply_to,
                        "thread_ref": m.thread_ref,
                        "status": m.status,
                        "sentiment": m.sentiment,
                        "error_message": m.error_message,
                        "dry_run": m.dry_run,
                        "scheduled_for": _iso(m.scheduled_for),
                        "sent_at": _iso(m.sent_at),
                        "received_at": _iso(m.received_at),
                        "updated_at": _iso(m.updated_at),
                    }
                    for m in seq_msgs
                ],
            }

        lead_rows.append(
            {
                "campaign_index": c_idx,
                "business_name": lead.business_name,
                "normalized_name": lead.normalized_name,
                "niche_key": lead.niche_key,
                "city": lead.city,
                "region": lead.region,
                "country_code": lead.country_code,
                "timezone": lead.timezone,
                "address": lead.address,
                "phone": lead.phone,
                "normalized_phone": lead.normalized_phone,
                "website_url": lead.website_url,
                "root_domain": lead.root_domain,
                "social_url": lead.social_url,
                "source": lead.source,
                "source_ref": lead.source_ref,
                "status": lead.status,
                "need_score": lead.need_score,
                "need_bucket": lead.need_bucket,
                "call_dm_only": lead.call_dm_only,
                "brand_summary": lead.brand_summary,
                "metadata_json": lead.metadata_json or {},
                "audit": audit_dict,
                "contacts": contacts_list,
                "sequence": seq_dict,
            }
        )

    sup_rows = [
        {
            "value": s.value,
            "entry_type": s.entry_type,
            "reason": s.reason,
            "notes": s.notes,
        }
        for s in db.execute(select(SuppressionEntry)).scalars().all()
    ]

    settings_dict: dict[str, Any] = {}
    for row in db.execute(select(AppSetting)).scalars().all():
        if row.key in _SYNCABLE_SETTING_KEYS:
            settings_dict[row.key] = row.value_json

    return {
        "version": 1,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "campaigns": camp_rows,
        "leads": lead_rows,
        "suppression_list": sup_rows,
        "settings": settings_dict,
    }


def import_full_snapshot(
    db: Session,
    snapshot: dict[str, Any],
    *,
    sync_settings: bool = True,
) -> dict[str, int]:
    """Idempotently merge a portable JSON snapshot into the target database."""
    if not isinstance(snapshot, dict) or "campaigns" not in snapshot:
        raise ValueError("Invalid snapshot payload: missing 'campaigns'.")

    stats = {
        "campaigns_added": 0,
        "campaigns_updated": 0,
        "leads_added": 0,
        "leads_updated": 0,
        "contacts_added": 0,
        "contacts_updated": 0,
        "sequences_synced": 0,
        "messages_synced": 0,
        "messages_updated": 0,
        "suppression_added": 0,
    }

    # 1. Merge campaigns
    existing_camps = db.execute(select(Campaign)).scalars().all()
    camp_lookup: dict[tuple[str, str, str], Campaign] = {
        (
            (c.city_preset_key or c.city).strip().lower(),
            c.country_code.strip().upper(),
            c.niche_key.strip().lower(),
        ): c
        for c in existing_camps
    }
    idx_to_campaign: dict[int, Campaign] = {}
    for idx, c_data in enumerate(snapshot.get("campaigns") or []):
        key = (
            str(c_data.get("city_preset_key") or c_data.get("city") or "").strip().lower(),
            str(c_data.get("country_code") or "").strip().upper(),
            str(c_data.get("niche_key") or "").strip().lower(),
        )
        camp = camp_lookup.get(key)
        if camp is None:
            camp = Campaign(
                name=str(c_data.get("name") or "Imported Campaign"),
                country_code=str(c_data.get("country_code") or "US").upper(),
                city=str(c_data.get("city") or "Unknown"),
                city_preset_key=c_data.get("city_preset_key"),
                timezone=str(c_data.get("timezone") or "UTC"),
                niche_key=str(c_data.get("niche_key") or "dentist"),
                sources_json=c_data.get("sources_json") or ["overpass", "search_api"],
                daily_cap=int(c_data.get("daily_cap") or 15),
                review_mode=bool(c_data.get("review_mode", True)),
                send_weekdays_json=c_data.get("send_weekdays_json") or [0, 1, 2, 3, 4],
                seq_delay_step2_days=int(c_data.get("seq_delay_step2_days") or 4),
                seq_delay_step3_days=int(c_data.get("seq_delay_step3_days") or 9),
                status=str(c_data.get("status") or "active"),
                last_scan_at=_parse_dt(c_data.get("last_scan_at")),
            )
            db.add(camp)
            db.flush()
            camp_lookup[key] = camp
            stats["campaigns_added"] += 1
        else:
            changed = False
            incoming_status = str(c_data.get("status") or camp.status)
            if (
                _CAMPAIGN_STATUS_RANK.get(incoming_status, 0)
                > _CAMPAIGN_STATUS_RANK.get(camp.status, 0)
            ):
                camp.status = incoming_status
                changed = True
            incoming_scan_at = _parse_dt(c_data.get("last_scan_at"))
            current_scan_at = camp.last_scan_at
            if current_scan_at is not None and current_scan_at.tzinfo is None:
                current_scan_at = current_scan_at.replace(tzinfo=timezone.utc)
            if incoming_scan_at is not None and (
                current_scan_at is None or incoming_scan_at > current_scan_at
            ):
                camp.last_scan_at = incoming_scan_at
                changed = True
            if changed:
                stats["campaigns_updated"] += 1
        idx_to_campaign[idx] = camp

    # 2. Merge leads + audits + contacts + sequences + messages
    existing_leads = {
        (l.source, l.source_ref): l
        for l in db.execute(select(Lead)).scalars().all()
    }
    existing_rfc_messages = {
        message.rfc_message_id: message
        for message in db.execute(
            select(Message).where(Message.rfc_message_id.is_not(None))
        ).scalars().all()
        if message.rfc_message_id
    }

    for l_data in snapshot.get("leads") or []:
        camp = idx_to_campaign.get(int(l_data.get("campaign_index", -1)))
        if camp is None:
            continue
        ref_key = (str(l_data.get("source") or ""), str(l_data.get("source_ref") or ""))
        if not ref_key[0] or not ref_key[1]:
            continue

        lead = existing_leads.get(ref_key)
        if lead is None:
            lead = Lead(
                campaign_id=camp.id,
                business_name=str(l_data.get("business_name") or ""),
                normalized_name=str(l_data.get("normalized_name") or ""),
                niche_key=str(l_data.get("niche_key") or camp.niche_key),
                city=str(l_data.get("city") or camp.city),
                region=l_data.get("region"),
                country_code=str(l_data.get("country_code") or camp.country_code).upper(),
                timezone=str(l_data.get("timezone") or camp.timezone),
                address=l_data.get("address"),
                phone=l_data.get("phone"),
                normalized_phone=l_data.get("normalized_phone"),
                website_url=l_data.get("website_url"),
                root_domain=l_data.get("root_domain"),
                social_url=l_data.get("social_url"),
                source=ref_key[0],
                source_ref=ref_key[1],
                status=str(l_data.get("status") or "new"),
                need_score=l_data.get("need_score"),
                need_bucket=str(l_data.get("need_bucket") or "unscored"),
                call_dm_only=bool(l_data.get("call_dm_only", False)),
                brand_summary=l_data.get("brand_summary"),
                metadata_json=l_data.get("metadata_json") or {},
            )
            db.add(lead)
            db.flush()
            existing_leads[ref_key] = lead
            stats["leads_added"] += 1
        else:
            # Progress status forward only; merge richer fields cleanly
            inc_status = str(l_data.get("status") or lead.status)
            if _LEAD_STATUS_RANK.get(inc_status, 0) > _LEAD_STATUS_RANK.get(lead.status, 0):
                lead.status = inc_status
            if l_data.get("website_url") and not lead.website_url:
                lead.website_url = l_data["website_url"]
                lead.root_domain = l_data.get("root_domain")
            if l_data.get("social_url") and not lead.social_url:
                lead.social_url = l_data["social_url"]
            if l_data.get("need_score") is not None and lead.need_score is None:
                lead.need_score = l_data["need_score"]
                lead.need_bucket = str(l_data.get("need_bucket") or lead.need_bucket)
            local_meta = dict(lead.metadata_json or {})
            inc_meta = dict(l_data.get("metadata_json") or {})
            merged_meta = {**local_meta, **inc_meta}
            if "email_opens" in local_meta or "email_opens" in inc_meta:
                merged_meta["email_opens"] = max(
                    int(local_meta.get("email_opens") or 0),
                    int(inc_meta.get("email_opens") or 0),
                )
            lead.metadata_json = merged_meta
            stats["leads_updated"] += 1

        # Audit
        a_data = l_data.get("audit")
        if isinstance(a_data, dict):
            audit = db.execute(
                select(WebsiteAudit).where(WebsiteAudit.lead_id == lead.id)
            ).scalar_one_or_none()
            if audit is None:
                audit = WebsiteAudit(lead_id=lead.id)
                db.add(audit)
            audit.scanned_at = _parse_dt(a_data.get("scanned_at")) or datetime.now(timezone.utc)
            audit.final_url = a_data.get("final_url")
            audit.http_status = a_data.get("http_status")
            audit.reachable = bool(a_data.get("reachable", False))
            audit.is_parked_or_dead = bool(a_data.get("is_parked_or_dead", False))
            audit.redirects_to_social = bool(a_data.get("redirects_to_social", False))
            audit.has_https = bool(a_data.get("has_https", False))
            audit.ssl_valid = a_data.get("ssl_valid")
            audit.ssl_error = a_data.get("ssl_error")
            audit.has_mobile_viewport = a_data.get("has_mobile_viewport")
            audit.mobile_pagespeed_score = a_data.get("mobile_pagespeed_score")
            audit.mobile_lcp_ms = a_data.get("mobile_lcp_ms")
            audit.copyright_year = a_data.get("copyright_year")
            audit.has_contact_form = a_data.get("has_contact_form")
            audit.has_booking_cta = a_data.get("has_booking_cta")
            audit.has_title = a_data.get("has_title")
            audit.has_meta_description = a_data.get("has_meta_description")
            audit.has_h1 = a_data.get("has_h1")
            audit.has_og_tags = a_data.get("has_og_tags")
            audit.detected_tech = a_data.get("detected_tech")
            audit.need_score = int(a_data.get("need_score") or 0)
            audit.reasons_json = a_data.get("reasons_json") or []
            audit.raw_excerpt = a_data.get("raw_excerpt")

        # Contacts
        existing_contacts = {
            ct.email.lower(): ct
            for ct in db.execute(select(Contact).where(Contact.lead_id == lead.id)).scalars().all()
        }
        for ct_data in l_data.get("contacts") or []:
            em = str(ct_data.get("email") or "").strip().lower()
            if not em or "@" not in em:
                continue
            ct = existing_contacts.get(em)
            if ct is None:
                local_part, domain = em.split("@", 1)
                ct = Contact(
                    lead_id=lead.id,
                    email=em,
                    local_part=str(ct_data.get("local_part") or local_part),
                    domain=str(ct_data.get("domain") or domain),
                    source=str(ct_data.get("source") or "sync"),
                    contact_type=str(ct_data.get("contact_type") or "unknown"),
                    rank_score=int(ct_data.get("rank_score") or 0),
                    syntax_valid=bool(ct_data.get("syntax_valid", True)),
                    is_disposable=bool(ct_data.get("is_disposable", False)),
                    mx_valid=ct_data.get("mx_valid"),
                    mx_hosts_json=ct_data.get("mx_hosts_json") or [],
                    verification_status=str(ct_data.get("verification_status") or "unverified"),
                    email_status=ct_data.get("email_status"),
                    source_url=ct_data.get("source_url"),
                    ownership_confidence=ct_data.get("ownership_confidence"),
                    evidence_note=ct_data.get("evidence_note"),
                    verified_at=_parse_dt(ct_data.get("verified_at")),
                    is_primary=bool(ct_data.get("is_primary", False)),
                )
                db.add(ct)
                db.flush()
                existing_contacts[em] = ct
                stats["contacts_added"] += 1
            else:
                incoming_status = str(
                    ct_data.get("verification_status") or "unverified"
                ).lower()
                current_status = (ct.verification_status or "unverified").lower()
                incoming_rank = _CONTACT_VERIFICATION_RANK.get(incoming_status, -1)
                current_rank = _CONTACT_VERIFICATION_RANK.get(current_status, -1)
                status_advanced = incoming_rank > current_rank
                incoming_verified_at = _parse_dt(ct_data.get("verified_at"))
                current_verified_at = ct.verified_at
                if current_verified_at is not None and current_verified_at.tzinfo is None:
                    current_verified_at = current_verified_at.replace(tzinfo=timezone.utc)
                verification_is_newer = incoming_verified_at is not None and (
                    current_verified_at is None
                    or incoming_verified_at > current_verified_at
                )
                changed = False
                if status_advanced:
                    ct.verification_status = incoming_status
                    changed = True
                if status_advanced or (
                    verification_is_newer and incoming_rank >= current_rank
                ):
                    for field in (
                        "syntax_valid",
                        "is_disposable",
                        "mx_valid",
                        "mx_hosts_json",
                        "email_status",
                        "source_url",
                        "ownership_confidence",
                        "evidence_note",
                        "is_primary",
                    ):
                        if field in ct_data and getattr(ct, field) != ct_data[field]:
                            setattr(ct, field, ct_data[field])
                            changed = True
                    if verification_is_newer:
                        ct.verified_at = incoming_verified_at
                        changed = True
                if changed:
                    stats["contacts_updated"] += 1

        # Sequence + Messages
        s_data = l_data.get("sequence")
        if isinstance(s_data, dict):
            c_email = str(s_data.get("contact_email") or "").strip().lower()
            target_contact = existing_contacts.get(c_email) or next(
                (ct for ct in existing_contacts.values() if ct.is_primary),
                next(iter(existing_contacts.values()), None),
            )
            if target_contact is not None:
                seq = db.execute(
                    select(Sequence).where(Sequence.lead_id == lead.id)
                ).scalar_one_or_none()
                inc_state = str(s_data.get("state") or "draft")

                if seq is None:
                    seq = Sequence(
                        lead_id=lead.id,
                        campaign_id=camp.id,
                        contact_id=target_contact.id,
                        current_step=int(s_data.get("current_step") or 1),
                        max_steps=int(s_data.get("max_steps") or 3),
                        state=inc_state,
                        next_send_at=_parse_dt(s_data.get("next_send_at")),
                        stop_reason=s_data.get("stop_reason"),
                    )
                    db.add(seq)
                    db.flush()
                    stats["sequences_synced"] += 1
                else:
                    incoming_step = int(s_data.get("current_step") or 1)
                    state_advanced = (
                        _SEQ_STATE_RANK.get(inc_state, 0)
                        > _SEQ_STATE_RANK.get(seq.state, 0)
                    )
                    step_advanced = incoming_step > seq.current_step
                    if state_advanced or step_advanced:
                        if state_advanced:
                            seq.state = inc_state
                            seq.stop_reason = s_data.get("stop_reason")
                        seq.current_step = max(seq.current_step, incoming_step)
                        seq.next_send_at = _parse_dt(s_data.get("next_send_at"))
                        stats["sequences_synced"] += 1

                sequence_messages = (
                    db.execute(select(Message).where(Message.sequence_id == seq.id))
                    .scalars()
                    .all()
                )
                existing_message_keys = {
                    (m.direction, m.step, m.subject): m for m in sequence_messages
                }
                existing_step_messages: dict[tuple[str, int], list[Message]] = {}
                for message in sequence_messages:
                    existing_step_messages.setdefault(
                        (message.direction, message.step), []
                    ).append(message)

                for m_data in s_data.get("messages") or []:
                    direction = str(m_data.get("direction") or "out")
                    step = int(m_data.get("step") or 1)
                    subject = str(m_data.get("subject") or "")
                    step_key = (direction, step, subject)
                    rfc_id = m_data.get("rfc_message_id")

                    existing_message = (
                        existing_rfc_messages.get(str(rfc_id)) if rfc_id else None
                    )
                    if existing_message is None:
                        existing_message = existing_message_keys.get(step_key)
                    if existing_message is None:
                        same_step = existing_step_messages.get((direction, step), [])
                        if len(same_step) == 1:
                            existing_message = same_step[0]

                    if existing_message is not None:
                        if _merge_synced_message(existing_message, m_data):
                            stats["messages_updated"] += 1
                        continue

                    m_contact_em = str(m_data.get("contact_email") or "").strip().lower()
                    m_ct = existing_contacts.get(m_contact_em) or target_contact
                    message = Message(
                        sequence_id=seq.id,
                        lead_id=lead.id,
                        contact_id=m_ct.id if m_ct else None,
                        direction=direction,
                        step=step,
                        subject=subject,
                        body=str(m_data.get("body") or ""),
                        rfc_message_id=rfc_id,
                        in_reply_to=m_data.get("in_reply_to"),
                        thread_ref=m_data.get("thread_ref"),
                        status=str(m_data.get("status") or "draft"),
                        sentiment=m_data.get("sentiment"),
                        error_message=m_data.get("error_message"),
                        dry_run=bool(m_data.get("dry_run", False)),
                        scheduled_for=_parse_dt(m_data.get("scheduled_for")),
                        sent_at=_parse_dt(m_data.get("sent_at")),
                        received_at=_parse_dt(m_data.get("received_at")),
                        updated_at=(
                            _parse_dt(m_data.get("updated_at"))
                            or datetime.now(timezone.utc)
                        ),
                    )
                    db.add(message)
                    sequence_messages.append(message)
                    existing_message_keys[step_key] = message
                    existing_step_messages.setdefault((direction, step), []).append(message)
                    if rfc_id:
                        existing_rfc_messages[str(rfc_id)] = message
                    stats["messages_synced"] += 1

    # 3. Suppression list
    existing_sup = {
        s.value.lower()
        for s in db.execute(select(SuppressionEntry)).scalars().all()
    }
    for sup in snapshot.get("suppression_list") or []:
        val = str(sup.get("value") or "").strip().lower()
        if not val or val in existing_sup:
            continue
        db.add(
            SuppressionEntry(
                value=val,
                entry_type=str(sup.get("entry_type") or "email"),
                reason=str(sup.get("reason") or "sync"),
                notes=sup.get("notes"),
            )
        )
        existing_sup.add(val)
        stats["suppression_added"] += 1

    # 4. Syncable non-secret runtime settings
    if sync_settings and isinstance(snapshot.get("settings"), dict):
        for k, v in snapshot["settings"].items():
            if k not in _SYNCABLE_SETTING_KEYS:
                continue
            row = db.get(AppSetting, k)
            if row is None:
                db.add(AppSetting(key=k, value_json=v))
            else:
                row.value_json = v

    db.commit()
    return stats


async def push_snapshot_to_cloud(
    db: Session,
    *,
    cloud_url: str,
    password: str = "",
    sync_settings: bool = True,
    timeout_seconds: float = 60.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Export local DB snapshot and push-merge it to a remote cloud instance."""
    base = cloud_url.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("Cloud URL must start with http:// or https://")

    snapshot = export_full_snapshot(db)
    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        transport=transport,
    ) as client:
        if password.strip():
            login_resp = await client.post(
                f"{base}/auth/login",
                json={"password": password.strip()},
            )
            if login_resp.status_code != 200:
                raise PermissionError(
                    f"Cloud login failed (HTTP {login_resp.status_code}) — check DASHBOARD_PASSWORD."
                )

        resp = await client.post(
            f"{base}/sync/import",
            params={"sync_settings": "true" if sync_settings else "false"},
            json=snapshot,
        )
        if resp.status_code == 401:
            raise PermissionError("Cloud requires DASHBOARD_PASSWORD to sync.")
        resp.raise_for_status()
        return {
            "ok": True,
            "cloud_url": base,
            "pushed_campaigns": len(snapshot["campaigns"]),
            "pushed_leads": len(snapshot["leads"]),
            "remote_result": resp.json(),
        }


async def pull_snapshot_from_cloud(
    db: Session,
    *,
    cloud_url: str,
    password: str = "",
    sync_settings: bool = False,
    timeout_seconds: float = 60.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Pull remote cloud DB snapshot and merge it cleanly into local DB."""
    base = cloud_url.strip().rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("Cloud URL must start with http:// or https://")

    async with httpx.AsyncClient(
        timeout=timeout_seconds,
        follow_redirects=True,
        transport=transport,
    ) as client:
        if password.strip():
            login_resp = await client.post(
                f"{base}/auth/login",
                json={"password": password.strip()},
            )
            if login_resp.status_code != 200:
                raise PermissionError(
                    f"Cloud login failed (HTTP {login_resp.status_code}) — check DASHBOARD_PASSWORD."
                )

        resp = await client.get(f"{base}/sync/export")
        if resp.status_code == 401:
            raise PermissionError("Cloud requires DASHBOARD_PASSWORD to sync.")
        resp.raise_for_status()
        snapshot = resp.json()

    merged = import_full_snapshot(db, snapshot, sync_settings=sync_settings)
    return {
        "ok": True,
        "cloud_url": base,
        "pulled_campaigns": len(snapshot.get("campaigns") or []),
        "pulled_leads": len(snapshot.get("leads") or []),
        "local_result": merged,
    }
