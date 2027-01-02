"""FastAPI application entry point for the client acquisition dashboard."""

from __future__ import annotations

import asyncio
import csv
import hmac
import io
import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.orm import Session, joinedload, selectinload

from app import __version__
from app.adapters.base import OutgoingEmail
from app.adapters.gmail_smtp import GmailSMTPAdapter
from app.adapters.llm import test_gemini_api_key
from app.config import get_settings
from app.db import get_db, get_db_diagnostics, init_db
from app.models import (
    Campaign,
    Contact,
    DeletedLead,
    Lead,
    Message,
    SendLog,
    Sequence,
    SuppressionEntry,
    WebsiteAudit,
)
from app.presets import (
    get_city_preset,
    get_niche_preset,
    get_timezone_for_city,
    list_presets,
)
from app.services.copywriter import (
    DEFAULT_OFFER_SUMMARY,
    approve_sequence,
    discard_sequence,
    generate_drafts_for_campaign,
    generate_drafts_for_lead,
    lint_draft,
    normalize_offer_summary,
    update_draft_message,
)
from app.services.discovery import (
    record_lead_tombstone,
    record_lead_tombstones_batch,
    run_discovery,
)
from app.services.email_finder import (
    MXOnlyVerifier,
    describe_contact_verification_tier,
    run_email_finding,
)
from app.services.inbox_monitor import evaluate_bounce_circuit_breaker, poll_inbox_once
from app.services.assistant import (
    build_dm_script,
    build_google_search_url,
    build_multichannel_scripts,
    build_reply_suggestion,
    get_warmup_recommendation,
)
from app.services.autopilot import (
    autopilot_loop,
    get_autopilot_status,
    run_autopilot_cycle,
)
from app.services.jobs import job_manager, make_session_factory
from app.services.normalization import (
    extract_root_domain,
    normalize_email,
    normalize_phone,
    split_website_and_social,
)
from app.services.places_enricher import (
    run_campaign_places_enrichment,
    test_google_places_key,
)
from app.services.scanner import (
    audit_lead_website,
    build_qualification_breakdown,
    classify_lead_situation,
    get_lead_quality_flags,
    run_campaign_scan,
)
from app.services.open_tracker import (
    TRANSPARENT_1X1_GIF,
    build_open_pixel_url,
    build_tracked_html_body,
    classify_open_user_agent_detailed,
    should_attach_open_pixel,
    verify_open_pixel_token,
)
from app.services.telegram_notifier import (
    detect_and_save_chat_id,
    dispatch_sequence_step_now,
    format_email_open_alert,
    format_sent_alert,
    process_telegram_update,
    push_pending_drafts_to_telegram,
    send_telegram_alert,
    verify_telegram_webhook_secret,
)
from app.services.whatsapp_verifier import (
    build_whatsapp_send_url,
    classify_phone_for_whatsapp,
    evaluate_lead_free_channels,
    probe_and_save_lead_whatsapp,
)
from app.services.scheduler import (
    count_sent_today,
    get_all_runtime_settings,
    get_runtime_setting,
    run_scheduler_tick,
    set_runtime_setting,
)
from app.services.sync_store import pull_snapshot_from_cloud

logger = logging.getLogger(__name__)


class CampaignCreateRequest(BaseModel):
    """Payload to create a new international target campaign."""

    name: str | None = Field(default=None, max_length=160)
    city_preset_key: str | None = None
    country_code: str | None = Field(default=None, min_length=2, max_length=8)
    city: str | None = Field(default=None, max_length=120)
    timezone: str | None = Field(default=None, max_length=64)
    niche_key: str
    sources: list[str] = Field(default_factory=lambda: ["overpass", "search_api"])
    daily_cap: int | None = Field(default=None, ge=1, le=100)
    review_mode: bool | None = None


class DiscoverRequest(BaseModel):
    """Optional parameters when triggering a discovery scan."""

    limit: int = Field(default=50, ge=1, le=200)
    use_cache: bool = True


class ScanRequest(BaseModel):
    """Optional parameters when running website audits."""

    limit: int = Field(default=30, ge=1, le=200)
    use_pagespeed: bool = False
    rescan: bool = False


class FindEmailsRequest(BaseModel):
    """Optional parameters when crawling/verifying emails for qualified leads."""

    limit: int = Field(default=30, ge=1, le=200)


class GenerateDraftsRequest(BaseModel):
    """Optional parameters when generating 3-step outreach sequences."""

    limit: int = Field(default=30, ge=1, le=200)
    regenerate: bool = False


class UpdateMessageRequest(BaseModel):
    """Editable fields for an unsent draft or approved outbound email."""

    subject: str | None = Field(default=None, max_length=300)
    body: str | None = None


class SchedulerTickRequest(BaseModel):
    """Manual trigger options for the outreach scheduler."""

    max_to_send: int = Field(default=1, ge=1, le=20)
    ignore_time_window: bool = False
    dry_run: bool | None = None


class RuntimeSettingsUpdate(BaseModel):
    """Safe non-secret runtime toggles editable from the dashboard."""

    dry_run: bool | None = None
    review_mode: bool | None = None
    daily_cap: int | None = Field(default=None, ge=1, le=100)
    global_pause: bool | None = None
    pause_dentists: bool | None = None
    open_tracking_enabled: bool | None = None
    open_tracking_mode: str | None = Field(default=None, pattern="^(all|ab_50|off)$")
    offer_summary: str | None = Field(default=None, max_length=260)
    reset_circuit_breaker: bool = False


class SuppressionCreateRequest(BaseModel):
    """Manually add an email or domain to the global do-not-contact list."""

    value: str = Field(min_length=3, max_length=320)
    entry_type: str = Field(default="email", pattern="^(email|domain)$")
    reason: str = Field(default="manual", max_length=64)
    notes: str | None = None


class LeadStatusUpdateRequest(BaseModel):
    """Update a lead's CRM status from the Inbox/Leads views."""

    status: str = Field(
        pattern="^(new|qualified|warm|skipped|no_email|queued|sent|replied|won|bounced|suppressed)$"
    )


class PipelineRunRequest(BaseModel):
    """Parameters for one-click campaign pipeline execution."""

    discover_limit: int = Field(default=25, ge=1, le=100)
    use_pagespeed: bool = False
    use_cache: bool = True


class AutopilotUpdateRequest(BaseModel):
    """Toggle and tune autonomous background outreach mode."""

    enabled: bool | None = None
    interval_minutes: int | None = Field(default=None, ge=2, le=120)
    auto_replenish: bool | None = None
    auto_create_campaigns: bool | None = None
    auto_approve_clean: bool | None = None
    min_queue: int | None = Field(default=None, ge=1, le=50)


class SearchProviderUpdateRequest(BaseModel):
    """Switch active search provider (brave | yep | ddgs) and update its API key live."""

    provider: Literal["brave", "yep", "ddgs", "none"]
    api_key: str = ""


class QuickSendEmailPayload(BaseModel):
    """Payload to send a direct personalized email straight from the app."""

    lead_id: int | None = None
    to_email: str = ""
    subject: str = ""
    body: str = ""


class ManualOutreachConfirmRequest(BaseModel):
    """Explicit user confirmation of a manually sent WhatsApp/IG/FB/manual message."""

    channel: str = Field(default="whatsapp", pattern="^(whatsapp|instagram|facebook|manual)$")
    body: str = Field(min_length=1, max_length=4000)
    subject: str | None = Field(default=None, max_length=300)
    sent_at: str | None = None
    schedule_followup_days: int | None = Field(default=None, ge=1, le=30)
    followup_note: str | None = Field(default=None, max_length=300)


class OutreachOutcomeRequest(BaseModel):
    """Validated lifecycle/reply/outcome transition for a lead."""

    outcome: str = Field(min_length=2, max_length=32)
    channel: str | None = Field(default=None, max_length=24)
    reply_text: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=500)
    loss_reason: str | None = Field(default=None, max_length=500)
    next_action: str | None = Field(default=None, max_length=300)
    next_action_channel: str | None = Field(
        default=None, pattern="^(email|whatsapp|instagram|facebook|manual)$"
    )
    next_action_due_at: str | None = None
    delivery_confirmed: bool = False


class FollowupCreateRequest(BaseModel):
    """Schedule a manual timezone-aware follow-up."""

    channel: str = Field(default="whatsapp", pattern="^(email|whatsapp|instagram|facebook|manual)$")
    due_at: str | None = None
    note: str = Field(default="", max_length=300)


class FollowupUpdateRequest(BaseModel):
    """Complete, cancel, or reschedule an existing follow-up."""

    action: str = Field(pattern="^(complete|cancel|reschedule)$")
    due_at: str | None = None
    note: str | None = Field(default=None, max_length=300)


class LeadUpdateRequest(BaseModel):
    """Editable business contact fields from the Lead Audit Drawer."""

    website_url: str | None = Field(default=None, max_length=500)
    social_url: str | None = Field(default=None, max_length=500)
    phone: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=360)
    reaudit: bool = True


class ManualContactCreateRequest(BaseModel):
    """Add an email contact manually and verify it immediately."""

    email: str = Field(min_length=5, max_length=320)
    set_primary: bool = True


class MailCredentialsRequest(BaseModel):
    """Save Gmail / custom domain SMTP credentials securely into .env and test live."""

    sender_email: str = Field(min_length=5, max_length=320)
    sender_name: str = Field(min_length=1, max_length=120)
    sender_title: str = Field(default="Web Developer", max_length=120)
    sender_portfolio_url: str = Field(default="", max_length=300)
    smtp_password: str = Field(min_length=4, max_length=200)
    smtp_host: str = Field(default="smtp.gmail.com", max_length=120)
    smtp_port: int = Field(default=465, ge=1, le=65535)
    imap_host: str = Field(default="imap.gmail.com", max_length=120)
    imap_port: int = Field(default=993, ge=1, le=65535)
    test_connection: bool = True


class MailboxUpsertRequest(BaseModel):
    """Connect or update a backup/secondary mailbox for automatic quota failover."""

    email: str = Field(min_length=5, max_length=320)
    app_password: str = Field(min_length=8, max_length=200)
    label: str | None = Field(default=None, max_length=40)
    daily_cap: int | None = Field(default=15, ge=1, le=50)
    enabled: bool = True
    test_connection: bool = True
    smtp_host: str | None = Field(default=None, max_length=120)
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    imap_host: str | None = Field(default=None, max_length=120)
    imap_port: int | None = Field(default=None, ge=1, le=65535)


class MailboxToggleRequest(BaseModel):
    enabled: bool


class SearchAPIConfigRequest(BaseModel):
    """Configure optional Brave Search or Google CSE key for automatic email enrichment."""

    provider: str = Field(pattern="^(none|brave|google_cse)$")
    api_key: str = Field(default="", max_length=300)
    search_engine_id: str = Field(default="", max_length=200)


class LLMConfigRequest(BaseModel):
    """Configure Google AI (Gemini) or OpenAI copywriter credentials."""

    provider: str = Field(pattern="^(template|gemini|openai)$")
    api_key: str = Field(default="", max_length=300)
    model: str = Field(default="gemini-3-flash-preview", max_length=80)
    test_connection: bool = True


class GooglePlacesConfigRequest(BaseModel):
    """Configure optional Google Places API (New) key for ratings & review signals."""

    api_key: str = Field(default="", max_length=300)
    test_connection: bool = True


class InboxReplyRequest(BaseModel):
    """Direct reply payload sent from the Inbox & Replies dashboard view."""

    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(min_length=2)


class BulkSequenceIdsRequest(BaseModel):
    """Payload for bulk approve or bulk discard/delete of sequences."""

    sequence_ids: list[int] = Field(min_length=1, max_length=200)
    delete_permanently: bool = False


class CloudSyncRequest(BaseModel):
    """Target cloud URL and passcode for 1-click PC <-> Cloud data sync."""

    cloud_url: str = Field(min_length=8, max_length=300)
    password: str = Field(default="", max_length=200)
    sync_settings: bool = True
    pause_local_after_push: bool = False


class CloudSyncConfigRequest(BaseModel):
    """Persist PC <-> Cloud auto-sync credentials into .env and runtime settings."""

    cloud_url: str = Field(default="", max_length=300)
    password: str = Field(default="", max_length=200)
    auto_sync_enabled: bool = True


class TelegramConfigRequest(BaseModel):
    """Configure real-time Telegram alerts bot token & auto-detect chat_id."""

    bot_token: str = Field(default="", max_length=200)
    chat_id: str = Field(default="", max_length=64)
    auto_detect: bool = True
    send_test: bool = True


class SeedDeliverabilityRequest(BaseModel):
    """Send a realistic sample outreach email to a seed Gmail/Outlook inbox to verify Primary placement."""

    seed_email: str = Field(min_length=5, max_length=320)
    include_open_pixel: bool = True


class DashboardLoginRequest(BaseModel):
    """Login passcode payload for dashboard session unlock."""

    password: str = Field(default="", max_length=256)


class BulkCampaignActionRequest(BaseModel):
    """Safe bulk clear/delete operations for campaigns that strictly preserve approved/active/sent outreach."""

    action: Literal[
        "clear_unapproved",
        "delete_unapproved_campaigns",
        "delete_selected_safe",
    ] = "clear_unapproved"
    campaign_ids: list[int] | None = Field(default=None, max_length=500)


class BulkLeadActionRequest(BaseModel):
    """Safe bulk clear or permanent delete-and-block for selected leads."""

    lead_ids: list[int] = Field(min_length=1, max_length=500)
    action: Literal["clear_allow_research", "delete_and_block"] = "clear_allow_research"
    protect_approved_and_sent: bool = True


def _get_protected_lead_ids(
    db: Session,
    *,
    campaign_ids: list[int] | None = None,
    lead_ids: list[int] | None = None,
) -> set[int]:
    """Return IDs of leads that MUST NOT be cleared because they are approved, active, replied, won, or sent."""
    protected: set[int] = set()

    lead_stmt = select(Lead.id).where(Lead.status.in_(("sent", "replied", "won")))
    seq_stmt = select(Sequence.lead_id).where(
        Sequence.state.in_(("approved", "active", "replied", "completed"))
    )
    msg_stmt = (
        select(Message.lead_id)
        .where(Message.direction == "out", Message.status.in_(("sent", "sending")))
        .distinct()
    )

    if campaign_ids:
        lead_stmt = lead_stmt.where(Lead.campaign_id.in_(campaign_ids))
        seq_stmt = seq_stmt.where(Sequence.campaign_id.in_(campaign_ids))
        msg_stmt = msg_stmt.join(Lead, Lead.id == Message.lead_id).where(
            Lead.campaign_id.in_(campaign_ids)
        )
    if lead_ids:
        lead_stmt = lead_stmt.where(Lead.id.in_(lead_ids))
        seq_stmt = seq_stmt.where(Sequence.lead_id.in_(lead_ids))
        msg_stmt = msg_stmt.where(Message.lead_id.in_(lead_ids))

    protected.update(db.execute(lead_stmt).scalars().all())
    protected.update(db.execute(seq_stmt).scalars().all())
    protected.update(db.execute(msg_stmt).scalars().all())
    return protected


def _bulk_cascade_delete_leads(db: Session, target_lead_ids: list[int]) -> int:
    """Fast batched SQL cascade removal for a list of lead IDs."""
    if not target_lead_ids:
        return 0
    for start in range(0, len(target_lead_ids), 250):
        chunk = target_lead_ids[start : start + 250]
        db.execute(delete(SendLog).where(SendLog.lead_id.in_(chunk)))
        db.execute(delete(Message).where(Message.lead_id.in_(chunk)))
        db.execute(delete(Sequence).where(Sequence.lead_id.in_(chunk)))
        db.execute(delete(Contact).where(Contact.lead_id.in_(chunk)))
        db.execute(delete(WebsiteAudit).where(WebsiteAudit.lead_id.in_(chunk)))
        db.execute(delete(Lead).where(Lead.id.in_(chunk)))
    return len(target_lead_ids)


def _detect_lan_ip() -> str | None:
    """Return this machine's local Wi-Fi/LAN IPv4 address for same-network phone access."""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        return None
    return None


def _serialize_message(msg: Message) -> dict[str, Any]:
    lint = lint_draft(msg.step, msg.subject, msg.body) if msg.direction == "out" else None
    return {
        "id": msg.id,
        "sequence_id": msg.sequence_id,
        "lead_id": msg.lead_id,
        "direction": msg.direction,
        "step": msg.step,
        "subject": msg.subject,
        "body": msg.body,
        "status": msg.status,
        "sentiment": msg.sentiment,
        "error_message": msg.error_message,
        "dry_run": msg.dry_run,
        "scheduled_for": msg.scheduled_for.isoformat() if msg.scheduled_for else None,
        "sent_at": msg.sent_at.isoformat() if msg.sent_at else None,
        "lint": lint.to_dict() if lint else None,
    }


def _serialize_sequence_review(
    seq: Sequence, db: Session, *, contact_override: Contact | None = None
) -> dict[str, Any]:
    lead = seq.lead
    contact = contact_override if contact_override is not None else db.get(Contact, seq.contact_id)
    recipient_email = contact.email if contact else None
    sit_code, sit_label = classify_lead_situation(lead)
    quality_flags = get_lead_quality_flags(lead, recipient_email=recipient_email)
    messages = sorted(
        (m for m in seq.messages if m.direction == "out"),
        key=lambda m: (m.step, m.id),
    )
    meta = lead.metadata_json or {}
    bounced_msgs = [m for m in messages if m.status == "bounced"]
    sent_msgs = [m for m in messages if m.status == "sent"]
    bounce_error = next((m.error_message for m in bounced_msgs if m.error_message), None)
    if bounced_msgs:
        delivery_status = "bounced"
    elif sent_msgs:
        delivery_status = "delivered"
    else:
        delivery_status = seq.state
    return {
        "id": seq.id,
        "campaign_id": seq.campaign_id,
        "campaign_name": seq.campaign.name if seq.campaign else None,
        "lead_id": seq.lead_id,
        "contact_id": seq.contact_id,
        "recipient_email": recipient_email,
        "business_name": lead.business_name,
        "niche_key": lead.niche_key,
        "city": lead.city,
        "country_code": lead.country_code,
        "timezone": lead.timezone,
        "website_url": lead.website_url,
        "social_url": lead.social_url,
        "need_score": lead.need_score,
        "need_bucket": lead.need_bucket,
        "identity_status": lead.identity_status or "UNVERIFIED",
        "identity_confidence": lead.identity_confidence,
        "identity_evidence": meta.get("identity_evidence") or [],
        "identity_conflicts": meta.get("identity_conflicts") or [],
        "qualification_label": lead.qualification_label or (
            lead.need_bucket.upper() if lead.need_bucket else "NEEDS_REVIEW"
        ),
        "qualification_reason": lead.qualification_reason,
        "website_status": (lead.audit.website_status if lead.audit else meta.get("website_status")) or ("NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN"),
        "existence_status": (lead.audit.existence_status if lead.audit else meta.get("existence_status")) or (lead.discovery_status or "UNKNOWN"),
        "availability_status": (lead.audit.availability_status if lead.audit else meta.get("availability_status")) or "UNKNOWN",
        "opportunity_type": (lead.audit.opportunity_type if lead.audit else meta.get("opportunity_type")) or lead.opportunity_type,
        "opportunity_notes": meta.get("opportunity_notes") or [],
        "detected_language": (lead.audit.detected_language if lead.audit else meta.get("detected_language")) or lead.preferred_language,
        "detected_language_name": meta.get("detected_language_name"),
        "services_found": meta.get("services_found") or [],
        "pages_inspected": (lead.audit.pages_inspected_json if lead.audit else meta.get("pages_inspected")) or [],
        "discovery_report": meta.get("discovery_report"),
        "pipeline_stages": meta.get("pipeline_stages") or {},
        "situation_code": sit_code,
        "situation_label": sit_label,
        "quality_flags": quality_flags,
        "google_rating": meta.get("google_rating"),
        "google_review_count": meta.get("google_review_count"),
        "google_maps_url": meta.get("google_maps_url"),
        "google_search_url": build_google_search_url(lead),
        "email_opens": int(meta.get("email_opens") or 0),
        "human_opens": int(meta.get("human_opens") or 0),
        "hot_opener": bool(meta.get("hot_opener")),
        "decision_maker_name": meta.get("decision_maker_name"),
        "first_opened_at": meta.get("first_opened_at"),
        "last_opened_at": meta.get("last_opened_at"),
        "last_open_client": meta.get("last_open_client"),
        "msg_opens": meta.get("msg_opens") or {},
        "outreach_brief": meta.get("outreach_brief"),
        "audit_reasons": lead.audit.reasons_json if lead.audit else [],
        "current_step": seq.current_step,
        "max_steps": seq.max_steps,
        "state": seq.state,
        "delivery_status": delivery_status,
        "bounce_error": bounce_error,
        "stop_reason": seq.stop_reason,
        "next_send_at": seq.next_send_at.isoformat() if seq.next_send_at else None,
        "messages": [_serialize_message(m) for m in messages],
    }


def _serialize_audit(audit: WebsiteAudit | None) -> dict[str, Any] | None:
    if audit is None:
        return None
    return {
        "scanned_at": audit.scanned_at.isoformat() if audit.scanned_at else None,
        "final_url": audit.final_url,
        "http_status": audit.http_status,
        "reachable": audit.reachable,
        "is_parked_or_dead": audit.is_parked_or_dead,
        "redirects_to_social": audit.redirects_to_social,
        "has_https": audit.has_https,
        "ssl_valid": audit.ssl_valid,
        "ssl_error": audit.ssl_error,
        "has_mobile_viewport": audit.has_mobile_viewport,
        "mobile_pagespeed_score": audit.mobile_pagespeed_score,
        "mobile_lcp_ms": audit.mobile_lcp_ms,
        "copyright_year": audit.copyright_year,
        "has_contact_form": audit.has_contact_form,
        "has_booking_cta": audit.has_booking_cta,
        "has_title": audit.has_title,
        "has_meta_description": audit.has_meta_description,
        "has_h1": audit.has_h1,
        "has_og_tags": audit.has_og_tags,
        "detected_tech": audit.detected_tech,
        "need_score": audit.need_score,
        "website_status": audit.website_status or "UNKNOWN",
        "dns_status": audit.dns_status,
        "redirect_chain": audit.redirect_chain_json or [],
        "identity_status": audit.identity_status,
        "identity_confidence": audit.identity_confidence,
        "reasons": audit.reasons_json or [],
    }


def _serialize_contact(c: Contact, lead_root_domain: str | None = None) -> dict[str, Any]:
    from app.services.email_finder import describe_email_verification_consistency

    tier = describe_contact_verification_tier(c, lead_root_domain)
    cons = describe_email_verification_consistency(c)
    return {
        "id": c.id,
        "email": c.email,
        "source": c.source,
        "source_url": c.source_url,
        "contact_type": c.contact_type,
        "rank_score": c.rank_score,
        "syntax_valid": c.syntax_valid,
        "is_disposable": c.is_disposable,
        "mx_valid": c.mx_valid,
        "mx_status_label": cons["mx_label"],
        "mx_hosts": c.mx_hosts_json or [],
        "verification_status": c.verification_status,
        "email_status": c.email_status or "UNVERIFIED",
        "is_verified_business_email": cons["is_verified_business_email"],
        "email_verification_label": cons["label"],
        "email_verification_tone": cons["tone"],
        "ownership_confidence": c.ownership_confidence,
        "evidence_note": c.evidence_note,
        "verification_tier": tier["tier"],
        "verification_label": tier["label"],
        "verification_note": tier["note"],
        "safe_for_auto_send": tier["safe_for_auto_send"],
        "is_primary": c.is_primary,
        "verified_at": c.verified_at.isoformat() if c.verified_at else None,
    }


def _serialize_campaign(
    c: Campaign,
    lead_count: int = 0,
    *,
    protected_count: int = 0,
    draft_count: int = 0,
    approved_active_count: int = 0,
) -> dict[str, Any]:
    unapproved_count = max(0, int(lead_count) - int(protected_count))
    return {
        "id": c.id,
        "name": c.name,
        "country_code": c.country_code,
        "city": c.city,
        "city_preset_key": c.city_preset_key,
        "timezone": c.timezone,
        "niche_key": c.niche_key,
        "sources": c.sources_json,
        "daily_cap": c.daily_cap,
        "review_mode": c.review_mode,
        "status": c.status,
        "lead_count": lead_count,
        "protected_count": protected_count,
        "unapproved_count": unapproved_count,
        "draft_count": draft_count,
        "approved_active_count": approved_active_count,
        "last_scan_at": c.last_scan_at.isoformat() if c.last_scan_at else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


def _serialize_lead(
    lead: Lead,
    primary_email: str | None = None,
    *,
    primary_contact: Contact | None = None,
) -> dict[str, Any]:
    sit_code, sit_label = classify_lead_situation(lead)
    quality_flags = get_lead_quality_flags(lead, recipient_email=primary_email)
    meta = lead.metadata_json or {}
    qualification = meta.get("qualification") or build_qualification_breakdown(
        lead, primary_contact=primary_contact
    )
    ver_tier = (
        describe_contact_verification_tier(primary_contact, lead.root_domain)
        if primary_contact is not None
        else None
    )
    if "whatsapp_capable" in meta:
        wa_capable = bool(meta.get("whatsapp_capable"))
        wa_status = str(meta.get("whatsapp_status") or "no_phone")
        wa_e164 = meta.get("whatsapp_e164")
        wa_url = meta.get("whatsapp_url")
    else:
        ver = classify_phone_for_whatsapp(
            lead.phone,
            lead.country_code,
            explicit_wa_digits=meta.get("whatsapp_explicit_digits"),
        )
        wa_capable = ver.whatsapp_capable
        wa_status = ver.status
        wa_e164 = ver.e164_digits if ver.whatsapp_capable else None
        wa_url = ver.wa_url if ver.whatsapp_capable else None
    return {
        "id": lead.id,
        "campaign_id": lead.campaign_id,
        "business_name": lead.business_name,
        "niche_key": lead.niche_key,
        "city": lead.city,
        "region": lead.region,
        "country_code": lead.country_code,
        "timezone": lead.timezone,
        "address": lead.address,
        "phone": lead.phone,
        "website_url": lead.website_url,
        "root_domain": lead.root_domain,
        "social_url": lead.social_url,
        "primary_email": primary_email,
        "source": lead.source,
        "status": lead.status,
        "need_score": lead.need_score,
        "need_bucket": lead.need_bucket,
        "identity_status": lead.identity_status or "UNVERIFIED",
        "identity_confidence": lead.identity_confidence,
        "identity_evidence": meta.get("identity_evidence") or [],
        "identity_conflicts": meta.get("identity_conflicts") or [],
        "qualification_label": lead.qualification_label or (
            lead.need_bucket.upper() if lead.need_bucket else "NEEDS_REVIEW"
        ),
        "qualification_reason": lead.qualification_reason,
        "website_status": (lead.audit.website_status if lead.audit else meta.get("website_status")) or ("NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN"),
        "existence_status": (lead.audit.existence_status if lead.audit else meta.get("existence_status")) or (lead.discovery_status or "UNKNOWN"),
        "availability_status": (lead.audit.availability_status if lead.audit else meta.get("availability_status")) or "UNKNOWN",
        "opportunity_type": (lead.audit.opportunity_type if lead.audit else meta.get("opportunity_type")) or lead.opportunity_type,
        "opportunity_notes": meta.get("opportunity_notes") or [],
        "detected_language": (lead.audit.detected_language if lead.audit else meta.get("detected_language")) or lead.preferred_language,
        "detected_language_name": meta.get("detected_language_name"),
        "services_found": meta.get("services_found") or [],
        "pages_inspected": (lead.audit.pages_inspected_json if lead.audit else meta.get("pages_inspected")) or [],
        "discovery_report": meta.get("discovery_report"),
        "pipeline_stages": meta.get("pipeline_stages") or {},
        "situation_code": sit_code,
        "situation_label": sit_label,
        "quality_flags": quality_flags,
        "google_rating": meta.get("google_rating"),
        "google_review_count": meta.get("google_review_count"),
        "google_maps_url": meta.get("google_maps_url"),
        "whatsapp_capable": wa_capable,
        "whatsapp_status": wa_status,
        "whatsapp_e164": wa_e164,
        "whatsapp_url": wa_url,
        "email_opens": int(meta.get("email_opens") or 0),
        "human_opens": int(meta.get("human_opens") or 0),
        "hot_opener": bool(meta.get("hot_opener")),
        "decision_maker_name": meta.get("decision_maker_name"),
        "first_opened_at": meta.get("first_opened_at"),
        "last_opened_at": meta.get("last_opened_at"),
        "last_open_client": meta.get("last_open_client"),
        "call_dm_only": lead.call_dm_only,
        "qualification": qualification,
        "verification_tier": ver_tier["tier"] if ver_tier else None,
        "verification_label": ver_tier["label"] if ver_tier else None,
        "created_at": lead.created_at.isoformat() if lead.created_at else None,
    }


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Ensure SQLite schema and default settings exist on startup and manage Autopilot."""
    init_db()
    cfg = get_settings()
    start_loop = cfg.app_env != "test"
    if start_loop:
        if (
            cfg.is_sqlite
            and cfg.app_env not in ("production", "test")
            and cfg.cloud_sync_url.strip()
        ):
            session_factory = make_session_factory()
            with session_factory() as sync_db:
                if bool(get_runtime_setting(sync_db, "autopilot_auto_sync", True)):
                    try:
                        sync_result = await pull_snapshot_from_cloud(
                            sync_db,
                            cloud_url=cfg.cloud_sync_url.strip(),
                            password=cfg.cloud_sync_password.strip(),
                            sync_settings=False,
                            timeout_seconds=45.0,
                        )
                    except Exception:
                        logger.exception(
                            "Startup cloud sync failed; retaining the local snapshot."
                        )
                    else:
                        logger.info(
                            "Startup cloud sync completed: campaigns=%s leads=%s",
                            sync_result["pulled_campaigns"],
                            sync_result["pulled_leads"],
                        )
        autopilot_loop.start()
    try:
        yield
    finally:
        if start_loop:
            await autopilot_loop.stop()


def create_app() -> FastAPI:
    """Construct the FastAPI application instance."""
    settings = get_settings()
    app = FastAPI(
        title="Mhide Client Acquisition Engine",
        version=__version__,
        description=(
            "Autonomous zero-cost-to-start international website client discovery, "
            "audit, verification, and deliverability-safe outreach system."
        ),
        lifespan=lifespan,
    )

    web_dir = Path(__file__).parent / "web"
    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    # Cloud passcode protection (fail-closed in production if DASHBOARD_PASSWORD is missing)
    def _auth_token(secret: str) -> str:
        import hashlib

        return hashlib.sha256(f"mhide-outreach::{secret}".encode("utf-8")).hexdigest()

    recent_owner_ips: list[str] = []

    def _client_ip(request: Request) -> str:
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            return xff.split(",", 1)[0].strip()
        return (request.client.host if request.client else "").strip()

    def _record_owner_ip(request: Request) -> None:
        ip = _client_ip(request)
        if not ip:
            return
        if ip in recent_owner_ips:
            recent_owner_ips.remove(ip)
        recent_owner_ips.append(ip)
        if len(recent_owner_ips) > 12:
            del recent_owner_ips[:-12]

    @app.middleware("http")
    async def dashboard_password_gate(request: Request, call_next: Any):
        cfg = get_settings()
        pw = (cfg.dashboard_password or "").strip()
        path = request.url.path

        # Public health checks, signed open-pixel tracking, live audit pages & Telegram HUD webhook remain reachable
        if (
            path in ("/health", "/healthz")
            or path.startswith("/t/o/")
            or path.startswith("/audit/")
            or path.startswith("/telegram/webhook/")
        ):
            return await call_next(request)

        if not pw:
            if cfg.app_env == "production":
                if path == "/":
                    return HTMLResponse(
                        """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8" />
                        <meta name="viewport" content="width=device-width, initial-scale=1.0" />
                        <title>Mhide Outreach · Security Configuration Required</title>
                        <style>body{margin:0;min-height:100vh;display:grid;place-items:center;background:#070b14;color:#eef2ff;font-family:-apple-system,BlinkMacSystemFont,Inter,sans-serif;padding:20px;}
                        .box{width:min(440px,100%);background:#101727;border:1px solid rgba(239,68,68,.45);border-radius:16px;padding:24px;}
                        h1{margin:0 0 8px;font-size:19px;color:#fca5a5;} p{margin:0;color:#cbd5e1;font-size:13.5px;line-height:1.55;}</style></head>
                        <body><div class="box"><h1>Production Passcode Required</h1>
                        <p>Set <code>DASHBOARD_PASSWORD</code> in your production environment variables to unlock the Mhide Outreach dashboard and API.</p></div></body></html>""",
                        status_code=503,
                    )
                return JSONResponse(
                    {
                        "detail": "DASHBOARD_PASSWORD must be configured when APP_ENV=production."
                    },
                    status_code=503,
                )
            return await call_next(request)

        if path in ("/auth/login", "/auth/logout") or path.startswith("/static/"):
            return await call_next(request)

        cookie_val = request.cookies.get("mhide_auth", "")
        expected_tok = _auth_token(pw)
        if cookie_val and hmac.compare_digest(cookie_val, expected_tok):
            _record_owner_ip(request)
            return await call_next(request)

        header_pw = request.headers.get("x-dashboard-password", "").strip()
        if header_pw and hmac.compare_digest(header_pw, pw):
            _record_owner_ip(request)
            return await call_next(request)

        if path == "/":
            return HTMLResponse(
                """<!DOCTYPE html><html lang="en"><head>
                <meta charset="UTF-8" />
                <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
                <title>Mhide Outreach · Unlock</title>
                <style>
                  body{margin:0;min-height:100vh;display:grid;place-items:center;background:#070b14;color:#eef2ff;font-family:-apple-system,BlinkMacSystemFont,Inter,sans-serif;padding:20px;}
                  .box{width:min(380px,100%);background:#101727;border:1px solid rgba(148,163,184,0.25);border-radius:16px;padding:26px 22px;box-shadow:0 20px 50px rgba(0,0,0,.5);}
                  h1{margin:0 0 6px;font-size:20px;} p{margin:0 0 18px;color:#94a3b8;font-size:13px;}
                  input{width:100%;box-sizing:border-box;padding:12px 14px;border-radius:10px;border:1px solid rgba(148,163,184,.28);background:#141d31;color:#fff;font-size:16px;margin-bottom:12px;}
                  button{width:100%;padding:12px;border:none;border-radius:10px;background:linear-gradient(135deg,#5b8cff,#8b5cf6);color:#fff;font-size:15px;font-weight:600;cursor:pointer;}
                  .err{color:#fca5a5;font-size:12.5px;margin-top:10px;min-height:18px;}
                </style></head><body>
                <form class="box" id="f">
                  <h1>Mhide Outreach</h1>
                  <p>Enter your dashboard passcode to continue.</p>
                  <input id="pw" type="password" placeholder="Passcode" autocomplete="current-password" required autofocus />
                  <button type="submit">Unlock Dashboard</button>
                  <div class="err" id="err"></div>
                </form>
                <script>
                  document.getElementById('f').addEventListener('submit', async (e) => {
                    e.preventDefault();
                    const r = await fetch('/auth/login', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({password: document.getElementById('pw').value})});
                    if (r.ok) location.reload();
                    else document.getElementById('err').textContent = 'Incorrect passcode.';
                  });
                </script></body></html>""",
                status_code=401,
            )
        return JSONResponse({"detail": "Authentication required."}, status_code=401)

    @app.post("/auth/login", tags=["system"])
    def dashboard_login(payload: DashboardLoginRequest) -> JSONResponse:
        cfg = get_settings()
        pw = (cfg.dashboard_password or "").strip()
        if not pw and cfg.app_env == "production":
            raise HTTPException(
                status_code=503,
                detail="DASHBOARD_PASSWORD must be configured when APP_ENV=production.",
            )
        submitted = (payload.password or "").strip()
        if not pw or hmac.compare_digest(submitted, pw):
            resp = JSONResponse({"ok": True})
            if pw:
                resp.set_cookie(
                    "mhide_auth",
                    _auth_token(pw),
                    httponly=True,
                    secure=(cfg.app_env == "production"),
                    samesite="lax",
                    max_age=60 * 60 * 24 * 30,
                )
            return resp
        raise HTTPException(status_code=401, detail="Incorrect passcode.")

    @app.post("/auth/logout", tags=["system"])
    def dashboard_logout() -> JSONResponse:
        resp = JSONResponse({"ok": True})
        resp.delete_cookie("mhide_auth")
        return resp

    @app.get("/", include_in_schema=False)
    def serve_dashboard() -> FileResponse:
        index_path = web_dir / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="Dashboard UI not built.")
        return FileResponse(str(index_path))

    @app.get("/t/o/{token_gif}", include_in_schema=False)
    def track_email_open_pixel(
        token_gif: str,
        request: Request,
        db: Session = Depends(get_db),
    ) -> Response:
        """Serve 1x1 transparent GIF and record verified client email opens."""
        from datetime import datetime, timedelta, timezone

        pixel_headers = {
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        }
        cfg = get_settings()
        msg_id = verify_open_pixel_token(token_gif, settings=cfg)
        if msg_id is None:
            return Response(content=TRANSPARENT_1X1_GIF, media_type="image/gif", headers=pixel_headers)

        msg = db.get(Message, msg_id)
        if msg is None or msg.direction != "out":
            return Response(content=TRANSPARENT_1X1_GIF, media_type="image/gif", headers=pixel_headers)

        now = datetime.now(timezone.utc)
        # Ignore self-opens from Mhide's own recent authenticated Mac/iPhone IP!
        req_ip = _client_ip(request)
        if req_ip and req_ip in recent_owner_ips:
            return Response(content=TRANSPARENT_1X1_GIF, media_type="image/gif", headers=pixel_headers)

        # Anti-false-positive guard: ignore immediate automated gateway/Sent-folder prefetches (<120s after send)
        if msg.sent_at is not None:
            sent_dt = msg.sent_at if msg.sent_at.tzinfo else msg.sent_at.replace(tzinfo=timezone.utc)
            if (now - sent_dt).total_seconds() < 120:
                return Response(content=TRANSPARENT_1X1_GIF, media_type="image/gif", headers=pixel_headers)

        lead = db.get(Lead, msg.lead_id)
        if lead is None:
            return Response(content=TRANSPARENT_1X1_GIF, media_type="image/gif", headers=pixel_headers)

        ua = request.headers.get("user-agent", "")
        client_label, is_auto_proxy = classify_open_user_agent_detailed(ua)
        meta = dict(lead.metadata_json or {})
        opens = int(meta.get("email_opens") or 0) + 1
        human_opens = int(meta.get("human_opens") or 0) + (0 if is_auto_proxy else 1)
        meta["email_opens"] = opens
        meta["human_opens"] = human_opens
        if not meta.get("first_opened_at"):
            meta["first_opened_at"] = now.isoformat()
        meta["last_opened_at"] = now.isoformat()
        meta["last_open_client"] = client_label
        meta["last_opened_step"] = msg.step

        msg_opens = dict(meta.get("msg_opens") or {})
        msg_opens[str(msg.id)] = int(msg_opens.get(str(msg.id)) or 0) + 1
        meta["msg_opens"] = msg_opens

        # Hot-Open Escalation: only escalate on CONFIRMED non-proxy human opens (never single Sent-folder/proxy fetches!)
        if human_opens >= 2:
            meta["hot_opener"] = True
            seq = db.execute(select(Sequence).where(Sequence.lead_id == lead.id)).scalar_one_or_none()
            if seq is not None and seq.state == "active" and seq.next_send_at is not None:
                due_dt = seq.next_send_at if seq.next_send_at.tzinfo else seq.next_send_at.replace(tzinfo=timezone.utc)
                if (due_dt - now).total_seconds() > 12 * 3600:
                    from app.services.scheduler import next_window_start_utc

                    camp = db.get(Campaign, seq.campaign_id)
                    seq.next_send_at = next_window_start_utc(
                        now,
                        lead.timezone,
                        min_days_ahead=0,
                        allowed_weekdays=camp.send_weekdays_json if camp else None,
                        settings=cfg,
                    )

        # Alert ONLY on non-proxy confirmed opens (or strong repeat non-proxy opens), never on a single Gmail/Apple proxy fetch
        should_notify = (not is_auto_proxy and human_opens == 1 and not meta.get("last_open_tg_at"))
        if not is_auto_proxy and human_opens >= 3:
            last_tg_raw = meta.get("last_open_tg_at")
            if not last_tg_raw:
                should_notify = True
            else:
                try:
                    last_tg = datetime.fromisoformat(str(last_tg_raw))
                    if last_tg.tzinfo is None:
                        last_tg = last_tg.replace(tzinfo=timezone.utc)
                    if now - last_tg >= timedelta(minutes=15):
                        should_notify = True
                except ValueError:
                    should_notify = True
        if should_notify:
            meta["last_open_tg_at"] = now.isoformat()

        lead.metadata_json = meta
        contact = db.get(Contact, msg.contact_id) if msg.contact_id else None
        db.add(
            SendLog(
                log_date=now.strftime("%Y-%m-%d"),
                event_type="email_open",
                campaign_id=lead.campaign_id,
                lead_id=lead.id,
                message_id=msg.id,
                detail=f"Step {msg.step} opened ({opens}x via {client_label}) — {lead.business_name} ({lead.city})",
            )
        )
        db.commit()

        if should_notify:
            send_telegram_alert(
                format_email_open_alert(
                    business_name=lead.business_name,
                    city=lead.city,
                    to_email=contact.email if contact else "prospect",
                    step=msg.step,
                    subject=msg.subject,
                    open_count=opens,
                    client_label=client_label,
                ),
                db=db,
                settings=cfg,
            )

        return Response(content=TRANSPARENT_1X1_GIF, media_type="image/gif", headers=pixel_headers)

    @app.get("/overview", tags=["dashboard"])
    def dashboard_overview(db: Session = Depends(get_db)) -> dict[str, Any]:
        cfg = get_settings()
        rt = get_all_runtime_settings(db)
        tripped, bounce_rate = evaluate_bounce_circuit_breaker(db, settings=cfg)
        raw_cap = rt.get("daily_cap", cfg.default_daily_cap)
        daily_cap = cfg.effective_daily_cap(int(raw_cap))

        counts_row = db.execute(
            text(
                """
                SELECT
                  (SELECT COUNT(*) FROM campaigns WHERE status != 'archived') AS campaigns_count,
                  (SELECT COUNT(*) FROM leads) AS total_leads,
                  (SELECT COUNT(*) FROM leads WHERE need_bucket = 'hot') AS qualified_hot,
                  (SELECT COUNT(*) FROM leads WHERE need_bucket = 'warm') AS qualified_warm,
                  (SELECT COUNT(*) FROM leads WHERE need_bucket = 'skip' OR status = 'skipped') AS skipped_leads,
                  (SELECT COUNT(*) FROM leads WHERE call_dm_only = TRUE) AS call_dm_leads,
                  (SELECT COUNT(*) FROM leads WHERE status = 'replied') AS replied_leads,
                  (SELECT COUNT(*) FROM leads WHERE status = 'won') AS won_leads,
                  (SELECT COUNT(*) FROM leads WHERE status = 'bounced') AS bounced_leads,
                  (SELECT COUNT(*) FROM leads WHERE identity_status IN ('VERIFIED', 'LIKELY_MATCH')) AS verified_businesses,
                  (SELECT COUNT(*) FROM leads WHERE qualification_label = 'HOT') AS qual_hot,
                  (SELECT COUNT(*) FROM leads WHERE qualification_label = 'WARM') AS qual_warm,
                  (SELECT COUNT(*) FROM leads WHERE qualification_label = 'UNREACHABLE') AS qual_unreachable,
                  (SELECT COUNT(*) FROM leads WHERE qualification_label IN ('COLD', 'SKIP')) AS qual_cold,
                  (SELECT COUNT(*) FROM leads WHERE qualification_label = 'REJECTED') AS qual_rejected,
                  (SELECT COUNT(*) FROM leads WHERE qualification_label = 'NEEDS_REVIEW') AS qual_needs_review,
                  (SELECT COUNT(*) FROM website_audits WHERE website_status IN ('WORKING', 'WORKING_WITH_REDIRECT')) AS sites_working,
                  (SELECT COUNT(*) FROM website_audits WHERE website_status IN ('TEMPORARILY_UNAVAILABLE', 'CONNECTION_TIMEOUT')) AS sites_temp_unavailable,
                  (SELECT COUNT(*) FROM website_audits WHERE website_status = 'CONFIRMED_OFFLINE') AS sites_confirmed_offline,
                  (SELECT COUNT(*) FROM website_audits WHERE website_status = 'NO_WEBSITE_FOUND') AS sites_no_website,
                  (SELECT COUNT(*) FROM contacts WHERE is_primary = TRUE AND verification_status IN ('valid', 'unverified')) AS verified_contacts,
                  (SELECT COUNT(*) FROM contacts WHERE is_primary = TRUE AND email_status = 'VERIFIED_PUBLIC_BUSINESS_EMAIL') AS verified_public_emails,
                  (SELECT COUNT(*) FROM contacts WHERE is_primary = TRUE AND email_status IN ('UNVERIFIED', 'MX_AVAILABLE_UNCONFIRMED_MAILBOX')) AS unverified_emails,
                  (SELECT COUNT(*) FROM sequences WHERE state = 'draft') AS drafts_waiting,
                  (SELECT COUNT(*) FROM sequences WHERE state IN ('approved', 'active')) AS approved_ready,
                  (SELECT COUNT(*) FROM messages WHERE direction = 'out' AND status = 'sent') AS sent_total,
                  (SELECT COUNT(*) FROM messages WHERE direction = 'out' AND status = 'sent' AND dry_run = FALSE) AS real_sent,
                  (SELECT COUNT(DISTINCT lead_id) FROM send_logs WHERE event_type = 'email_open') AS opened_leads,
                  (SELECT COUNT(*) FROM send_logs WHERE event_type = 'email_open') AS total_opens,
                  (SELECT COUNT(*) FROM suppression_list) AS suppression_count
                """
            )
        ).mappings().one()

        campaigns_count = int(counts_row["campaigns_count"] or 0)
        total_leads = int(counts_row["total_leads"] or 0)
        qualified_hot = int(counts_row["qualified_hot"] or 0)
        qualified_warm = int(counts_row["qualified_warm"] or 0)
        skipped_leads = int(counts_row["skipped_leads"] or 0)
        call_dm_leads = int(counts_row["call_dm_leads"] or 0)
        replied_leads = int(counts_row["replied_leads"] or 0)
        won_leads = int(counts_row["won_leads"] or 0)
        bounced_leads = int(counts_row["bounced_leads"] or 0)
        verified_contacts = int(counts_row["verified_contacts"] or 0)
        drafts_waiting = int(counts_row["drafts_waiting"] or 0)
        approved_ready = int(counts_row["approved_ready"] or 0)
        sent_total = int(counts_row["sent_total"] or 0)
        real_sent = int(counts_row["real_sent"] or 0)
        opened_leads = int(counts_row["opened_leads"] or 0)
        total_opens = int(counts_row["total_opens"] or 0)
        suppression_count = int(counts_row["suppression_count"] or 0)

        logs = (
            db.execute(select(SendLog).order_by(SendLog.id.desc()).limit(20))
            .scalars()
            .all()
        )

        # Surface live Warm Prospect Signals: prospects who viewed Mhide's Audit Page or opened emails!
        warm_signals: list[dict[str, Any]] = []
        try:
            warm_log_rows = (
                db.execute(
                    select(SendLog)
                    .where(SendLog.event_type.in_(("audit_view", "email_open")))
                    .order_by(SendLog.id.desc())
                    .limit(40)
                )
                .scalars()
                .all()
            )
            seen_warm_names: set[str] = set()
            for wl in warm_log_rows:
                lead_obj: Lead | None = db.get(Lead, wl.lead_id) if wl.lead_id else None
                if lead_obj is None and wl.detail:
                    # Fallback parse for audit_view logs written as "{Name} ({City}) viewed live Audit Page (#N)"
                    m_name = wl.detail.split(" (", 1)[0].strip()
                    if m_name:
                        lead_obj = (
                            db.execute(
                                select(Lead)
                                .where(func.lower(Lead.business_name) == m_name.lower())
                                .limit(1)
                            )
                            .scalars()
                            .first()
                        )
                if lead_obj is None:
                    continue
                key_low = f"{lead_obj.id}"
                if key_low in seen_warm_names:
                    continue
                seen_warm_names.add(key_low)
                if lead_obj.status in ("replied", "won", "bounced", "suppressed"):
                    continue

                lmeta = lead_obj.metadata_json or {}
                audit_views = int(lmeta.get("audit_page_views") or (1 if wl.event_type == "audit_view" else 0))
                email_opens = int(lmeta.get("human_opens") or lmeta.get("email_opens") or (1 if wl.event_type == "email_open" else 0))
                prim_c = (
                    db.execute(
                        select(Contact)
                        .where(Contact.lead_id == lead_obj.id, Contact.is_primary.is_(True))
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                wa_info = evaluate_lead_free_channels(lead_obj)
                followup_msg = (
                    f"Hi {lead_obj.business_name} team — quick follow-up from Mhide (web & mobile app developer) on the 1-page review I sent over earlier. "
                    f"Happy to answer any questions or walk through a simple flat-quote plan whenever convenient!"
                )
                wa_url = (
                    build_whatsapp_send_url(wa_info.get("whatsapp_e164"), followup_msg)
                    if wa_info.get("whatsapp_capable")
                    else None
                )
                sig_parts: list[str] = []
                if audit_views > 0:
                    sig_parts.append(f"Viewed Audit {audit_views}x")
                if email_opens > 0:
                    sig_parts.append(f"Opened Email {email_opens}x")
                warm_signals.append(
                    {
                        "lead_id": lead_obj.id,
                        "business_name": lead_obj.business_name,
                        "city": lead_obj.city,
                        "country_code": lead_obj.country_code,
                        "primary_email": prim_c.email if prim_c else None,
                        "whatsapp_url": wa_url,
                        "audit_views": audit_views,
                        "email_opens": email_opens,
                        "signal_label": " · ".join(sig_parts) or "Engaged recently",
                        "engaged_at": wl.created_at.isoformat() if wl.created_at else None,
                        "suggested_followup": followup_msg,
                    }
                )
                if len(warm_signals) >= 6:
                    break
        except Exception:
            logger.debug("Warm signal aggregation skipped", exc_info=True)

        from app.adapters.search_api import SearchAPIAdapter

        from app.services.mailboxes import extras_capacity, mailbox_status

        extra_cap = extras_capacity(db, cfg)
        combined_cap = daily_cap + extra_cap
        mb_list = mailbox_status(db, cfg)
        return {
            "status": {
                "dry_run": bool(rt.get("dry_run", cfg.dry_run)),
                "review_mode": bool(rt.get("review_mode", cfg.review_mode)),
                "global_pause": bool(rt.get("global_pause", False)),
                "pause_dentists": bool(rt.get("pause_dentists", True)),
                "circuit_breaker_tripped": bool(rt.get("circuit_breaker_tripped", tripped)),
                "circuit_breaker_reason": str(rt.get("circuit_breaker_reason", "")),
                "sent_today": count_sent_today(db),
                "daily_cap": combined_cap,
                "primary_daily_cap": daily_cap,
                "extra_mailboxes_cap": extra_cap,
                "active_mailbox_count": sum(1 for m in mb_list if m["enabled"]),
                "hard_daily_ceiling": cfg.hard_daily_ceiling + extra_cap,
                "bounce_rate": round(bounce_rate, 4),
                "sender_email": cfg.sender_email,
                "is_gmail_address": cfg.is_gmail_address,
                "smtp_configured": GmailSMTPAdapter(settings=cfg).is_configured,
                "llm_provider": cfg.llm_provider,
                "llm_model": cfg.llm_model or ("gemini-3-flash-preview" if cfg.llm_provider == "gemini" else ""),
                "gemini_configured": bool(cfg.gemini_api_key.strip()),
                "places_api_configured": bool(cfg.google_places_api_key.strip()),
                "search_api_configured": SearchAPIAdapter(settings=cfg).is_configured,
                "telegram_configured": bool(cfg.telegram_bot_token.strip()),
                "telegram_chat_linked": bool(
                    (cfg.telegram_chat_id or "").strip()
                    or str(rt.get("telegram_chat_id", "")).strip()
                ),
                "cloud_sync_configured": bool(cfg.cloud_sync_url.strip()),
                "cloud_sync_url": cfg.cloud_sync_url.strip(),
                "shared_postgres_active": not cfg.is_sqlite,
                "open_tracking_enabled": bool(rt.get("open_tracking_enabled", False)),
                "open_tracking_mode": str(rt.get("open_tracking_mode", "off") or "off"),
                "offer_summary": normalize_offer_summary(
                    str(rt.get("offer_summary", DEFAULT_OFFER_SUMMARY) or "")
                ),
                "autopilot_auto_sync": bool(rt.get("autopilot_auto_sync", True)),
                "public_base_url": cfg.public_base_url,
                "phone_url": (
                    f"http://{lan_ip}:{cfg.port}"
                    if cfg.app_env != "production" and (lan_ip := _detect_lan_ip())
                    else None
                ),
            },
            "autopilot": get_autopilot_status(db, settings=cfg, runtime_map=rt),
            "warmup": {
                **get_warmup_recommendation(real_sent, cfg.is_gmail_address),
                "real_sent_total": real_sent,
            },
            "funnel": {
                "campaigns": campaigns_count,
                "found": total_leads,
                "hot": qualified_hot,
                "warm": qualified_warm,
                "skipped": skipped_leads,
                "verified_emails": verified_contacts,
                "call_dm_only": call_dm_leads,
                "drafts_waiting": drafts_waiting,
                "approved_active": approved_ready,
                "sent_total": sent_total,
                "opened_leads": opened_leads,
                "total_opens": total_opens,
                "replied": replied_leads,
                "won": won_leads,
                "bounced": bounced_leads,
                "suppressed": suppression_count,
            },
            "accuracy_metrics": {
                "verified_businesses": int(counts_row["verified_businesses"] or 0),
                "sites_working": int(counts_row["sites_working"] or 0),
                "sites_temp_unavailable": int(counts_row["sites_temp_unavailable"] or 0),
                "sites_confirmed_offline": int(counts_row["sites_confirmed_offline"] or 0),
                "sites_no_website": int(counts_row["sites_no_website"] or 0),
                "verified_public_emails": int(counts_row["verified_public_emails"] or 0),
                "unverified_emails": int(counts_row["unverified_emails"] or 0),
                "qual_hot": int(counts_row["qual_hot"] or 0),
                "qual_warm": int(counts_row["qual_warm"] or 0),
                "qual_unreachable": int(counts_row["qual_unreachable"] or 0),
                "qual_cold": int(counts_row["qual_cold"] or 0),
                "qual_rejected": int(counts_row["qual_rejected"] or 0),
                "qual_needs_review": int(counts_row["qual_needs_review"] or 0),
            },
            "warm_signals": warm_signals,
            "recent_logs": [
                {
                    "id": log.id,
                    "event_type": log.event_type,
                    "detail": log.detail,
                    "log_date": log.log_date,
                    "created_at": log.created_at.isoformat() if log.created_at else None,
                }
                for log in logs
            ],
        }

    @app.get("/leads", tags=["leads"])
    def list_all_leads(
        campaign_id: int | None = Query(default=None),
        has_email: bool | None = Query(default=None),
        call_dm_only: bool | None = Query(default=None),
        whatsapp_only: bool | None = Query(default=None),
        opened_only: bool | None = Query(default=None),
        hide_contacted: bool = Query(default=False),
        status: str | None = Query(default=None),
        need_bucket: str | None = Query(default=None),
        telemetry_filter: str | None = Query(default=None),
        sort: str | None = Query(default=None),
        q: str | None = Query(default=None),
        limit: int = Query(default=150, ge=1, le=500),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        stmt = select(Lead).options(joinedload(Lead.audit))
        if campaign_id is not None:
            stmt = stmt.where(Lead.campaign_id == campaign_id)
        if call_dm_only is not None:
            stmt = stmt.where(Lead.call_dm_only.is_(call_dm_only))
        if status:
            stmt = stmt.where(Lead.status == status)
        elif not telemetry_filter and not q:
            # Never pollute the operational Leads list with skipped, rejected, suppressed, or unverified-timeout/working sites
            # (while keeping leads that already have sent outreach history accessible).
            has_sent_msg = select(Message.lead_id).where(
                Message.direction == "out",
                Message.status == "sent",
            )
            timeout_or_waf_sites = select(WebsiteAudit.lead_id).where(
                WebsiteAudit.website_status.in_(
                    ("CONNECTION_TIMEOUT", "TEMPORARILY_UNAVAILABLE", "BOT_PROTECTED", "ACCESS_RESTRICTED")
                )
            )
            stmt = (
                stmt.where(
                    Lead.status.not_in(("skipped", "rejected", "suppressed"))
                    | Lead.id.in_(has_sent_msg)
                )
                .where((Lead.need_bucket != "skip") | Lead.id.in_(has_sent_msg))
                .where(Lead.id.notin_(timeout_or_waf_sites) | Lead.id.in_(has_sent_msg))
            )
            if hide_contacted and not opened_only:
                stmt = stmt.where(
                    Lead.status.not_in(("sent", "replied", "won", "bounced", "suppressed"))
                )
        elif hide_contacted and not opened_only and not telemetry_filter:
            stmt = stmt.where(
                Lead.status.not_in(("sent", "replied", "won", "bounced", "suppressed"))
            )
        if need_bucket:
            stmt = stmt.where(Lead.need_bucket == need_bucket)
        if telemetry_filter:
            tf = telemetry_filter.strip().lower()
            if tf == "verified_businesses":
                stmt = stmt.where(Lead.identity_status.in_(("VERIFIED", "LIKELY_MATCH")))
            elif tf == "sites_working":
                stmt = stmt.where(
                    Lead.id.in_(
                        select(WebsiteAudit.lead_id).where(
                            WebsiteAudit.website_status.in_(("WORKING", "WORKING_WITH_REDIRECT"))
                        )
                    )
                )
            elif tf == "sites_temp_unavailable":
                stmt = stmt.where(
                    Lead.id.in_(
                        select(WebsiteAudit.lead_id).where(
                            WebsiteAudit.website_status.in_(("TEMPORARILY_UNAVAILABLE", "CONNECTION_TIMEOUT"))
                        )
                    )
                )
            elif tf == "sites_confirmed_offline":
                stmt = stmt.where(
                    Lead.id.in_(
                        select(WebsiteAudit.lead_id).where(
                            WebsiteAudit.website_status == "CONFIRMED_OFFLINE"
                        )
                    )
                )
            elif tf == "sites_no_website":
                stmt = stmt.where(
                    Lead.id.in_(
                        select(WebsiteAudit.lead_id).where(
                            WebsiteAudit.website_status == "NO_WEBSITE_FOUND"
                        )
                    )
                )
            elif tf == "verified_public_emails":
                stmt = stmt.where(
                    Lead.id.in_(
                        select(Contact.lead_id).where(
                            Contact.is_primary.is_(True),
                            Contact.email_status == "VERIFIED_PUBLIC_BUSINESS_EMAIL",
                        )
                    )
                )
            elif tf == "unverified_emails":
                stmt = stmt.where(
                    Lead.id.in_(
                        select(Contact.lead_id).where(
                            Contact.is_primary.is_(True),
                            Contact.email_status.in_(("UNVERIFIED", "MX_AVAILABLE_UNCONFIRMED_MAILBOX")),
                        )
                    )
                )
            elif tf == "qual_hot":
                stmt = stmt.where(Lead.qualification_label == "HOT")
            elif tf == "qual_warm":
                stmt = stmt.where(Lead.qualification_label == "WARM")
            elif tf == "qual_unreachable":
                stmt = stmt.where(Lead.qualification_label == "UNREACHABLE")
            elif tf == "qual_cold":
                stmt = stmt.where(Lead.qualification_label.in_(("COLD", "SKIP")))
            elif tf == "qual_rejected":
                stmt = stmt.where(Lead.qualification_label == "REJECTED")
            elif tf == "qual_needs_review":
                stmt = stmt.where(Lead.qualification_label == "NEEDS_REVIEW")
        if q and q.strip():
            needle = f"%{q.strip().lower()}%"
            matching_lead_ids = select(Contact.lead_id).where(
                func.lower(Contact.email).like(needle)
            )
            stmt = stmt.where(
                or_(
                    func.lower(Lead.business_name).like(needle),
                    func.lower(Lead.city).like(needle),
                    func.lower(func.coalesce(Lead.root_domain, "")).like(needle),
                    func.lower(func.coalesce(Lead.phone, "")).like(needle),
                    func.lower(Lead.niche_key).like(needle),
                    Lead.id.in_(matching_lead_ids),
                )
            )
        if sort == "newest":
            stmt = stmt.order_by(Lead.id.desc()).limit(limit)
        else:
            stmt = stmt.order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc()).limit(limit)

        leads = db.execute(stmt).scalars().all()
        lead_ids = [lead.id for lead in leads]
        contact_map: dict[int, Contact] = {}
        real_sent_lead_ids: set[int] = set()
        protected_lead_ids: set[int] = set()
        if lead_ids:
            primary_contacts = (
                db.execute(
                    select(Contact).where(
                        Contact.lead_id.in_(lead_ids), Contact.is_primary.is_(True)
                    )
                )
                .scalars()
                .all()
            )
            contact_map = {c.lead_id: c for c in primary_contacts}
            real_sent_lead_ids = set(
                db.execute(
                    select(Message.lead_id)
                    .where(
                        Message.lead_id.in_(lead_ids),
                        Message.direction == "out",
                        Message.status == "sent",
                        Message.dry_run.is_(False),
                    )
                    .distinct()
                ).scalars()
            )
            protected_lead_ids = _get_protected_lead_ids(db, lead_ids=lead_ids)

        results = []
        for lead in leads:
            p_contact = contact_map.get(lead.id)
            primary_email = p_contact.email if p_contact else None
            ver_status = p_contact.verification_status if p_contact else None
            if has_email is True and not primary_email:
                continue
            if has_email is False and primary_email:
                continue
            item = _serialize_lead(
                lead, primary_email=primary_email, primary_contact=p_contact
            )
            if whatsapp_only is True and not item["whatsapp_capable"]:
                continue
            if opened_only is True and int(item.get("email_opens") or 0) <= 0:
                continue
            is_real_sent = lead.id in real_sent_lead_ids
            if hide_contacted and not status and not opened_only and is_real_sent:
                continue
            item["verification_status"] = ver_status
            item["real_email_sent"] = is_real_sent
            item["is_protected"] = lead.id in protected_lead_ids
            results.append(item)
        return results

    @app.post(
        "/campaigns/{campaign_id}/pipeline-jobs",
        tags=["campaigns"],
        status_code=202,
    )
    async def start_campaign_pipeline_job(
        campaign_id: int,
        payload: PipelineRunRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        campaign = db.get(Campaign, campaign_id)
        if campaign is None:
            raise HTTPException(
                status_code=404, detail=f"Campaign {campaign_id} not found."
            )
        req = payload or PipelineRunRequest()
        job = job_manager.create(
            kind="pipeline",
            title=f"Campaign pipeline · {campaign.name}",
            campaign_id=campaign_id,
            stages=[
                "Discovering businesses",
                "Auditing websites",
                "Enriching Google reviews",
                "Verifying email contacts",
                "Generating Gemini drafts",
            ],
        )
        session_factory = make_session_factory()

        async def run(progress: Any) -> dict[str, Any]:
            with session_factory() as job_db:
                progress(
                    percent=6,
                    stage_index=0,
                    stage_label="Discovering businesses",
                    detail=f"Searching {campaign.city} · {campaign.niche_key.replace('_', ' ')}",
                )
                discovery = await run_discovery(
                    job_db,
                    campaign_id,
                    limit=req.discover_limit,
                    use_cache=req.use_cache,
                )
                progress(
                    percent=22,
                    stage_index=1,
                    stage_label="Auditing websites",
                    detail=f"Found {discovery.inserted} new · starting website checks",
                )

                def _scan_prog(idx: int, total: int, name: str) -> None:
                    pct = 22 + int((idx / max(1, total)) * 22)
                    progress(
                        percent=pct,
                        stage_index=1,
                        stage_label="Auditing websites",
                        detail=f"Auditing {idx}/{total}: {name}",
                    )

                scan = await run_campaign_scan(
                    job_db,
                    campaign_id,
                    limit=req.discover_limit,
                    use_pagespeed=req.use_pagespeed,
                    progress_cb=_scan_prog,
                )
                progress(
                    percent=45,
                    stage_index=2,
                    stage_label="Enriching Google reviews",
                    detail=f"Audit complete ({scan.hot} hot) · pulling ratings & review signals",
                )

                def _rev_prog(idx: int, total: int, name: str) -> None:
                    pct = 45 + int((idx / max(1, total)) * 15)
                    progress(
                        percent=pct,
                        stage_index=2,
                        stage_label="Enriching Google reviews",
                        detail=f"Ratings {idx}/{total}: {name}",
                    )

                reviews = await run_campaign_places_enrichment(
                    job_db,
                    campaign_id,
                    limit=req.discover_limit,
                    progress_cb=_rev_prog,
                )
                progress(
                    percent=61,
                    stage_index=3,
                    stage_label="Verifying email contacts",
                    detail=f"Reviews enriched ({reviews.enriched}) · finding & MX-checking emails",
                )

                def _email_prog(idx: int, total: int, name: str) -> None:
                    pct = 61 + int((idx / max(1, total)) * 20)
                    progress(
                        percent=pct,
                        stage_index=3,
                        stage_label="Verifying email contacts",
                        detail=f"Checking emails {idx}/{total}: {name}",
                    )

                emails = await run_email_finding(
                    job_db,
                    campaign_id,
                    limit=req.discover_limit,
                    progress_cb=_email_prog,
                )
                progress(
                    percent=82,
                    stage_index=4,
                    stage_label="Generating Gemini drafts",
                    detail=(
                        f"{emails.leads_with_valid_email} valid contacts · "
                        "writing & linting 3-step emails"
                    ),
                )

                def _draft_prog(idx: int, total: int, name: str) -> None:
                    pct = 82 + int((idx / max(1, total)) * 17)
                    progress(
                        percent=pct,
                        stage_index=4,
                        stage_label="Generating Gemini drafts",
                        detail=f"Drafting {idx}/{total}: {name}",
                    )

                drafts = await generate_drafts_for_campaign(
                    job_db,
                    campaign_id,
                    limit=req.discover_limit,
                    progress_cb=_draft_prog,
                )
                return {
                    "discovery": discovery.to_dict(),
                    "scan": scan.to_dict(),
                    "reviews": reviews.to_dict(),
                    "emails": emails.to_dict(),
                    "drafts": drafts.to_dict(),
                }

        job_manager.launch(job, run)
        return {"job_id": job.id, "status": job.status}

    @app.post(
        "/campaigns/{campaign_id}/jobs/{step}",
        tags=["campaigns"],
        status_code=202,
    )
    async def start_campaign_step_job(
        campaign_id: int,
        step: str,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        campaign = db.get(Campaign, campaign_id)
        if campaign is None:
            raise HTTPException(
                status_code=404, detail=f"Campaign {campaign_id} not found."
            )
        step_map = {
            "discover": ("Discovering businesses", "discover"),
            "scan": ("Auditing websites", "scan"),
            "find-emails": ("Verifying email contacts", "find_emails"),
            "enrich-reviews": ("Fetching Google ratings & reviews", "enrich_reviews"),
            "generate-drafts": ("Generating draft sequences", "generate_drafts"),
        }
        if step not in step_map:
            raise HTTPException(status_code=400, detail=f"Unknown step '{step}'.")
        label, kind = step_map[step]
        job = job_manager.create(
            kind=kind,
            title=f"{label} · {campaign.name}",
            campaign_id=campaign_id,
            stages=[label],
        )
        session_factory = make_session_factory()

        async def run_step_job(progress: Any) -> dict[str, Any]:
            with session_factory() as job_db:
                def _cb(idx: int, total: int, name: str) -> None:
                    pct = 10 + int((idx / max(1, total)) * 88)
                    progress(percent=pct, stage_index=0, stage_label=label, detail=f"{idx}/{total}: {name}")

                progress(percent=10, stage_index=0, stage_label=label, detail="Starting…")
                if step == "discover":
                    res = await run_discovery(job_db, campaign_id, limit=30, use_cache=True)
                    return res.to_dict()
                if step == "scan":
                    res = await run_campaign_scan(job_db, campaign_id, limit=30, progress_cb=_cb)
                    return res.to_dict()
                if step == "find-emails":
                    res = await run_email_finding(job_db, campaign_id, limit=30, progress_cb=_cb)
                    return res.to_dict()
                if step == "enrich-reviews":
                    res = await run_campaign_places_enrichment(job_db, campaign_id, limit=25, progress_cb=_cb)
                    return res.to_dict()
                res = await generate_drafts_for_campaign(job_db, campaign_id, limit=30, progress_cb=_cb)
                return res.to_dict()

        job_manager.launch(job, run_step_job)
        return {"job_id": job.id, "status": job.status}

    @app.get("/jobs", tags=["dashboard"])
    def list_recent_jobs(limit: int = Query(default=15, ge=1, le=50)) -> list[dict[str, Any]]:
        return job_manager.list_recent(limit=limit)

    @app.get("/jobs/{job_id}", tags=["dashboard"])
    def get_background_job(job_id: str) -> dict[str, Any]:
        job = job_manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job {job_id} not found.")
        return job.to_dict()

    @app.get("/search", tags=["dashboard"])
    def global_search(
        q: str = Query(min_length=1, max_length=120),
        include_contacted: bool = Query(default=False),
        limit: int = Query(default=12, ge=1, le=50),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        term = q.strip().lower()
        needle = f"%{term}%"

        matching_campaigns = (
            db.execute(
                select(Campaign)
                .where(
                    or_(
                        func.lower(Campaign.name).like(needle),
                        func.lower(Campaign.city).like(needle),
                        func.lower(Campaign.niche_key).like(needle),
                    )
                )
                .order_by(Campaign.id.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )

        contact_lead_ids = select(Contact.lead_id).where(
            func.lower(Contact.email).like(needle)
        )
        lead_search_stmt = select(Lead).where(
            or_(
                func.lower(Lead.business_name).like(needle),
                func.lower(Lead.city).like(needle),
                func.lower(func.coalesce(Lead.root_domain, "")).like(needle),
                func.lower(func.coalesce(Lead.phone, "")).like(needle),
                func.lower(Lead.niche_key).like(needle),
                func.lower(Lead.status).like(needle),
                Lead.id.in_(contact_lead_ids),
            )
        )
        if not include_contacted and term not in ("sent", "replied", "won", "bounced", "suppressed", "skipped"):
            lead_search_stmt = lead_search_stmt.where(
                Lead.status.not_in(("sent", "replied", "won", "bounced", "suppressed", "skipped"))
            )
        matching_leads = (
            db.execute(
                lead_search_stmt
                .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )
        lead_ids = [l.id for l in matching_leads]
        emails_by_lead: dict[int, str] = {}
        if lead_ids:
            for lid, em in db.execute(
                select(Contact.lead_id, Contact.email).where(
                    Contact.lead_id.in_(lead_ids), Contact.is_primary.is_(True)
                )
            ).all():
                emails_by_lead[lid] = em

        matching_replies = (
            db.execute(
                select(Message)
                .where(
                    Message.direction == "in",
                    or_(
                        func.lower(Message.subject).like(needle),
                        func.lower(Message.body).like(needle),
                    ),
                )
                .order_by(Message.id.desc())
                .limit(limit)
            )
            .scalars()
            .all()
        )

        return {
            "query": q.strip(),
            "campaigns": [
                {"id": c.id, "name": c.name, "city": c.city, "country_code": c.country_code}
                for c in matching_campaigns
            ],
            "leads": [
                {
                    "id": l.id,
                    "business_name": l.business_name,
                    "city": l.city,
                    "country_code": l.country_code,
                    "need_score": l.need_score,
                    "need_bucket": l.need_bucket,
                    "status": l.status,
                    "primary_email": emails_by_lead.get(l.id),
                }
                for l in matching_leads
            ],
            "replies": [
                {
                    "id": m.id,
                    "lead_id": m.lead_id,
                    "subject": m.subject,
                    "sentiment": m.sentiment,
                }
                for m in matching_replies
            ],
        }

    @app.post("/campaigns/{campaign_id}/run-pipeline", tags=["campaigns"])
    async def run_full_campaign_pipeline(
        campaign_id: int,
        payload: PipelineRunRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        req = payload or PipelineRunRequest()
        try:
            d_sum = await run_discovery(
                db, campaign_id, limit=req.discover_limit, use_cache=req.use_cache
            )
            s_sum = await run_campaign_scan(
                db, campaign_id, limit=req.discover_limit, use_pagespeed=req.use_pagespeed
            )
            r_sum = await run_campaign_places_enrichment(
                db, campaign_id, limit=req.discover_limit
            )
            e_sum = await run_email_finding(
                db, campaign_id, limit=req.discover_limit
            )
            c_sum = await generate_drafts_for_campaign(
                db, campaign_id, limit=req.discover_limit
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        return {
            "discovery": d_sum.to_dict(),
            "scan": s_sum.to_dict(),
            "reviews": r_sum.to_dict(),
            "emails": e_sum.to_dict(),
            "drafts": c_sum.to_dict(),
        }

    @app.get("/export/leads.csv", tags=["safety"])
    def export_leads_csv(db: Session = Depends(get_db)) -> StreamingResponse:
        leads = db.execute(
            select(Lead).order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
        ).scalars().all()
        contacts = {
            lid: (em, vs)
            for lid, em, vs in db.execute(
                select(Contact.lead_id, Contact.email, Contact.verification_status).where(
                    Contact.is_primary.is_(True)
                )
            ).all()
        }

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "id", "campaign_id", "business_name", "niche", "city", "country",
            "timezone", "website_url", "social_url", "phone", "primary_email",
            "email_status", "need_score", "need_bucket", "status", "call_dm_only",
            "audit_reasons",
        ])
        for lead in leads:
            em, vs = contacts.get(lead.id, ("", ""))
            reasons = " | ".join(lead.audit.reasons_json) if (lead.audit and lead.audit.reasons_json) else ""
            writer.writerow([
                lead.id, lead.campaign_id, lead.business_name, lead.niche_key,
                lead.city, lead.country_code, lead.timezone, lead.website_url or "",
                lead.social_url or "", lead.phone or "", em, vs,
                lead.need_score if lead.need_score is not None else "",
                lead.need_bucket, lead.status, lead.call_dm_only, reasons,
            ])
        buf.seek(0)
        return StreamingResponse(
            iter([buf.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="mhide_leads_backup.csv"'},
        )

    _health_cache: dict[str, Any] = {"ts": 0.0, "db": None}
    _autopilot_run_lock = threading.Lock()

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon_empty() -> Response:
        return Response(status_code=204)

    @app.get("/healthz", tags=["system"])
    def healthz() -> dict[str, Any]:
        """Instant non-blocking liveness probe (<2ms) for Render health checks."""
        return {"status": "ok", "version": __version__}

    @app.get("/health", tags=["system"])
    def health(deep: bool = Query(default=False)) -> dict[str, Any]:
        from app.adapters.search_api import SearchAPIAdapter

        cfg = get_settings()
        # In production, avoid running 10-table COUNT(*) on every 5-second Render health probe;
        # use a 60s cached diagnostic snapshot (or force live query with ?deep=1).
        now_m = time.monotonic()
        if deep or cfg.app_env == "test":
            db_info = get_db_diagnostics()
            _health_cache["db"] = db_info
            _health_cache["ts"] = now_m
        elif _health_cache["db"] is not None and (now_m - float(_health_cache["ts"])) < 60.0:
            db_info = _health_cache["db"]
        else:
            db_info = {"dialect": "postgresql" if not cfg.is_sqlite else "sqlite", "cached": True}
            if _health_cache["db"] is None:
                def _bg_refresh_diag() -> None:
                    try:
                        _health_cache["db"] = get_db_diagnostics()
                        _health_cache["ts"] = time.monotonic()
                    except Exception:
                        pass

                threading.Thread(target=_bg_refresh_diag, daemon=True).start()

        return {
            "status": "ok",
            "version": __version__,
            "app_env": cfg.app_env,
            "dry_run": cfg.dry_run,
            "review_mode": cfg.review_mode,
            "sender_email": cfg.sender_email,
            "is_gmail_address": cfg.is_gmail_address,
            "effective_daily_cap": cfg.effective_daily_cap(),
            "hard_daily_ceiling": cfg.hard_daily_ceiling,
            "mail_provider": cfg.mail_provider,
            "llm_provider": cfg.llm_provider,
            "search_api_configured": SearchAPIAdapter(settings=cfg).is_configured,
            "sync_supported": True,
            "database": db_info,
        }

    @app.get("/presets", tags=["config"])
    def presets() -> dict[str, Any]:
        data = list_presets()
        data["stream_presets"] = [
            {
                "key": "new_company_registry",
                "niche_key": "new_companies",
                "label": "Worldwide New Companies",
                "subtitle": "Newly incorporated service businesses with no website yet (FR, NO, UK, DE, US, AU, UAE, SG).",
                "best_channel": "Founder Email / Instagram / WhatsApp",
            },
            {
                "key": "web3_builder",
                "niche_key": "web3_builders",
                "label": "Web3 & Hackathon Builders",
                "subtitle": "ETHGlobal, Devfolio, DoraHacks finalists & protocols running on Linktree/Notion only.",
                "best_channel": "X / Telegram / Discord",
            },
            {
                "key": "linktree_brand",
                "niche_key": "linktree_brands",
                "label": "Bio / Ads-to-Linktree Brands",
                "subtitle": "High-ticket salons, med-spas, detailing & event brands sending traffic to bio links.",
                "best_channel": "Instagram / WhatsApp DM",
            },
            {
                "key": "indie_mvp",
                "niche_key": "indie_mvps",
                "label": "Startup & Indie MVPs",
                "subtitle": "Show HN & Indie Hackers launches needing landing-page polish or iOS companion apps.",
                "best_channel": "Founder DM / Email",
            },
        ]
        return data

    @app.post("/campaigns", tags=["campaigns"], status_code=201)
    def create_campaign(
        payload: CampaignCreateRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        cfg = get_settings()
        stream_meta: dict[str, tuple[str, str]] = {
            "new_company_registry": ("new_companies", "Worldwide New Companies"),
            "web3_builder": ("web3_builders", "Web3 & Hackathon Builders"),
            "linktree_brand": ("linktree_brands", "Bio / Ads-to-Linktree Brands"),
            "indie_mvp": ("indie_mvps", "Startup & Indie MVPs"),
        }
        niche_to_stream = {v[0]: k for k, v in stream_meta.items()}
        req_sources = [str(s).strip().lower() for s in (payload.sources or [])]
        matched_stream = next((s for s in req_sources if s in stream_meta), None) or niche_to_stream.get(
            (payload.niche_key or "").strip().lower()
        )
        if matched_stream:
            st_niche, st_label = stream_meta[matched_stream]
            campaign_name = payload.name or f"Global — {st_label}"
            daily_cap = cfg.effective_daily_cap(payload.daily_cap)
            review_mode = cfg.review_mode if payload.review_mode is None else payload.review_mode
            campaign = Campaign(
                name=campaign_name,
                country_code=(payload.country_code or "GL").upper(),
                city=(payload.city or "Global").strip(),
                city_preset_key=None,
                timezone=(payload.timezone or "UTC").strip(),
                niche_key=st_niche,
                sources_json=[matched_stream],
                daily_cap=daily_cap,
                review_mode=review_mode,
            )
            db.add(campaign)
            db.commit()
            db.refresh(campaign)
            return _serialize_campaign(campaign, lead_count=0)

        niche = get_niche_preset(payload.niche_key)
        if niche is None:
            raise HTTPException(
                status_code=400, detail=f"Unknown niche_key '{payload.niche_key}'."
            )

        city_preset = (
            get_city_preset(payload.city_preset_key)
            if payload.city_preset_key
            else None
        )
        if payload.city_preset_key and city_preset is None:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown city_preset_key '{payload.city_preset_key}'.",
            )

        if city_preset:
            country_code = city_preset.country_code
            city = city_preset.city
            tz = city_preset.timezone
        else:
            if not payload.country_code or not payload.city:
                raise HTTPException(
                    status_code=400,
                    detail="Provide either city_preset_key or both country_code and city.",
                )
            country_code = payload.country_code.upper()
            city = payload.city.strip()
            tz = (
                payload.timezone
                or get_timezone_for_city(country_code, city)
                or "UTC"
            )

        campaign_name = payload.name or f"{city} — {niche.label}"
        daily_cap = cfg.effective_daily_cap(payload.daily_cap)
        review_mode = cfg.review_mode if payload.review_mode is None else payload.review_mode

        campaign = Campaign(
            name=campaign_name,
            country_code=country_code,
            city=city,
            city_preset_key=city_preset.key if city_preset else None,
            timezone=tz,
            niche_key=niche.key,
            sources_json=payload.sources or ["overpass"],
            daily_cap=daily_cap,
            review_mode=review_mode,
        )
        db.add(campaign)
        db.commit()
        db.refresh(campaign)
        return _serialize_campaign(campaign, lead_count=0)

    @app.get("/campaigns", tags=["campaigns"])
    def list_campaigns(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
        counts = dict(
            db.execute(
                select(Lead.campaign_id, func.count(Lead.id)).group_by(Lead.campaign_id)
            ).all()
        )
        protected_ids = _get_protected_lead_ids(db)
        protected_by_camp: dict[int, int] = {}
        if protected_ids:
            for cid, cnt in db.execute(
                select(Lead.campaign_id, func.count(Lead.id))
                .where(Lead.id.in_(protected_ids))
                .group_by(Lead.campaign_id)
            ).all():
                protected_by_camp[int(cid)] = int(cnt)

        seq_rows = db.execute(
            select(Sequence.campaign_id, Sequence.state, func.count(Sequence.id)).group_by(
                Sequence.campaign_id, Sequence.state
            )
        ).all()
        draft_by_camp: dict[int, int] = {}
        approved_by_camp: dict[int, int] = {}
        for cid, st, cnt in seq_rows:
            if st == "draft":
                draft_by_camp[int(cid)] = int(cnt)
            elif st in ("approved", "active"):
                approved_by_camp[int(cid)] = approved_by_camp.get(int(cid), 0) + int(cnt)

        campaigns = (
            db.execute(select(Campaign).order_by(Campaign.id.desc())).scalars().all()
        )
        return [
            _serialize_campaign(
                c,
                lead_count=int(counts.get(c.id, 0)),
                protected_count=protected_by_camp.get(c.id, 0),
                draft_count=draft_by_camp.get(c.id, 0),
                approved_active_count=approved_by_camp.get(c.id, 0),
            )
            for c in campaigns
        ]

    @app.post("/campaigns/bulk-action", tags=["campaigns"])
    def bulk_campaign_action(
        payload: BulkCampaignActionRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Clear unapproved leads/drafts or safely delete unapproved campaigns while preserving all approved/active/sent outreach."""
        if payload.campaign_ids:
            target_campaigns = (
                db.execute(
                    select(Campaign).where(Campaign.id.in_(payload.campaign_ids))
                )
                .scalars()
                .all()
            )
        else:
            if payload.action == "delete_selected_safe":
                raise HTTPException(
                    status_code=400,
                    detail="Select at least one campaign to delete.",
                )
            target_campaigns = db.execute(select(Campaign)).scalars().all()

        if not target_campaigns:
            return {
                "action": payload.action,
                "unapproved_leads_cleared": 0,
                "campaigns_deleted": 0,
                "campaigns_preserved_with_approved": 0,
                "protected_leads_kept": 0,
            }

        camp_ids = [c.id for c in target_campaigns]
        protected_ids = _get_protected_lead_ids(db, campaign_ids=camp_ids)

        all_camp_leads = db.execute(
            select(Lead.id, Lead.campaign_id).where(Lead.campaign_id.in_(camp_ids))
        ).all()
        unprotected_lead_ids: list[int] = []
        protected_count_by_camp: dict[int, int] = {}
        for lid, cid in all_camp_leads:
            if lid in protected_ids:
                protected_count_by_camp[int(cid)] = protected_count_by_camp.get(int(cid), 0) + 1
            else:
                unprotected_lead_ids.append(int(lid))

        # Clear unapproved leads WITHOUT adding DeletedLead tombstones so fresh searches work cleanly!
        cleared_leads = _bulk_cascade_delete_leads(db, unprotected_lead_ids)

        campaigns_deleted = 0
        campaigns_preserved = 0
        for camp in target_campaigns:
            has_protected = protected_count_by_camp.get(camp.id, 0) > 0
            if payload.action in ("delete_unapproved_campaigns", "delete_selected_safe"):
                if not has_protected:
                    db.execute(delete(SendLog).where(SendLog.campaign_id == camp.id))
                    db.delete(camp)
                    campaigns_deleted += 1
                else:
                    camp.last_scan_at = None
                    campaigns_preserved += 1
            else:
                camp.last_scan_at = None

        db.commit()
        return {
            "action": payload.action,
            "unapproved_leads_cleared": cleared_leads,
            "campaigns_deleted": campaigns_deleted,
            "campaigns_preserved_with_approved": campaigns_preserved,
            "protected_leads_kept": len(protected_ids),
        }

    @app.delete("/campaigns/{campaign_id}", tags=["campaigns"])
    def delete_campaign(
        campaign_id: int,
        protect_approved: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        campaign = db.get(Campaign, campaign_id)
        if campaign is None:
            raise HTTPException(
                status_code=404, detail=f"Campaign {campaign_id} not found."
            )
        if protect_approved:
            res = bulk_campaign_action(
                BulkCampaignActionRequest(
                    action="delete_selected_safe",
                    campaign_ids=[campaign_id],
                ),
                db=db,
            )
            return {
                "deleted": res["campaigns_deleted"] > 0,
                "preserved_with_approved": res["campaigns_preserved_with_approved"] > 0,
                "unapproved_leads_cleared": res["unapproved_leads_cleared"],
                "protected_leads_kept": res["protected_leads_kept"],
                "id": campaign_id,
            }
        # Preserve permanent tombstones for already-emailed leads so they are never re-contacted
        camp_leads = (
            db.execute(select(Lead).where(Lead.campaign_id == campaign_id))
            .scalars()
            .all()
        )
        emailed_leads = [
            l for l in camp_leads if l.status in ("sent", "replied", "won", "bounced", "suppressed")
        ]
        record_lead_tombstones_batch(db, emailed_leads, default_reason="already_emailed")
        lead_ids = [int(l.id) for l in camp_leads]
        db.execute(delete(SendLog).where(SendLog.campaign_id == campaign_id))
        if lead_ids:
            _bulk_cascade_delete_leads(db, lead_ids)
        db.delete(campaign)
        db.commit()
        return {"deleted": True, "id": campaign_id}

    @app.post("/campaigns/{campaign_id}/discover", tags=["discovery"])
    async def discover_for_campaign(
        campaign_id: int,
        payload: DiscoverRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        req = payload or DiscoverRequest()
        try:
            summary = await run_discovery(
                db,
                campaign_id,
                limit=req.limit,
                use_cache=req.use_cache,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return summary.to_dict()

    @app.post("/campaigns/{campaign_id}/scan", tags=["audit"])
    async def scan_campaign_websites(
        campaign_id: int,
        payload: ScanRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        req = payload or ScanRequest()
        try:
            summary = await run_campaign_scan(
                db,
                campaign_id,
                limit=req.limit,
                use_pagespeed=req.use_pagespeed,
                rescan=req.rescan,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return summary.to_dict()

    @app.post("/campaigns/{campaign_id}/find-emails", tags=["email"])
    async def find_campaign_emails(
        campaign_id: int,
        payload: FindEmailsRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        req = payload or FindEmailsRequest()
        try:
            summary = await run_email_finding(
                db,
                campaign_id,
                limit=req.limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return summary.to_dict()

    @app.post("/campaigns/{campaign_id}/generate-drafts", tags=["copy"])
    async def generate_campaign_drafts(
        campaign_id: int,
        payload: GenerateDraftsRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        req = payload or GenerateDraftsRequest()
        try:
            summary = await generate_drafts_for_campaign(
                db,
                campaign_id,
                limit=req.limit,
                regenerate=req.regenerate,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return summary.to_dict()

    @app.get("/drafts/counts", tags=["copy"])
    def draft_sequence_counts(db: Session = Depends(get_db)) -> dict[str, int]:
        rows = db.execute(
            select(Sequence.state, func.count(Sequence.id)).group_by(Sequence.state)
        ).all()
        counts: dict[str, int] = {
            "draft": 0,
            "approved": 0,
            "active": 0,
            "replied": 0,
            "stopped": 0,
            "completed": 0,
            "delivered": 0,
            "bounced": 0,
        }
        for st, cnt in rows:
            counts[str(st)] = int(cnt)
        counts["bounced"] = int(
            db.execute(
                select(func.count(func.distinct(Message.sequence_id))).where(
                    Message.direction == "out",
                    Message.status == "bounced",
                    Message.sequence_id.is_not(None),
                )
            ).scalar()
            or 0
        )
        counts["delivered"] = int(
            db.execute(
                select(func.count(func.distinct(Message.sequence_id))).where(
                    Message.direction == "out",
                    Message.status == "sent",
                    Message.sequence_id.is_not(None),
                )
            ).scalar()
            or 0
        )
        counts["all_open"] = counts["draft"] + counts["approved"] + counts["active"]
        return counts

    @app.get("/drafts", tags=["copy"])
    def list_draft_sequences(
        state: str | None = Query(default="draft"),
        campaign_id: int | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        stmt = select(Sequence).options(
            joinedload(Sequence.lead).joinedload(Lead.audit),
            joinedload(Sequence.campaign),
            selectinload(Sequence.messages),
        )
        if state == "all_open":
            stmt = stmt.where(Sequence.state.in_(("draft", "approved", "active")))
        elif state == "delivered":
            delivered_seq_ids = (
                select(Message.sequence_id)
                .where(
                    Message.direction == "out",
                    Message.status == "sent",
                    Message.sequence_id.is_not(None),
                )
                .distinct()
            )
            stmt = stmt.where(Sequence.id.in_(delivered_seq_ids))
        elif state == "bounced":
            bounced_seq_ids = (
                select(Message.sequence_id)
                .where(
                    Message.direction == "out",
                    Message.status == "bounced",
                    Message.sequence_id.is_not(None),
                )
                .distinct()
            )
            stmt = stmt.where(Sequence.id.in_(bounced_seq_ids))
        elif state:
            stmt = stmt.where(Sequence.state == state)
        else:
            stmt = stmt.where(Sequence.state != "discarded")
        if campaign_id is not None:
            stmt = stmt.where(Sequence.campaign_id == campaign_id)
        stmt = stmt.order_by(Sequence.id.desc()).limit(limit)
        sequences = db.execute(stmt).unique().scalars().all()
        contact_ids = [s.contact_id for s in sequences if s.contact_id]
        contact_map: dict[int, Contact] = {}
        if contact_ids:
            for c in db.execute(select(Contact).where(Contact.id.in_(contact_ids))).scalars().all():
                contact_map[c.id] = c
        return [
            _serialize_sequence_review(seq, db, contact_override=contact_map.get(seq.contact_id))
            for seq in sequences
        ]

    @app.post("/sequences/approve-all-drafts", tags=["copy"])
    def approve_all_clean_drafts(db: Session = Depends(get_db)) -> dict[str, int]:
        drafts = (
            db.execute(select(Sequence).where(Sequence.state == "draft"))
            .scalars()
            .all()
        )
        approved = 0
        skipped_flagged = 0
        skipped_lint = 0
        for seq in drafts:
            contact = db.get(Contact, seq.contact_id)
            flags = get_lead_quality_flags(
                seq.lead, recipient_email=contact.email if contact else None
            )
            if any(f["level"] == "danger" for f in flags):
                skipped_flagged += 1
                continue
            try:
                approve_sequence(db, seq.id)
                approved += 1
            except (ValueError, PermissionError):
                skipped_lint += 1
        return {
            "approved": approved,
            "skipped_flagged": skipped_flagged,
            "skipped_lint": skipped_lint,
        }

    @app.post("/sequences/bulk-discard", tags=["copy"])
    def bulk_discard_sequences(
        payload: BulkSequenceIdsRequest, db: Session = Depends(get_db)
    ) -> dict[str, int]:
        """Discard or permanently delete selected sequences cleanly (FK-safe on Postgres)."""
        processed = 0
        deleted = 0
        discarded = 0
        unique_ids = list(dict.fromkeys(payload.sequence_ids))
        emailed_leads: list[Lead] = []
        deleted_leads: list[Lead] = []
        for sid in unique_ids:
            seq = db.get(Sequence, sid)
            if seq is None:
                continue
            lead = seq.lead
            if payload.delete_permanently:
                has_sent = any(m.status == "sent" for m in seq.messages)
                unsent_msg_ids = [int(m.id) for m in seq.messages if m.status != "sent"]
                if unsent_msg_ids:
                    db.execute(delete(SendLog).where(SendLog.message_id.in_(unsent_msg_ids)))
                    db.execute(delete(Message).where(Message.id.in_(unsent_msg_ids)))
                if has_sent:
                    seq.state = "discarded"
                    seq.next_send_at = None
                    if lead is not None:
                        emailed_leads.append(lead)
                        lead.status = "skipped"
                else:
                    db.execute(delete(Sequence).where(Sequence.id == sid))
                    if lead is not None:
                        deleted_leads.append(lead)
                        lead.status = "skipped"
                deleted += 1
                processed += 1
            else:
                try:
                    discard_sequence(db, sid)
                    if lead is not None:
                        lead.status = "skipped"
                    discarded += 1
                    processed += 1
                except (ValueError, PermissionError):
                    continue
        if emailed_leads:
            record_lead_tombstones_batch(db, emailed_leads, default_reason="already_emailed")
        if deleted_leads:
            record_lead_tombstones_batch(db, deleted_leads, default_reason="deleted")
        db.commit()
        return {"processed": processed, "deleted": deleted, "discarded": discarded}

    @app.post("/sequences/bulk-approve", tags=["copy"])
    def bulk_approve_sequences(
        payload: BulkSequenceIdsRequest, db: Session = Depends(get_db)
    ) -> dict[str, int]:
        """Approve selected draft sequences cleanly (skipping lint failures)."""
        approved = 0
        skipped = 0
        for sid in payload.sequence_ids:
            seq = db.get(Sequence, sid)
            if seq is None or seq.state != "draft":
                skipped += 1
                continue
            try:
                approve_sequence(db, sid)
                approved += 1
            except (ValueError, PermissionError):
                skipped += 1
        return {"approved": approved, "skipped": skipped}

    @app.post("/sequences/bulk-suppress", tags=["copy"])
    def bulk_suppress_sequences(
        payload: BulkSequenceIdsRequest, db: Session = Depends(get_db)
    ) -> dict[str, int]:
        """Suppress recipient emails/domains for checked sequences and discard/delete open drafts."""
        suppressed = 0
        discarded = 0
        for sid in payload.sequence_ids:
            seq = db.get(Sequence, sid)
            if seq is None:
                continue
            lead = seq.lead
            values_to_block: list[tuple[str, str]] = []
            if lead is not None:
                for c in lead.contacts or []:
                    clean_em = normalize_email(c.email)
                    if clean_em:
                        values_to_block.append((clean_em, "email"))
                if lead.root_domain:
                    values_to_block.append((lead.root_domain.strip().lower().removeprefix("www."), "domain"))
            for val, etype in values_to_block:
                exists = db.execute(
                    select(SuppressionEntry).where(SuppressionEntry.value == val)
                ).scalar_one_or_none()
                if exists is None:
                    db.add(SuppressionEntry(value=val, entry_type=etype, reason="manual_suppress"))
                    suppressed += 1
            for msg in list(seq.messages):
                if msg.status != "sent":
                    msg.status = "cancelled"
            seq.state = "discarded"
            discarded += 1
            if lead is not None:
                record_lead_tombstone(db, lead, reason="deleted")
                lead.status = "suppressed"
        db.commit()
        return {"suppressed": suppressed, "discarded": discarded}

    @app.patch("/messages/{message_id}", tags=["copy"])
    def edit_draft_message(
        message_id: int,
        payload: UpdateMessageRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            msg, lint = update_draft_message(
                db, message_id, subject=payload.subject, body=payload.body
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return {"message": _serialize_message(msg), "lint": lint.to_dict()}

    @app.post("/sequences/{sequence_id}/approve", tags=["copy"])
    def approve_draft_sequence(
        sequence_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        try:
            seq = approve_sequence(db, sequence_id)
        except ValueError as exc:
            code = 404 if "not found" in str(exc).lower() else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _serialize_sequence_review(seq, db)

    @app.post("/sequences/{sequence_id}/discard", tags=["copy"])
    def discard_draft_sequence(
        sequence_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        try:
            seq = discard_sequence(db, sequence_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _serialize_sequence_review(seq, db)

    @app.post("/sequences/{sequence_id}/send-now", tags=["outreach"])
    def send_sequence_now(
        sequence_id: int,
        auto_approve: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Immediately dispatch the current step of one sequence (bypasses local time window)."""
        try:
            return dispatch_sequence_step_now(
                db, sequence_id, auto_approve=auto_approve
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OverflowError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/leads/{lead_id}/approve-to-queue", tags=["copy"])
    async def approve_lead_to_queue(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Generate (if needed) and approve a hunted lead's outreach sequence in 1 tap."""
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")

        existing_seq = db.execute(
            select(Sequence).where(Sequence.lead_id == lead.id)
        ).scalar_one_or_none()
        if existing_seq is not None and existing_seq.state in ("approved", "active"):
            return {
                "ok": True,
                "status": existing_seq.state,
                "sequence": _serialize_sequence_review(existing_seq, db),
            }

        seq, outcome, warnings, used_fallback = await generate_drafts_for_lead(
            db, lead, regenerate=(existing_seq is None or existing_seq.state == "stopped")
        )
        db.commit()
        if seq is None:
            raise HTTPException(
                status_code=400,
                detail="No verified email found for this lead yet. Use WhatsApp or run Email Finder first.",
            )
        try:
            seq = approve_sequence(db, seq.id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        return {
            "ok": True,
            "status": seq.state,
            "outcome": outcome,
            "lint_warnings": warnings,
            "used_fallback": used_fallback,
            "sequence": _serialize_sequence_review(seq, db),
        }

    @app.post("/leads/{lead_id}/regenerate-drafts", tags=["copy"])
    async def regenerate_lead_drafts(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        seq, outcome, warnings, used_fallback = await generate_drafts_for_lead(
            db, lead, regenerate=True
        )
        db.commit()
        if seq is None:
            raise HTTPException(
                status_code=400,
                detail="Lead does not have a valid primary email contact for drafting.",
            )
        db.refresh(seq)
        return {
            "outcome": outcome,
            "lint_warnings": warnings,
            "used_fallback": used_fallback,
            "sequence": _serialize_sequence_review(seq, db),
        }

    @app.get("/opportunities/queue", tags=["leads"])
    def get_opportunity_queue_endpoint(
        bucket: str = Query(default="priority"),
        niche_key: str | None = Query(default=None),
        campaign_id: int | None = Query(default=None),
        source_category: str | None = Query(default=None),
        q: str | None = Query(default=None),
        whatsapp_only: bool = Query(default=False),
        include_contacted: bool = Query(default=False),
        limit: int = Query(default=40, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Reachable-first paginated opportunity queue powered by existing Phase 1 qualification."""
        from app.services.opportunity_queue import build_opportunity_queue

        return build_opportunity_queue(
            db,
            bucket=bucket,
            niche_key=niche_key,
            campaign_id=campaign_id,
            source_category=source_category,
            q=q,
            whatsapp_only=whatsapp_only,
            include_contacted=include_contacted,
            limit=limit,
            offset=offset,
        )

    @app.get("/followups", tags=["outreach"])
    def list_followups_endpoint(
        scope: str = Query(default="active"),
        lead_id: int | None = Query(default=None),
        limit: int = Query(default=40, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Paginated Phase 8 follow-up workspace with overdue/due_today/upcoming counts."""
        from app.services.outreach_tracking import list_followups

        return list_followups(db, scope=scope, lead_id=lead_id, limit=limit, offset=offset)

    @app.post("/leads/{lead_id}/outreach/confirm-sent", tags=["outreach"])
    def confirm_manual_sent_endpoint(
        lead_id: int,
        payload: ManualOutreachConfirmRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Explicitly confirm a manually sent WhatsApp/IG/FB message (with duplicate guard)."""
        from datetime import datetime as _dt
        from app.services.outreach_tracking import confirm_manual_outreach_sent

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        parsed_sent = None
        if payload.sent_at:
            try:
                raw = payload.sent_at.replace("Z", "+00:00")
                parsed_sent = _dt.fromisoformat(raw)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"Invalid sent_at timestamp: {exc}") from exc
        try:
            return confirm_manual_outreach_sent(
                db,
                lead,
                channel=payload.channel,
                body=payload.body,
                subject=payload.subject,
                sent_at=parsed_sent,
                schedule_followup_days=payload.schedule_followup_days,
                followup_note=payload.followup_note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/leads/{lead_id}/outreach/outcome", tags=["outreach"])
    def update_outreach_outcome_endpoint(
        lead_id: int,
        payload: OutreachOutcomeRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Validate and apply an outreach lifecycle/reply/outcome transition."""
        from app.services.outreach_tracking import validate_and_apply_outcome

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        try:
            return validate_and_apply_outcome(
                db,
                lead,
                outcome=payload.outcome,
                channel=payload.channel,
                reply_text=payload.reply_text,
                note=payload.note,
                loss_reason=payload.loss_reason,
                next_action=payload.next_action,
                next_action_channel=payload.next_action_channel,
                next_action_due_at=payload.next_action_due_at,
                delivery_confirmed=payload.delivery_confirmed,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/leads/{lead_id}/timeline", tags=["outreach"])
    def get_lead_timeline_endpoint(
        lead_id: int,
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Chronological unified conversation & follow-up timeline for a lead."""
        from app.services.outreach_tracking import get_lead_timeline

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        return get_lead_timeline(db, lead, limit=limit, offset=offset)

    @app.post("/leads/{lead_id}/followups", tags=["outreach"])
    def schedule_followup_endpoint(
        lead_id: int,
        payload: FollowupCreateRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Schedule a timezone-aware manual follow-up (with duplicate prevention)."""
        from app.services.outreach_tracking import schedule_followup

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        try:
            return schedule_followup(
                db,
                lead,
                channel=payload.channel,
                due_at=payload.due_at,
                note=payload.note,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/leads/{lead_id}/followups/{followup_id}", tags=["outreach"])
    def update_followup_endpoint(
        lead_id: int,
        followup_id: str,
        payload: FollowupUpdateRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Complete, cancel, or reschedule a scheduled follow-up."""
        from app.services.outreach_tracking import update_followup

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        try:
            return update_followup(
                db,
                lead,
                followup_id,
                action=payload.action,
                due_at=payload.due_at,
                note=payload.note,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/leads/duplicates", tags=["leads"])
    def list_duplicate_lead_groups(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Read-only duplicate & multi-branch review queue (never blindly merges records)."""
        from app.services.data_quality import find_duplicate_groups

        return find_duplicate_groups(db)

    @app.get("/leads/data-quality", tags=["leads"])
    def lead_data_quality_report(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Read-only report of invalid/generic business names, document URLs, and duplicate groups."""
        from app.services.data_quality import audit_data_quality_summary

        return audit_data_quality_summary(db)

    @app.get("/leads/{lead_id}", tags=["leads"])
    def get_lead_detail(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        contacts = (
            db.execute(
                select(Contact)
                .where(Contact.lead_id == lead.id)
                .order_by(Contact.is_primary.desc(), Contact.rank_score.desc())
            )
            .scalars()
            .all()
        )
        primary_contact = next((c for c in contacts if c.is_primary), None)
        primary_email = primary_contact.email if primary_contact else None
        data = _serialize_lead(
            lead, primary_email=primary_email, primary_contact=primary_contact
        )
        data["brand_summary"] = lead.brand_summary
        data["audit"] = _serialize_audit(lead.audit)
        data["contacts"] = [_serialize_contact(c, lead.root_domain) for c in contacts]
        data["is_protected"] = bool(_get_protected_lead_ids(db, lead_ids=[lead.id]))
        data["real_email_sent"] = (
            db.execute(
                select(Message.id)
                .where(
                    Message.lead_id == lead.id,
                    Message.direction == "out",
                    Message.status == "sent",
                    Message.dry_run.is_(False),
                )
                .limit(1)
            ).scalar_one_or_none()
            is not None
        )
        return data

    @app.get("/campaigns/{campaign_id}/leads", tags=["leads"])
    def list_campaign_leads(
        campaign_id: int,
        has_website: bool | None = Query(default=None),
        has_email: bool | None = Query(default=None),
        status: str | None = Query(default=None),
        need_bucket: str | None = Query(default=None),
        sort: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        if db.get(Campaign, campaign_id) is None:
            raise HTTPException(
                status_code=404, detail=f"Campaign {campaign_id} not found."
            )

        stmt = select(Lead).where(Lead.campaign_id == campaign_id)
        if has_website is True:
            stmt = stmt.where(Lead.website_url.is_not(None))
        elif has_website is False:
            stmt = stmt.where(Lead.website_url.is_(None))
        if status:
            stmt = stmt.where(Lead.status == status)
        if need_bucket:
            stmt = stmt.where(Lead.need_bucket == need_bucket)
        if sort == "newest":
            stmt = stmt.order_by(Lead.id.desc()).limit(limit)
        else:
            stmt = stmt.order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc()).limit(limit)

        leads = db.execute(stmt).scalars().all()
        lead_ids = [lead.id for lead in leads]
        email_map: dict[int, str] = {}
        if lead_ids:
            contact_rows = db.execute(
                select(Contact.lead_id, Contact.email).where(
                    Contact.lead_id.in_(lead_ids), Contact.is_primary.is_(True)
                )
            ).all()
            email_map = {lid: email for lid, email in contact_rows}

        results = []
        for lead in leads:
            primary_email = email_map.get(lead.id)
            if has_email is True and not primary_email:
                continue
            if has_email is False and primary_email:
                continue
            results.append(_serialize_lead(lead, primary_email=primary_email))
        return results

    @app.patch("/leads/{lead_id}", tags=["leads"])
    async def update_lead_fields(
        lead_id: int,
        payload: LeadUpdateRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")

        if payload.website_url is not None or payload.social_url is not None:
            raw_site = payload.website_url if payload.website_url is not None else lead.website_url
            raw_soc = payload.social_url if payload.social_url is not None else lead.social_url
            site, root, soc = split_website_and_social(raw_site or None, raw_soc or None)
            lead.website_url = site
            lead.root_domain = root
            lead.social_url = soc
        if payload.phone is not None:
            lead.phone = payload.phone.strip() or None
            lead.normalized_phone = normalize_phone(lead.phone)
        if payload.address is not None:
            lead.address = payload.address.strip() or None

        if payload.reaudit:
            res = await audit_lead_website(lead, use_pagespeed=False)
            audit = db.execute(
                select(WebsiteAudit).where(WebsiteAudit.lead_id == lead.id)
            ).scalar_one_or_none()
            if audit is None:
                audit = WebsiteAudit(lead_id=lead.id)
                db.add(audit)
            audit.final_url = res.final_url
            audit.http_status = res.http_status
            audit.reachable = res.reachable
            audit.is_parked_or_dead = res.is_parked_or_dead
            audit.redirects_to_social = res.redirects_to_social
            audit.has_https = res.has_https
            audit.ssl_valid = res.ssl_valid
            audit.ssl_error = res.ssl_error
            audit.has_mobile_viewport = res.has_mobile_viewport
            audit.copyright_year = res.copyright_year
            audit.has_contact_form = res.has_contact_form
            audit.has_booking_cta = res.has_booking_cta
            audit.has_title = res.has_title
            audit.has_meta_description = res.has_meta_description
            audit.has_h1 = res.has_h1
            audit.has_og_tags = res.has_og_tags
            audit.detected_tech = res.detected_tech
            audit.need_score = res.need_score
            audit.reasons_json = res.reasons
            lead.need_score = res.need_score
            lead.need_bucket = res.need_bucket
            if res.need_bucket == "hot" and lead.status in ("new", "warm", "skipped"):
                lead.status = "qualified"
            elif res.need_bucket == "warm" and lead.status in ("new", "skipped"):
                lead.status = "warm"

        db.commit()
        db.refresh(lead)
        return get_lead_detail(lead.id, db)

    @app.post("/leads/{lead_id}/contacts", tags=["email"], status_code=201)
    async def add_manual_contact(
        lead_id: int,
        payload: ManualContactCreateRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        clean = normalize_email(payload.email)
        if not clean:
            raise HTTPException(status_code=400, detail="Invalid email format.")

        from app.services.email_finder import classify_and_rank_email
        from datetime import datetime, timezone

        verifier = MXOnlyVerifier()
        ver = await verifier.verify(clean)
        ctype, rank = classify_and_rank_email(clean, lead.root_domain)

        existing = db.execute(
            select(Contact).where(Contact.lead_id == lead.id, Contact.email == clean)
        ).scalar_one_or_none()
        if existing is None:
            local_part, dom = clean.split("@", 1)
            existing = Contact(
                lead_id=lead.id,
                email=clean,
                local_part=local_part,
                domain=dom,
                source="manual",
            )
            db.add(existing)
        existing.contact_type = ctype
        existing.rank_score = rank
        existing.syntax_valid = ver.syntax_valid
        existing.is_disposable = ver.is_disposable
        existing.mx_valid = ver.mx_valid
        existing.mx_hosts_json = ver.mx_hosts
        existing.verification_status = ver.status
        existing.verified_at = datetime.now(timezone.utc)

        if payload.set_primary and ver.status in ("valid", "unverified"):
            for other in db.execute(select(Contact).where(Contact.lead_id == lead.id)).scalars().all():
                other.is_primary = False
            existing.is_primary = True
            lead.call_dm_only = False
            if lead.status == "no_email":
                lead.status = "qualified" if lead.need_bucket == "hot" else "warm"

        db.commit()
        db.refresh(existing)
        return _serialize_contact(existing, lead.root_domain)

    @app.get("/outreach/autopilot", tags=["outreach"])
    def autopilot_status_route(db: Session = Depends(get_db)) -> dict[str, Any]:
        return get_autopilot_status(db)

    @app.patch("/outreach/autopilot", tags=["outreach"])
    def update_autopilot_route(
        payload: AutopilotUpdateRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        if payload.enabled is not None:
            set_runtime_setting(db, "autopilot_enabled", payload.enabled)
        if payload.interval_minutes is not None:
            set_runtime_setting(db, "autopilot_interval_minutes", payload.interval_minutes)
        if payload.auto_replenish is not None:
            set_runtime_setting(db, "autopilot_auto_replenish", payload.auto_replenish)
        if payload.auto_create_campaigns is not None:
            set_runtime_setting(
                db, "autopilot_auto_create_campaigns", payload.auto_create_campaigns
            )
        if payload.auto_approve_clean is not None:
            set_runtime_setting(db, "autopilot_auto_approve_clean", payload.auto_approve_clean)
        if payload.min_queue is not None:
            set_runtime_setting(db, "autopilot_min_queue", payload.min_queue)
        return get_autopilot_status(db)

    @app.post("/campaigns/archive-and-reset", tags=["campaigns"])
    def archive_and_reset_route(
        pause_sending: bool = Query(default=True),
        reason: str = Query(default="rebuild_fresh_start"),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Backup everything to disk + DB archive, clear stale unapproved campaigns, and keep all sent history intact."""
        from app.services.archive_reset import archive_and_reset_campaigns

        return archive_and_reset_campaigns(
            db, reason=reason, write_file=True, pause_sending=pause_sending
        )

    @app.get("/campaigns/archives", tags=["campaigns"])
    def list_campaign_archives(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
        from app.services.archive_reset import list_archives

        return list_archives(db)

    @app.post("/campaigns/{campaign_id}/run-resumable-pipeline", tags=["campaigns"])
    async def run_resumable_campaign_pipeline_route(
        campaign_id: int,
        limit: int = Query(default=30, ge=1, le=100),
        resume: bool = Query(default=True),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Run the 11-stage resumable discovery/verification/audit/scoring pipeline (no emails sent)."""
        from app.services.pipeline import run_resumable_pipeline

        try:
            report = await run_resumable_pipeline(
                db, campaign_id, limit=limit, resume=resume
            )
            return report.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/outreach/autopilot/run-now", tags=["outreach"])
    async def run_autopilot_now(
        force_replenish: bool = Query(default=False),
        wait: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Run one Autopilot cycle safely using the shared global mutex.

        In production (unless wait=true), launches in a background daemon thread and returns
        immediately (<5ms) so Render never holds long connections or times out 5s health checks.
        """
        from app.services.autopilot import autopilot_run_lock

        cfg = get_settings()
        if not autopilot_run_lock.acquire(blocking=False):
            return {
                "ok": True,
                "busy": True,
                "message": "An Autopilot cycle is already running; skipping overlapping trigger.",
            }

        def _worker() -> dict[str, Any]:
            try:
                sf = make_session_factory()
                with sf() as worker_db:
                    return asyncio.run(
                        run_autopilot_cycle(worker_db, force_replenish=force_replenish)
                    ).to_dict()
            finally:
                autopilot_run_lock.release()

        if cfg.app_env == "production" and not wait:
            threading.Thread(target=_worker, name="autopilot-run-now", daemon=True).start()
            return {
                "ok": True,
                "queued": True,
                "busy": False,
                "message": "Autopilot cycle started in background.",
            }

        return await asyncio.to_thread(_worker)

    @app.get("/outreach/status", tags=["outreach"])
    def outreach_status(db: Session = Depends(get_db)) -> dict[str, Any]:
        cfg = get_settings()
        rt = get_all_runtime_settings(db)
        tripped, bounce_rate = evaluate_bounce_circuit_breaker(db, settings=cfg)
        raw_cap = rt.get("daily_cap", cfg.default_daily_cap)
        daily_cap = cfg.effective_daily_cap(int(raw_cap))
        from app.services.mailboxes import extras_capacity, mailbox_status

        extra_cap = extras_capacity(db, cfg)
        mb_list = mailbox_status(db, cfg)
        return {
            "dry_run": bool(rt.get("dry_run", cfg.dry_run)),
            "review_mode": bool(rt.get("review_mode", cfg.review_mode)),
            "global_pause": bool(rt.get("global_pause", False)),
            "circuit_breaker_tripped": bool(rt.get("circuit_breaker_tripped", tripped)),
            "circuit_breaker_reason": str(rt.get("circuit_breaker_reason", "")),
            "sent_today": count_sent_today(db),
            "daily_cap": daily_cap + extra_cap,
            "primary_daily_cap": daily_cap,
            "extra_mailboxes_cap": extra_cap,
            "mailboxes": mb_list,
            "hard_daily_ceiling": cfg.hard_daily_ceiling + extra_cap,
            "bounce_rate": round(bounce_rate, 4),
            "sender_email": cfg.sender_email,
            "sender_portfolio_url": cfg.sender_portfolio_url,
            "sender_project_urls": cfg.project_links,
            "smtp_configured": GmailSMTPAdapter(settings=cfg).is_configured,
            "llm_provider": cfg.llm_provider,
            "llm_model": cfg.llm_model or ("gemini-3-flash-preview" if cfg.llm_provider == "gemini" else ""),
            "gemini_configured": bool(cfg.gemini_api_key.strip()),
            "places_api_configured": bool(cfg.google_places_api_key.strip()),
            "telegram_configured": bool(cfg.telegram_bot_token.strip()),
            "telegram_chat_linked": bool(
                (cfg.telegram_chat_id or "").strip()
                or str(rt.get("telegram_chat_id", "")).strip()
            ),
            "cloud_sync_configured": bool(cfg.cloud_sync_url.strip()),
            "cloud_sync_url": cfg.cloud_sync_url.strip(),
            "shared_postgres_active": not cfg.is_sqlite,
            "open_tracking_enabled": bool(rt.get("open_tracking_enabled", False)),
            "open_tracking_mode": str(rt.get("open_tracking_mode", "off") or "off"),
            "offer_summary": normalize_offer_summary(
                str(rt.get("offer_summary", DEFAULT_OFFER_SUMMARY) or "")
            ),
            "autopilot_auto_sync": bool(rt.get("autopilot_auto_sync", True)),
            "public_base_url": cfg.public_base_url,
        }

    @app.patch("/settings/runtime", tags=["outreach"])
    def update_runtime_settings(
        payload: RuntimeSettingsUpdate, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        from app.services.env_store import update_env_values

        cfg = get_settings()
        env_updates: dict[str, str] = {}
        if payload.dry_run is not None:
            set_runtime_setting(db, "dry_run", payload.dry_run)
            env_updates["DRY_RUN"] = "true" if payload.dry_run else "false"
        if payload.pause_dentists is not None:
            set_runtime_setting(db, "pause_dentists", payload.pause_dentists)
            dent_camps = db.execute(select(Campaign).where(Campaign.niche_key == "dentist")).scalars().all()
            for dc in dent_camps:
                dc.status = "paused" if payload.pause_dentists else "active"
        if payload.review_mode is not None:
            set_runtime_setting(db, "review_mode", payload.review_mode)
            env_updates["REVIEW_MODE"] = "true" if payload.review_mode else "false"
        if payload.daily_cap is not None:
            clamped = cfg.effective_daily_cap(payload.daily_cap)
            set_runtime_setting(db, "daily_cap", clamped)
            env_updates["DEFAULT_DAILY_CAP"] = str(clamped)
        if payload.global_pause is not None:
            set_runtime_setting(db, "global_pause", payload.global_pause)
        if payload.open_tracking_enabled is not None:
            set_runtime_setting(db, "open_tracking_enabled", payload.open_tracking_enabled)
        if payload.open_tracking_mode is not None:
            set_runtime_setting(db, "open_tracking_mode", payload.open_tracking_mode)
            set_runtime_setting(db, "open_tracking_enabled", payload.open_tracking_mode != "off")
        if payload.offer_summary is not None:
            set_runtime_setting(db, "offer_summary", payload.offer_summary.strip())
        if payload.reset_circuit_breaker:
            from datetime import datetime, timezone

            set_runtime_setting(db, "circuit_breaker_tripped", False)
            set_runtime_setting(db, "circuit_breaker_reason", "")
            set_runtime_setting(db, "circuit_breaker_reset_at", datetime.now(timezone.utc).isoformat())
        if env_updates and cfg.app_env != "test":
            update_env_values(env_updates)
            get_settings.cache_clear()
        return outreach_status(db)

    @app.post("/outreach/tick", tags=["outreach"])
    def trigger_scheduler_tick(
        payload: SchedulerTickRequest | None = None,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        req = payload or SchedulerTickRequest()
        summary = run_scheduler_tick(
            db,
            max_to_send_this_tick=req.max_to_send,
            ignore_time_window=req.ignore_time_window,
            dry_run_override=req.dry_run,
        )
        return summary.to_dict()

    @app.post("/outreach/poll-inbox", tags=["outreach"])
    def trigger_inbox_poll(db: Session = Depends(get_db)) -> dict[str, Any]:
        return poll_inbox_once(db).to_dict()

    @app.get("/inbox", tags=["outreach"])
    def list_inbox_replies(
        sentiment: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        stmt = select(Message).where(Message.direction == "in")
        if sentiment:
            stmt = stmt.where(Message.status == "received")
            if sentiment == "unknown":
                stmt = stmt.where(
                    or_(
                        Message.sentiment == sentiment,
                        Message.sentiment.is_(None),
                    )
                )
            else:
                stmt = stmt.where(Message.sentiment == sentiment)
        stmt = stmt.order_by(Message.received_at.desc().nulls_last(), Message.id.desc()).limit(limit)
        rows = db.execute(stmt).scalars().all()
        lead_ids = {msg.lead_id for msg in rows if msg.lead_id is not None}
        latest_out_by_lead: dict[int, Message] = {}
        out_by_rfc: dict[str, Message] = {}
        if lead_ids:
            out_rows = (
                db.execute(
                    select(Message)
                    .where(
                        Message.lead_id.in_(lead_ids),
                        Message.direction == "out",
                        Message.sent_at.is_not(None),
                    )
                    .order_by(Message.sent_at.desc(), Message.id.desc())
                )
                .scalars()
                .all()
            )
            for out_msg in out_rows:
                if out_msg.lead_id not in latest_out_by_lead:
                    latest_out_by_lead[out_msg.lead_id] = out_msg
                if out_msg.rfc_message_id:
                    out_by_rfc[out_msg.rfc_message_id] = out_msg
        items: list[dict[str, Any]] = []
        for msg in rows:
            lead = db.get(Lead, msg.lead_id)
            contact = db.get(Contact, msg.contact_id) if msg.contact_id else None
            orig_out = (
                out_by_rfc.get(msg.in_reply_to) if msg.in_reply_to else None
            ) or latest_out_by_lead.get(msg.lead_id)
            orig_sent_iso = (
                orig_out.sent_at.isoformat() if (orig_out and orig_out.sent_at) else None
            )
            items.append(
                {
                    "id": msg.id,
                    "lead_id": msg.lead_id,
                    "business_name": lead.business_name if lead else None,
                    "city": lead.city if lead else None,
                    "lead_status": lead.status if lead else None,
                    "from_email": contact.email if contact else None,
                    "subject": msg.subject,
                    "body": msg.body,
                    "status": msg.status,
                    "sentiment": msg.sentiment,
                    "sent_at": orig_sent_iso,
                    "original_sent_at": orig_sent_iso,
                    "received_at": msg.received_at.isoformat() if msg.received_at else None,
                    "reply_suggestion": (
                        build_reply_suggestion(lead, msg)
                        if msg.status == "received"
                        else None
                    ),
                }
            )
        return items

    @app.post("/inbox/{message_id}/classify", tags=["outreach"])
    def classify_inbox_reply(
        message_id: int,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Recheck one unknown inbound reply without sending a response."""
        from app.services.inbox_monitor import reclassify_unknown_reply

        message = db.get(Message, message_id)
        if message is None:
            raise HTTPException(status_code=404, detail="Inbox message not found.")
        try:
            return reclassify_unknown_reply(db, message)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/inbox/{message_id}", tags=["outreach"])
    def delete_inbox_message(message_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
        msg = db.get(Message, message_id)
        if msg is None:
            raise HTTPException(status_code=404, detail="Inbox message not found.")
        db.execute(delete(SendLog).where(SendLog.message_id == message_id))
        db.execute(delete(Message).where(Message.id == message_id))
        db.commit()
        return {"deleted": True, "id": message_id}

    @app.post("/inbox/bulk-action", tags=["outreach"])
    def bulk_inbox_action(
        payload: dict[str, Any], db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Delete or suppress checked inbox messages in bulk (FK-safe on Postgres)."""
        raw_ids = payload.get("message_ids") or []
        action = str(payload.get("action") or "delete").strip().lower()
        deleted = 0
        suppressed = 0
        msg_ids_to_delete: list[int] = []
        tombstone_leads: list[Lead] = []
        for mid in raw_ids:
            msg = db.get(Message, int(mid))
            if msg is None:
                continue
            seq = msg.sequence
            lead = seq.lead if seq else None
            if action == "suppress":
                vals: list[tuple[str, str]] = []
                if lead is not None:
                    for c in lead.contacts or []:
                        em = normalize_email(c.email)
                        if em:
                            vals.append((em, "email"))
                    if lead.root_domain:
                        vals.append((lead.root_domain.strip().lower().removeprefix("www."), "domain"))
                for val, etype in vals:
                    if db.execute(select(SuppressionEntry).where(SuppressionEntry.value == val)).scalar_one_or_none() is None:
                        db.add(SuppressionEntry(value=val, entry_type=etype, reason="inbox_suppress"))
                        suppressed += 1
                if seq is not None:
                    seq.state = "stopped"
                    seq.next_send_at = None
                if lead is not None:
                    tombstone_leads.append(lead)
                    lead.status = "suppressed"
            msg_ids_to_delete.append(int(msg.id))
            deleted += 1
        if tombstone_leads:
            record_lead_tombstones_batch(db, tombstone_leads, default_reason="deleted")
        if msg_ids_to_delete:
            db.execute(delete(SendLog).where(SendLog.message_id.in_(msg_ids_to_delete)))
            db.execute(delete(Message).where(Message.id.in_(msg_ids_to_delete)))
        db.commit()
        return {"action": action, "deleted": deleted, "suppressed": suppressed}

    @app.post("/inbox/{message_id}/reply", tags=["outreach"])
    def send_inbox_reply(
        message_id: int,
        payload: InboxReplyRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Send a 1-click threaded reply directly from Inbox & Replies."""
        from datetime import datetime, timezone
        from app.services.normalization import is_suppressed

        inbound = db.get(Message, message_id)
        if inbound is None or inbound.direction != "in":
            raise HTTPException(
                status_code=404, detail=f"Inbound message {message_id} not found."
            )
        if inbound.status != "received":
            raise HTTPException(
                status_code=409,
                detail="Only received messages can be replied to.",
            )
        cfg = get_settings()
        if bool(get_runtime_setting(db, "global_pause", False)):
            raise HTTPException(status_code=409, detail="Global pause is ON. Resume sending first.")

        lead = db.get(Lead, inbound.lead_id)
        contact = db.get(Contact, inbound.contact_id) if inbound.contact_id else None
        if contact is None and lead is not None:
            contact = db.execute(
                select(Contact)
                .where(Contact.lead_id == lead.id, Contact.is_primary.is_(True))
                .limit(1)
            ).scalar_one_or_none()
        if contact is None:
            raise HTTPException(status_code=400, detail="No recipient email found for this thread.")
        if is_suppressed(db, email=contact.email, domain=lead.root_domain if lead else None):
            raise HTTPException(status_code=409, detail="This contact is on your suppression list.")

        in_reply_to = inbound.rfc_message_id
        references = " ".join(
            ref for ref in (inbound.in_reply_to, inbound.rfc_message_id) if ref
        ) or None

        dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
        now = datetime.now(timezone.utc)
        out_msg = Message(
            sequence_id=inbound.sequence_id,
            lead_id=inbound.lead_id,
            contact_id=contact.id,
            direction="out",
            step=0,
            subject=payload.subject.strip(),
            body=payload.body.strip(),
            status="sending",
            dry_run=dry_run,
            in_reply_to=in_reply_to,
            thread_ref=inbound.thread_ref,
            sent_at=now,
        )
        db.add(out_msg)
        db.flush()

        html_body: str | None = None
        if bool(get_runtime_setting(db, "open_tracking_enabled", False)):
            pixel_url = build_open_pixel_url(out_msg.id, settings=cfg)
            html_body = build_tracked_html_body(out_msg.body, pixel_url)

        from app.services.mailboxes import build_mailer

        mailer = build_mailer(db, cfg)
        result = mailer.send(
            OutgoingEmail(
                to_email=contact.email,
                subject=out_msg.subject,
                body=out_msg.body,
                from_email=cfg.sender_email,
                from_name=cfg.sender_name,
                in_reply_to=in_reply_to,
                references=references,
                html_body=html_body,
            ),
            dry_run=dry_run,
        )
        if not result.success:
            db.delete(out_msg)
            db.commit()
            raise HTTPException(status_code=502, detail=f"Reply send failed: {result.error}")

        out_msg.status = "sent"
        out_msg.dry_run = result.dry_run
        out_msg.rfc_message_id = result.rfc_message_id
        out_msg.thread_ref = result.thread_ref or inbound.thread_ref
        used_mb = (result.sender_mailbox or cfg.sender_email).strip().lower()
        out_msg.quality_report_json = {**dict(out_msg.quality_report_json or {}), "sender_mailbox": used_mb}
        db.add(
            SendLog(
                log_date=now.strftime("%Y-%m-%d"),
                event_type="dry_run_sent" if result.dry_run else "sent",
                campaign_id=lead.campaign_id if lead else None,
                lead_id=inbound.lead_id,
                message_id=out_msg.id,
                detail=f"Replied directly to {contact.email} ({lead.business_name if lead else 'prospect'})",
            )
        )
        db.commit()
        return {
            "success": True,
            "dry_run": result.dry_run,
            "to": contact.email,
            "subject": out_msg.subject,
            "rfc_message_id": result.rfc_message_id,
            "message_id": out_msg.id,
        }

    @app.get("/assistant/warmup", tags=["assistant"])
    def warmup_advice(db: Session = Depends(get_db)) -> dict[str, Any]:
        cfg = get_settings()
        real_sent = int(
            db.execute(
                select(func.count(Message.id)).where(
                    Message.direction == "out",
                    Message.status == "sent",
                    Message.dry_run.is_(False),
                )
            ).scalar()
            or 0
        )
        return {
            **get_warmup_recommendation(real_sent, cfg.is_gmail_address),
            "real_sent_total": real_sent,
            "is_gmail_address": cfg.is_gmail_address,
        }

    @app.get("/ai/telemetry", tags=["analytics"])
    def get_ai_telemetry() -> dict[str, Any]:
        """Privacy-safe AI reliability, token, cost, latency, repair, fallback, and cache telemetry."""
        from app.services.ai_reliability import ai_telemetry

        return ai_telemetry.summary()

    @app.get("/email/diagnostics", tags=["outreach"])
    def email_delivery_diagnostics(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Read-only diagnostics for SMTP connectivity, failed/bounced reasons & Gmail API OAuth readiness."""
        cfg = get_settings()
        failed_rows = db.execute(
            select(Message.error_message, func.count(Message.id))
            .where(Message.status == "failed")
            .group_by(Message.error_message)
        ).all()
        bounced_rows = db.execute(
            select(Message.error_message, func.count(Message.id))
            .where(Message.status == "bounced")
            .group_by(Message.error_message)
        ).all()
        return {
            "sender_email": cfg.sender_email,
            "smtp_host": cfg.smtp_host,
            "smtp_port": cfg.smtp_port,
            "smtp_configured": GmailSMTPAdapter(settings=cfg).is_configured,
            "delivery_semantics": "SMTP acceptance logs SENT_TO_PROVIDER (not confirmed inbox DELIVERED)",
            "failed_breakdown": [
                {"error": str(e or "NULL"), "count": int(c)} for e, c in failed_rows
            ],
            "bounced_breakdown": [
                {"error": str(e or "NULL"), "count": int(c)} for e, c in bounced_rows
            ],
            "https_oauth_alternative": {
                "provider": "Gmail API OAuth (HTTPS port 443)",
                "recommended_when": "Host intermittently blocks outbound SMTP ports 465/587",
                "configured": False,
                "setup_note": "Free Google Cloud OAuth credentials bypass SMTP socket egress restrictions without adding a paid email provider.",
            },
        }

    @app.get("/assistant/leads/{lead_id}/multichannel", tags=["assistant"])
    def lead_multichannel_scripts(
        lead_id: int,
        variant: int | None = Query(default=None),
        include_portfolio: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Generate dossier-grounded Email, Instagram DM, Facebook Message, and WhatsApp scripts."""
        from app.services.intelligence_card import get_cached_intelligence_card

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        intel_card, cache_hit = get_cached_intelligence_card(db, lead)
        bundle = build_multichannel_scripts(
            lead, variant=variant, include_portfolio=include_portfolio
        )
        ch = evaluate_lead_free_channels(lead)
        db.commit()
        wa_send_url = (
            build_whatsapp_send_url(ch["whatsapp_e164"], str(bundle["whatsapp_message"]))
            if ch["whatsapp_capable"]
            else None
        )
        return {
            **bundle,
            "intelligence_cache_hit": cache_hit,
            "intelligence_card": intel_card,
            "search_url": build_google_search_url(lead),
            "whatsapp_capable": ch["whatsapp_capable"],
            "whatsapp_status": ch["whatsapp_status"],
            "whatsapp_e164": ch["whatsapp_e164"],
            "whatsapp_send_url": wa_send_url,
            "whatsapp_reason": ch["whatsapp_reason"],
        }

    @app.post("/assistant/leads/{lead_id}/multichannel/regenerate", tags=["assistant"])
    def regenerate_lead_multichannel_scripts(
        lead_id: int,
        variant: int | None = Query(default=None),
        include_portfolio: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Regenerate fresh 4-channel copy from existing researched dossier WITHOUT re-running web research."""
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        meta = dict(lead.metadata_json or {})
        next_variant = int(variant) if variant is not None else int(meta.get("copy_variant") or 0) + 1
        meta["copy_variant"] = next_variant
        bundle = build_multichannel_scripts(
            lead, variant=next_variant, include_portfolio=include_portfolio
        )
        meta["last_outreach_quality"] = {
            "quality_score": bundle.get("quality_score"),
            "outreach_angle": bundle.get("outreach_angle"),
            "angle_reason": bundle.get("angle_reason"),
            "variant": next_variant,
        }
        lead.metadata_json = meta
        ch = evaluate_lead_free_channels(lead)
        db.commit()
        wa_send_url = (
            build_whatsapp_send_url(ch["whatsapp_e164"], str(bundle["whatsapp_message"]))
            if ch["whatsapp_capable"]
            else None
        )
        return {
            **bundle,
            "search_url": build_google_search_url(lead),
            "whatsapp_capable": ch["whatsapp_capable"],
            "whatsapp_status": ch["whatsapp_status"],
            "whatsapp_e164": ch["whatsapp_e164"],
            "whatsapp_send_url": wa_send_url,
            "whatsapp_reason": ch["whatsapp_reason"],
        }

    @app.post("/leads/{lead_id}/language", tags=["leads"])
    async def set_lead_language(
        lead_id: int,
        payload: dict[str, Any],
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Set a manual outreach language override for a lead and optionally regenerate its draft sequence."""
        from app.services.research_intelligence import detect_communication_language

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        raw_lang = str(payload.get("language_code") or "").strip().lower()
        if not raw_lang or len(raw_lang) > 12:
            raise HTTPException(status_code=400, detail="Valid language_code is required (e.g. en, fr, de, es, nl, ar).")
        info = detect_communication_language(country_code=lead.country_code, manual_override=raw_lang)
        meta = dict(lead.metadata_json or {})
        meta["manual_language_override"] = str(info["code"]).split("-", 1)[0]
        meta["detected_language"] = str(info["code"])
        meta["detected_language_name"] = str(info["name"])
        lead.preferred_language = str(info["code"]).split("-", 1)[0]
        lead.metadata_json = meta
        db.commit()

        regenerated = False
        if bool(payload.get("regenerate", False)):
            seq, outcome, _w, _fb = await generate_drafts_for_lead(db, lead, regenerate=True)
            regenerated = seq is not None and outcome in ("created", "regenerated")
        return {
            "lead_id": lead.id,
            "language_code": lead.preferred_language,
            "language_name": str(info["name"]),
            "regenerated": regenerated,
        }

    @app.get("/analytics/conversion-memory", tags=["analytics"])
    def conversion_memory_analytics(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Summarize real recorded sent/delivered/bounced/replied outcomes by niche, country, and language."""
        rows = db.execute(
            select(
                Lead.niche_key,
                Lead.country_code,
                Lead.preferred_language,
                Message.status,
                Message.direction,
                Message.sentiment,
            )
            .join(Message, Message.lead_id == Lead.id)
            .where(Message.dry_run.is_(False))
        ).all()

        def _bucket() -> dict[str, int]:
            return {"sent": 0, "delivered": 0, "bounced": 0, "replied": 0, "positive": 0}

        by_niche: dict[str, dict[str, int]] = {}
        by_country: dict[str, dict[str, int]] = {}
        by_language: dict[str, dict[str, int]] = {}
        totals = _bucket()

        for niche, country, lang, status, direction, sentiment in rows:
            n_key = str(niche or "unknown")
            c_key = str(country or "unknown").upper()
            l_key = str(lang or "en").lower().split("-", 1)[0]
            for d, k in ((by_niche, n_key), (by_country, c_key), (by_language, l_key)):
                if k not in d:
                    d[k] = _bucket()
            if direction == "out" and status in ("sent", "bounced"):
                totals["sent"] += 1
                by_niche[n_key]["sent"] += 1
                by_country[c_key]["sent"] += 1
                by_language[l_key]["sent"] += 1
                if status == "sent":
                    totals["delivered"] += 1
                    by_niche[n_key]["delivered"] += 1
                    by_country[c_key]["delivered"] += 1
                    by_language[l_key]["delivered"] += 1
                elif status == "bounced":
                    totals["bounced"] += 1
                    by_niche[n_key]["bounced"] += 1
                    by_country[c_key]["bounced"] += 1
                    by_language[l_key]["bounced"] += 1
            elif direction == "in" and status == "received" and sentiment != "ooo":
                totals["replied"] += 1
                by_niche[n_key]["replied"] += 1
                by_country[c_key]["replied"] += 1
                by_language[l_key]["replied"] += 1
                if sentiment == "positive":
                    totals["positive"] += 1
                    by_niche[n_key]["positive"] += 1
                    by_country[c_key]["positive"] += 1
                    by_language[l_key]["positive"] += 1

        def _ranked(group: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
            out = []
            for key, stats in group.items():
                delivered = stats["delivered"]
                sent = stats["sent"]
                out.append({
                    "key": key,
                    **stats,
                    "reply_rate": round((stats["replied"] / delivered) * 100.0, 1) if delivered > 0 else 0.0,
                    "bounce_rate": round((stats["bounced"] / sent) * 100.0, 1) if sent > 0 else 0.0,
                })
            out.sort(key=lambda r: (r["positive"], r["replied"], r["delivered"]), reverse=True)
            return out

        return {
            "totals": totals,
            "by_niche": _ranked(by_niche),
            "by_country": _ranked(by_country),
            "by_language": _ranked(by_language),
        }

    @app.get("/assistant/leads/{lead_id}/dm-script", tags=["assistant"])
    def lead_dm_script(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        script = build_dm_script(lead)
        ch = evaluate_lead_free_channels(lead)
        db.commit()
        wa_send_url = (
            build_whatsapp_send_url(ch["whatsapp_e164"], script)
            if ch["whatsapp_capable"]
            else None
        )
        return {
            "lead_id": lead.id,
            "business_name": lead.business_name,
            "script": script,
            "search_url": build_google_search_url(lead),
            "whatsapp_capable": ch["whatsapp_capable"],
            "whatsapp_status": ch["whatsapp_status"],
            "whatsapp_e164": ch["whatsapp_e164"],
            "whatsapp_send_url": wa_send_url,
            "whatsapp_reason": ch["whatsapp_reason"],
        }

    @app.get("/leads/{lead_id}/intelligence", tags=["leads"])
    def get_lead_intelligence_card(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Return cached AI Business Intelligence Card (auto-rebuilds only on miss or evidence change)."""
        from app.services.intelligence_card import get_cached_intelligence_card

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        card, cache_hit = get_cached_intelligence_card(db, lead)
        return {"lead_id": lead.id, "cache_hit": cache_hit, **card}

    @app.post("/leads/{lead_id}/intelligence/refresh", tags=["leads"])
    async def refresh_lead_intelligence_card_endpoint(
        lead_id: int,
        use_gemini: bool = Query(default=True),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Force refresh of the cached Business Intelligence Card (optional Gemini enrichment)."""
        from app.services.intelligence_card import refresh_intelligence_card

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        card = await refresh_intelligence_card(db, lead, use_gemini=use_gemini)
        return {"lead_id": lead.id, "cache_hit": False, **card}

    @app.get("/leads/{lead_id}/qualification", tags=["leads"])
    def get_lead_qualification(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Return the transparent 5-factor qualification breakdown for a single lead."""
        from app.services.qualification import evaluate_lead_qualification

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        res = evaluate_lead_qualification(lead, audit=lead.audit, contacts=list(lead.contacts or []))
        return {"lead_id": lead.id, "business_name": lead.business_name, **res.to_dict()}

    @app.post("/leads/{lead_id}/verify-whatsapp", tags=["leads"])
    async def verify_lead_whatsapp_endpoint(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Convert a lead's phone number to a wa.me link and run an honest live HTTP probe."""
        from app.services.qualification import apply_unified_qualification

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        res = await probe_and_save_lead_whatsapp(lead)
        apply_unified_qualification(db, lead, update_lead_status=True)
        db.commit()
        return {"lead_id": lead.id, "business_name": lead.business_name, **res}

    @app.post("/leads/{lead_id}/research-website", tags=["leads"])
    async def research_lead_website_again(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Run a fresh multi-query website discovery, identity verification & multi-page audit cycle."""
        from app.services.website_discovery import run_multi_stage_website_discovery

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")

        existing_emails = list(
            db.execute(select(Contact.email).where(Contact.lead_id == lead.id)).scalars().all()
        )
        d_rep = await run_multi_stage_website_discovery(
            business_name=lead.business_name,
            city=lead.city,
            country_code=lead.country_code,
            niche_key=lead.niche_key,
            phone=lead.phone,
            address=lead.address,
            existing_website_url=lead.website_url,
            existing_social_url=lead.social_url,
            existing_emails=existing_emails,
        )
        meta = dict(lead.metadata_json or {})
        meta["discovery_report"] = d_rep.to_dict()
        lead.metadata_json = meta
        lead.discovery_status = d_rep.existence_status
        if d_rep.social_url_found and not lead.social_url:
            lead.social_url = d_rep.social_url_found
        # Only update website_url when discovery accepted a credible candidate (never overwrite with empty!)
        if d_rep.accepted_url and d_rep.accepted_root:
            if not lead.website_url or d_rep.existence_status == "WEBSITE_VERIFIED":
                lead.website_url = d_rep.accepted_url
                lead.root_domain = d_rep.accepted_root

        audit_res = await audit_lead_website(lead, use_pagespeed=False)
        # Never turn inconclusive search (quota exhausted / disabled) into a false NO_WEBSITE_FOUND HOT lead!
        if not lead.website_url and d_rep.existence_status == "DISCOVERY_INCONCLUSIVE":
            audit_res.existence_status = "DISCOVERY_INCONCLUSIVE"
            audit_res.website_status = "UNKNOWN"
            audit_res.opportunity_type = "INSUFFICIENT_EVIDENCE"
            audit_res.qualification_label = "NEEDS_REVIEW"
            audit_res.need_bucket = "needs_review"
            audit_res.need_score = 30
            audit_res.reasons = [d_rep.summary]
        elif not lead.website_url and d_rep.existence_status in ("SOCIAL_ONLY", "DIRECTORY_ONLY"):
            audit_res.existence_status = d_rep.existence_status

        persist_lead_audit(db, lead, audit_res)
        db.commit()
        return {
            "lead_id": lead.id,
            "business_name": lead.business_name,
            "discovery_report": d_rep.to_dict(),
            "website_status": audit_res.website_status,
            "existence_status": audit_res.existence_status,
            "availability_status": audit_res.availability_status,
            "opportunity_type": audit_res.opportunity_type,
            "detected_language": audit_res.detected_language,
            "identity_status": audit_res.identity_status,
            "identity_confidence": audit_res.identity_confidence,
            "qualification_label": audit_res.qualification_label,
        }

    @app.get("/leads/{lead_id}/discovery-evidence", tags=["leads"])
    def get_lead_discovery_evidence(
        lead_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Return complete explainable website discovery, audit & provider evidence for one lead."""
        from app.adapters.search_api import get_search_provider_health

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        meta = dict(lead.metadata_json or {})
        audit = lead.audit
        contacts = db.execute(select(Contact).where(Contact.lead_id == lead.id)).scalars().all()
        return {
            "lead_id": lead.id,
            "business_identity": {
                "business_name": lead.business_name,
                "city": lead.city,
                "country_code": lead.country_code,
                "niche_key": lead.niche_key,
                "identity_status": lead.identity_status or "UNVERIFIED",
                "identity_confidence": lead.identity_confidence,
                "evidence": meta.get("identity_evidence") or [],
                "conflicts": meta.get("identity_conflicts") or [],
            },
            "website_discovery": meta.get("discovery_report") or {
                "existence_status": lead.discovery_status or "UNKNOWN",
                "queries_performed": [],
                "provider_statuses": {},
                "candidates_examined": 0,
                "accepted_evidence": [],
                "rejected_candidates": [],
                "summary": "No multi-stage discovery run recorded yet — click 'Research Website Again'.",
            },
            "website_audit": {
                "website_url": lead.website_url,
                "final_url": audit.final_url if audit else None,
                "existence_status": (audit.existence_status if audit else None) or lead.discovery_status or "UNKNOWN",
                "availability_status": (audit.availability_status if audit else None) or "UNKNOWN",
                "website_status": (audit.website_status if audit else None) or "UNKNOWN",
                "opportunity_type": (audit.opportunity_type if audit else None) or lead.opportunity_type,
                "opportunity_notes": meta.get("opportunity_notes") or [],
                "detected_language": (audit.detected_language if audit else None) or lead.preferred_language,
                "pages_inspected": (audit.pages_inspected_json if audit else None) or [],
                "services_found": meta.get("services_found") or [],
                "detected_tech": audit.detected_tech if audit else None,
                "has_booking_cta": audit.has_booking_cta if audit else None,
                "has_contact_form": audit.has_contact_form if audit else None,
            },
            "contacts": [
                {
                    "email": c.email,
                    "source": c.source,
                    "verification_status": c.verification_status,
                    "email_status": c.email_status,
                    "ownership_confidence": c.ownership_confidence,
                }
                for c in contacts
            ],
            "search_provider_health": get_search_provider_health(),
        }

    @app.get("/leads/{lead_id}/channel-messages", tags=["leads"])
    def lead_channel_messages(
        lead_id: int,
        language: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Generate distinct, platform-native WhatsApp, Facebook DM & Contact Form messages with quality scores."""
        from app.services.outreach_quality import generate_channel_message

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        return {
            "lead_id": lead.id,
            "business_name": lead.business_name,
            "channels": {
                ch: generate_channel_message(lead, channel=ch, language_override=language)
                for ch in ("whatsapp", "facebook", "contact_form")
            },
        }

    @app.get("/analytics/conversion", tags=["dashboard"])
    def analytics_conversion(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Honest Phase 16 conversion analytics from actual recorded outcomes only."""
        from app.services.outreach_quality import build_conversion_analytics

        return build_conversion_analytics(db)

    @app.get("/search/provider-health", tags=["discovery"])
    def search_provider_health() -> dict[str, Any]:
        """Expose honest live search provider availability (never hiding quota exhaustion)."""
        from app.adapters.search_api import get_search_provider_health

        cfg = get_settings()
        return {
            "configured_provider": cfg.search_api_provider,
            "is_configured": SearchAPIAdapter(settings=cfg).is_configured,
            **get_search_provider_health(),
        }

    @app.get("/assistant/hit-list", tags=["assistant"])
    def fast_close_hit_list(
        limit: int = Query(default=12, ge=1, le=30),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        """Top multi-channel prospects (Opened emails first, then WhatsApp + IG/FB + Verified Email)."""
        leads = (
            db.execute(
                select(Lead)
                .options(joinedload(Lead.audit), joinedload(Lead.sequence))
                .where(
                    Lead.need_bucket.in_(("hot", "warm")),
                    Lead.status.not_in(("skipped", "suppressed", "bounced", "won")),
                )
                .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
                .limit(60)
            )
            .unique()
            .scalars()
            .all()
        )
        lead_ids = [l.id for l in leads]
        email_map: dict[int, str] = {}
        if lead_ids:
            for lid, em in db.execute(
                select(Contact.lead_id, Contact.email).where(
                    Contact.lead_id.in_(lead_ids),
                    Contact.is_primary.is_(True),
                    Contact.verification_status == "valid",
                )
            ).all():
                email_map[lid] = em

        scored_items: list[tuple[int, dict[str, Any]]] = []
        for lead in leads:
            em = email_map.get(lead.id)
            flags = get_lead_quality_flags(lead, recipient_email=em)
            if any(f["level"] == "danger" for f in flags):
                continue
            meta = lead.metadata_json or {}
            wa_capable = bool(meta.get("whatsapp_capable"))
            wa_e164 = meta.get("whatsapp_e164") if wa_capable else None
            has_social = bool(lead.social_url)
            if not (wa_capable or has_social or em):
                continue

            dm_text = build_dm_script(lead)
            wa_send_url = (
                build_whatsapp_send_url(wa_e164, dm_text)
                if (wa_capable and wa_e164)
                else None
            )
            seq = lead.sequence
            sit_code, sit_label = classify_lead_situation(lead)
            opens = int(meta.get("email_opens") or 0)
            human_opens = int(meta.get("human_opens") or 0)
            priority = (
                int(lead.need_score or 0)
                + (85 if human_opens >= 2 else 0)
                + (55 if opens > 0 else 0)
                + (40 if wa_capable else 0)
                + (18 if has_social else 0)
                + (15 if em else 0)
                + (10 if meta.get("google_rating") else 0)
            )
            scored_items.append(
                (
                    priority,
                    {
                        "lead_id": lead.id,
                        "business_name": lead.business_name,
                        "decision_maker_name": meta.get("decision_maker_name"),
                        "city": lead.city,
                        "country_code": lead.country_code,
                        "need_score": lead.need_score,
                        "need_bucket": lead.need_bucket,
                        "situation_code": sit_code,
                        "situation_label": sit_label,
                        "google_rating": meta.get("google_rating"),
                        "google_review_count": meta.get("google_review_count"),
                        "primary_email": em,
                        "social_url": lead.social_url,
                        "whatsapp_capable": wa_capable,
                        "whatsapp_e164": wa_e164,
                        "whatsapp_send_url": wa_send_url,
                        "dm_script": dm_text,
                        "email_opens": opens,
                        "human_opens": human_opens,
                        "hot_opener": bool(meta.get("hot_opener")),
                        "last_open_client": meta.get("last_open_client"),
                        "sequence_id": seq.id if seq else None,
                        "sequence_state": seq.state if seq else None,
                        "lead_status": lead.status,
                    },
                )
            )

        scored_items.sort(key=lambda pair: pair[0], reverse=True)
        return [item for _prio, item in scored_items[:limit]]

    @app.get("/analytics/performance", tags=["dashboard"])
    def analytics_performance(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Live conversion leaderboard across campaigns/niches + A/B open-pixel comparison."""
        campaigns = db.execute(select(Campaign)).scalars().all()
        sent_by_camp = dict(
            db.execute(
                select(Lead.campaign_id, func.count(func.distinct(Message.lead_id)))
                .join(Message, Message.lead_id == Lead.id)
                .where(Message.direction == "out", Message.status == "sent")
                .group_by(Lead.campaign_id)
            ).all()
        )
        opened_by_camp = dict(
            db.execute(
                select(SendLog.campaign_id, func.count(func.distinct(SendLog.lead_id)))
                .where(SendLog.event_type == "email_open")
                .group_by(SendLog.campaign_id)
            ).all()
        )
        replied_by_camp = dict(
            db.execute(
                select(Lead.campaign_id, func.count(Lead.id))
                .where(Lead.status.in_(("replied", "won")))
                .group_by(Lead.campaign_id)
            ).all()
        )

        rows: list[dict[str, Any]] = []
        for c in campaigns:
            sent_cnt = int(sent_by_camp.get(c.id, 0))
            open_cnt = int(opened_by_camp.get(c.id, 0))
            rep_cnt = int(replied_by_camp.get(c.id, 0))
            rows.append(
                {
                    "campaign_id": c.id,
                    "name": c.name,
                    "city": c.city,
                    "country_code": c.country_code,
                    "niche_key": c.niche_key,
                    "leads_emailed": sent_cnt,
                    "leads_opened": open_cnt,
                    "open_rate": round(open_cnt / sent_cnt, 3) if sent_cnt else 0.0,
                    "replies": rep_cnt,
                    "reply_rate": round(rep_cnt / sent_cnt, 3) if sent_cnt else 0.0,
                }
            )
        rows.sort(
            key=lambda r: (r["replies"], r["leads_opened"], r["leads_emailed"]),
            reverse=True,
        )

        sent_msgs = db.execute(
            select(Message.id, Message.lead_id).where(
                Message.direction == "out", Message.status == "sent", Message.step == 1
            )
        ).all()
        replied_lead_ids = set(
            db.execute(
                select(Lead.id).where(Lead.status.in_(("replied", "won")))
            ).scalars().all()
        )
        even_sent = sum(1 for mid, _ in sent_msgs if mid % 2 == 0)
        odd_sent = sum(1 for mid, _ in sent_msgs if mid % 2 == 1)
        even_rep = sum(1 for mid, lid in sent_msgs if mid % 2 == 0 and lid in replied_lead_ids)
        odd_rep = sum(1 for mid, lid in sent_msgs if mid % 2 == 1 and lid in replied_lead_ids)

        return {
            "campaigns": rows,
            "ab_tracking": {
                "mode": str(get_runtime_setting(db, "open_tracking_mode", "off") or "off"),
                "pixel_arm_sent": even_sent,
                "pixel_arm_replies": even_rep,
                "plain_arm_sent": odd_sent,
                "plain_arm_replies": odd_rep,
            },
        }

    @app.post("/mail/deliverability-check", tags=["safety"])
    def run_seed_deliverability_check(
        payload: SeedDeliverabilityRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Send a realistic sample outreach email to a seed Gmail/Outlook inbox to verify Primary tab landing."""
        clean_seed = normalize_email(payload.seed_email)
        if not clean_seed:
            raise HTTPException(status_code=400, detail="Enter a valid seed email address.")
        cfg = get_settings()
        is_dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
        sample_subject = "your clinic on 17b street"
        sample_body = (
            "Hi Dr. Sarah,\n\n"
            "Noticed Oakwood Dental on 17B Street doesn't have a standalone website linked on Google right now. "
            "I'm an independent web developer and build clean, mobile-ready 3–5 page sites in 5–7 days for a flat fixed quote "
            "so patients can check treatments and request appointments easily.\n\n"
            "Would you be open to a quick 1-page outline of how it could look?\n\n"
            f"Best,\n{cfg.sender_name}\n{cfg.sender_title}\n\n"
            "If this isn't relevant, just reply 'no' and I won't reach out again."
        )
        html_body: str | None = None
        if payload.include_open_pixel:
            pixel_url = build_open_pixel_url(0, settings=cfg)
            html_body = build_tracked_html_body(sample_body, pixel_url)

        res = GmailSMTPAdapter(settings=cfg).send(
            OutgoingEmail(
                to_email=clean_seed,
                subject=sample_subject,
                body=sample_body,
                from_email=cfg.sender_email,
                from_name=cfg.sender_name,
                html_body=html_body,
            ),
            dry_run=is_dry_run,
        )
        return {
            "success": res.success,
            "dry_run": res.dry_run,
            "to": clean_seed,
            "included_open_pixel": payload.include_open_pixel,
            "rfc_message_id": res.rfc_message_id,
            "error": res.error,
        }

    @app.get(
        "/assistant/messages/{message_id}/reply-suggestion", tags=["assistant"]
    )
    def reply_suggestion(
        message_id: int, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        message = db.get(Message, message_id)
        if message is None or message.direction != "in":
            raise HTTPException(
                status_code=404, detail=f"Inbound message {message_id} not found."
            )
        if message.status != "received":
            raise HTTPException(
                status_code=409,
                detail="Reply suggestions are only available for received messages.",
            )
        lead = db.get(Lead, message.lead_id)
        return build_reply_suggestion(lead, message)

    @app.patch("/leads/{lead_id}/status", tags=["leads"])
    def update_lead_status(
        lead_id: int,
        payload: LeadStatusUpdateRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        lead.status = payload.status
        db.commit()
        return {"id": lead.id, "status": lead.status}

    def remove_lead(lead_id: int, db: Session) -> dict[str, Any]:
        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found.")
        record_lead_tombstone(db, lead, reason="deleted")
        # Direct SQL cascade avoids 6+ slow ORM lazy-load roundtrips over remote Neon Postgres
        db.execute(delete(SendLog).where(SendLog.lead_id == lead_id))
        db.execute(delete(Message).where(Message.lead_id == lead_id))
        db.execute(delete(Sequence).where(Sequence.lead_id == lead_id))
        db.execute(delete(Contact).where(Contact.lead_id == lead_id))
        db.execute(delete(WebsiteAudit).where(WebsiteAudit.lead_id == lead_id))
        db.execute(delete(Lead).where(Lead.id == lead_id))
        db.commit()
        return {"deleted": True, "id": lead_id}

    @app.post("/leads/bulk-action", tags=["leads"])
    def bulk_leads_action(
        payload: BulkLeadActionRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Bulk clear unapproved leads (allowing fresh re-search) or permanently delete & block them."""
        unique_ids = list(dict.fromkeys(payload.lead_ids))
        protected_ids = (
            _get_protected_lead_ids(db, lead_ids=unique_ids)
            if payload.protect_approved_and_sent
            else set()
        )
        target_ids = [lid for lid in unique_ids if lid not in protected_ids]
        if not target_ids:
            return {
                "action": payload.action,
                "deleted": 0,
                "protected_skipped": len(protected_ids),
                "blocked_rediscovery": payload.action == "delete_and_block",
            }

        target_leads = (
            db.execute(select(Lead).where(Lead.id.in_(target_ids))).scalars().all()
        )
        affected_campaign_ids = {int(l.campaign_id) for l in target_leads}

        if payload.action == "delete_and_block":
            record_lead_tombstones_batch(db, target_leads, default_reason="deleted")

        removed = _bulk_cascade_delete_leads(db, [l.id for l in target_leads])
        if payload.action == "clear_allow_research" and affected_campaign_ids:
            for camp in (
                db.execute(
                    select(Campaign).where(Campaign.id.in_(affected_campaign_ids))
                )
                .scalars()
                .all()
            ):
                camp.last_scan_at = None

        db.commit()
        return {
            "action": payload.action,
            "deleted": removed,
            "protected_skipped": len(protected_ids),
            "blocked_rediscovery": payload.action == "delete_and_block",
        }

    @app.delete("/leads/{lead_id}", tags=["leads"])
    def delete_lead(lead_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
        return remove_lead(lead_id, db)

    @app.post("/leads/{lead_id}/delete", tags=["leads"])
    def delete_lead_compat(lead_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
        return remove_lead(lead_id, db)

    @app.get("/suppression", tags=["safety"])
    def list_suppression(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
        rows = db.execute(
            select(SuppressionEntry).order_by(SuppressionEntry.id.desc())
        ).scalars().all()
        return [
            {
                "id": r.id,
                "value": r.value,
                "entry_type": r.entry_type,
                "reason": r.reason,
                "notes": r.notes,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    @app.post("/leads/bulk-suppress", tags=["leads"])
    def bulk_suppress_leads(
        payload: dict[str, Any], db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Suppress emails/domains for checked leads and remove/block them from outreach."""
        raw_ids = [int(x) for x in (payload.get("lead_ids") or [])]
        suppressed = 0
        leads = db.execute(select(Lead).where(Lead.id.in_(raw_ids))).scalars().all() if raw_ids else []
        for lead in leads:
            vals: list[tuple[str, str]] = []
            for c in lead.contacts or []:
                em = normalize_email(c.email)
                if em:
                    vals.append((em, "email"))
            if lead.root_domain:
                vals.append((lead.root_domain.strip().lower().removeprefix("www."), "domain"))
            for val, etype in vals:
                if db.execute(select(SuppressionEntry).where(SuppressionEntry.value == val)).scalar_one_or_none() is None:
                    db.add(SuppressionEntry(value=val, entry_type=etype, reason="manual_suppress"))
                    suppressed += 1
            for seq in lead.sequences or []:
                for m in seq.messages or []:
                    if m.status != "sent":
                        m.status = "cancelled"
                if seq.state in ("draft", "approved", "active"):
                    seq.state = "stopped"
            record_lead_tombstone(db, lead, reason="deleted")
            lead.status = "suppressed"
        db.commit()
        return {"suppressed": suppressed, "leads_updated": len(leads)}

    @app.delete("/suppression/{entry_id}", tags=["safety"])
    def delete_suppression_entry(entry_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
        row = db.get(SuppressionEntry, entry_id)
        if row is None:
            raise HTTPException(status_code=404, detail="Suppression entry not found.")
        db.delete(row)
        db.commit()
        return {"deleted": True, "id": entry_id}

    @app.post("/suppression", tags=["safety"], status_code=201)
    def add_suppression_entry(
        payload: SuppressionCreateRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        raw = payload.value.strip().lower()
        if payload.entry_type == "email":
            clean = normalize_email(raw)
            if not clean:
                raise HTTPException(status_code=400, detail="Invalid email address.")
        else:
            clean = raw.removeprefix("www.")
        existing = db.execute(
            select(SuppressionEntry).where(SuppressionEntry.value == clean)
        ).scalar_one_or_none()
        if existing is not None:
            return {"id": existing.id, "value": existing.value, "reason": existing.reason}
        entry = SuppressionEntry(
            value=clean,
            entry_type=payload.entry_type,
            reason=payload.reason,
            notes=payload.notes,
        )
        db.add(entry)
        db.commit()
        db.refresh(entry)
        return {"id": entry.id, "value": entry.value, "reason": entry.reason}

    @app.post("/mail/test-connection", tags=["safety"])
    def test_mail_connection() -> dict[str, Any]:
        adapter = GmailSMTPAdapter(settings=get_settings())
        return adapter.test_connection()

    @app.get("/settings/mailboxes", tags=["safety"])
    def list_connected_mailboxes(db: Session = Depends(get_db)) -> dict[str, Any]:
        from app.services.mailboxes import extras_capacity, mailbox_status, primary_daily_cap

        cfg = get_settings()
        items = mailbox_status(db, cfg)
        return {
            "mailboxes": items,
            "total_daily_cap": primary_daily_cap(db, cfg) + extras_capacity(db, cfg),
            "sent_today": count_sent_today(db),
            "max_extra": 4,
        }

    @app.post("/settings/mailboxes", tags=["safety"])
    def upsert_extra_mailbox(
        payload: MailboxUpsertRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        from app.services.mailboxes import (
            adapter_for_record,
            add_or_update_mailbox,
            extras_capacity,
            mailbox_status,
            primary_daily_cap,
        )

        cfg = get_settings()
        try:
            rec = add_or_update_mailbox(
                db,
                cfg,
                email=payload.email,
                app_password=payload.app_password,
                label=payload.label,
                daily_cap=payload.daily_cap,
                enabled=payload.enabled,
                smtp_host=payload.smtp_host,
                smtp_port=payload.smtp_port,
                imap_host=payload.imap_host,
                imap_port=payload.imap_port,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        conn = (
            adapter_for_record(cfg, rec).test_connection()
            if payload.test_connection
            else {"ok": None, "smtp_ok": None, "imap_ok": None, "error": None}
        )
        return {
            "saved": True,
            "email": rec["email"],
            "connection": conn,
            "mailboxes": mailbox_status(db, cfg),
            "total_daily_cap": primary_daily_cap(db, cfg) + extras_capacity(db, cfg),
        }

    @app.patch("/settings/mailboxes/{mailbox_email}/toggle", tags=["safety"])
    def toggle_extra_mailbox(
        mailbox_email: str,
        payload: MailboxToggleRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from app.services.mailboxes import mailbox_status, set_mailbox_enabled

        if not set_mailbox_enabled(db, mailbox_email, payload.enabled):
            raise HTTPException(status_code=404, detail="Extra mailbox not found.")
        return {"ok": True, "mailboxes": mailbox_status(db, get_settings())}

    @app.post("/settings/mailboxes/{mailbox_email}/test", tags=["safety"])
    def test_extra_mailbox(mailbox_email: str, db: Session = Depends(get_db)) -> dict[str, Any]:
        from app.services.mailboxes import adapter_for_record, load_extra_mailboxes

        cfg = get_settings()
        target = mailbox_email.strip().lower()
        if target == cfg.sender_email.strip().lower():
            return GmailSMTPAdapter(settings=cfg).test_connection()
        rec = next((r for r in load_extra_mailboxes(db) if str(r.get("email") or "").lower() == target), None)
        if rec is None:
            raise HTTPException(status_code=404, detail="Mailbox not found.")
        return adapter_for_record(cfg, rec).test_connection()

    @app.delete("/settings/mailboxes/{mailbox_email}", tags=["safety"])
    def delete_extra_mailbox(mailbox_email: str, db: Session = Depends(get_db)) -> dict[str, Any]:
        from app.services.mailboxes import extras_capacity, mailbox_status, primary_daily_cap, remove_mailbox

        cfg = get_settings()
        if not remove_mailbox(db, mailbox_email):
            raise HTTPException(status_code=404, detail="Extra mailbox not found.")
        return {
            "deleted": True,
            "mailboxes": mailbox_status(db, cfg),
            "total_daily_cap": primary_daily_cap(db, cfg) + extras_capacity(db, cfg),
        }

    @app.post("/settings/mail-credentials", tags=["safety"])
    def save_mail_credentials(
        payload: MailCredentialsRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        from app.services.env_store import update_env_values

        clean_email = normalize_email(payload.sender_email)
        if not clean_email:
            raise HTTPException(status_code=400, detail="Please enter a valid email address.")

        # Strip accidental spaces Google shows inside 16-char App Passwords (e.g. "abcd efgh ...")
        clean_pw = payload.smtp_password.strip().replace(" ", "")
        if not clean_pw:
            raise HTTPException(status_code=400, detail="App Password cannot be empty.")

        updates = {
            "SENDER_EMAIL": clean_email,
            "SENDER_NAME": payload.sender_name.strip(),
            "SENDER_TITLE": payload.sender_title.strip(),
            "SENDER_PORTFOLIO_URL": payload.sender_portfolio_url.strip(),
            "SMTP_PASSWORD": clean_pw,
            "SMTP_HOST": payload.smtp_host.strip(),
            "SMTP_PORT": str(payload.smtp_port),
            "IMAP_HOST": payload.imap_host.strip(),
            "IMAP_PORT": str(payload.imap_port),
        }
        update_env_values(updates)
        get_settings.cache_clear()
        cfg = get_settings()

        # Keep non-secret runtime settings in sync
        set_runtime_setting(db, "sender_email", cfg.sender_email)
        set_runtime_setting(db, "sender_name", cfg.sender_name)
        set_runtime_setting(db, "sender_title", cfg.sender_title)
        set_runtime_setting(db, "sender_portfolio_url", cfg.sender_portfolio_url)

        conn_result = (
            GmailSMTPAdapter(settings=cfg).test_connection()
            if payload.test_connection
            else {"ok": None, "smtp_ok": None, "imap_ok": None, "error": None}
        )
        return {
            "saved": True,
            "sender_email": cfg.sender_email,
            "is_gmail_address": cfg.is_gmail_address,
            "hard_daily_ceiling": cfg.hard_daily_ceiling,
            "connection": conn_result,
        }

    @app.post("/settings/search-api", tags=["safety"])
    def save_search_api_config(payload: SearchAPIConfigRequest) -> dict[str, Any]:
        from app.services.env_store import update_env_values
        from app.adapters.search_api import SearchAPIAdapter

        update_env_values(
            {
                "SEARCH_API_PROVIDER": payload.provider,
                "SEARCH_API_KEY": payload.api_key.strip(),
                "SEARCH_ENGINE_ID": payload.search_engine_id.strip(),
            }
        )
        get_settings.cache_clear()
        cfg = get_settings()
        return {
            "saved": True,
            "provider": cfg.search_api_provider,
            "configured": SearchAPIAdapter(settings=cfg).is_configured,
        }

    @app.post("/settings/llm", tags=["safety"])
    async def save_llm_config(payload: LLMConfigRequest) -> dict[str, Any]:
        from app.services.env_store import update_env_values

        cfg_before = get_settings()
        updates: dict[str, str] = {
            "LLM_PROVIDER": payload.provider,
            "LLM_MODEL": payload.model.strip() or "gemini-3-flash-preview",
        }
        clean_key = payload.api_key.strip()
        if payload.provider == "gemini" and clean_key:
            updates["GEMINI_API_KEY"] = clean_key
        elif payload.provider == "openai" and clean_key:
            updates["OPENAI_API_KEY"] = clean_key

        if cfg_before.app_env != "test":
            update_env_values(updates)
        get_settings.cache_clear()
        cfg = get_settings()

        effective_key = clean_key or (
            cfg.gemini_api_key if payload.provider == "gemini" else cfg.openai_api_key
        )
        test_res: dict[str, Any] = {"ok": True, "model": updates["LLM_MODEL"], "error": None}
        if payload.provider == "gemini" and payload.test_connection:
            test_res = await test_gemini_api_key(effective_key, updates["LLM_MODEL"])
        return {
            "saved": True,
            "provider": payload.provider,
            "model": updates["LLM_MODEL"],
            "configured": bool(effective_key) if payload.provider != "template" else True,
            "test": test_res,
        }

    @app.post("/drafts/regenerate-all-open", tags=["copy"])
    async def regenerate_all_open_drafts(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Regenerate all unsent draft/approved sequences using the active copywriter (e.g. Gemini)."""
        seqs = (
            db.execute(
                select(Sequence).where(Sequence.state.in_(("draft", "approved")))
            )
            .scalars()
            .all()
        )
        regenerated = 0
        used_fallback = 0
        for seq in seqs:
            if seq.lead is None:
                continue
            _s, outcome, _w, fb = await generate_drafts_for_lead(
                db, seq.lead, regenerate=True
            )
            if outcome in ("created", "regenerated"):
                regenerated += 1
                if fb:
                    used_fallback += 1
        db.commit()
        cfg = get_settings()
        return {
            "regenerated": regenerated,
            "used_fallback": used_fallback,
            "llm_provider": cfg.llm_provider,
            "llm_model": cfg.llm_model or "gemini-3-flash-preview",
        }

    @app.post("/settings/google-places", tags=["safety"])
    async def save_google_places_config(payload: GooglePlacesConfigRequest) -> dict[str, Any]:
        from app.services.env_store import update_env_values

        cfg_before = get_settings()
        clean_key = payload.api_key.strip()
        if cfg_before.app_env != "test":
            update_env_values({"GOOGLE_PLACES_API_KEY": clean_key})
        get_settings.cache_clear()
        cfg = get_settings()

        test_res: dict[str, Any] = {"ok": True, "error": None}
        if clean_key and payload.test_connection:
            test_res = await test_google_places_key(clean_key)
        return {
            "saved": True,
            "configured": bool(clean_key),
            "test": test_res,
        }

    @app.post("/campaigns/{campaign_id}/enrich-reviews", tags=["audit"])
    async def enrich_campaign_reviews(
        campaign_id: int,
        limit: int = Query(default=25, ge=1, le=100),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        try:
            summary = await run_campaign_places_enrichment(db, campaign_id, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return summary.to_dict()

    @app.get("/sync/export", tags=["sync"])
    def sync_export_snapshot(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Export full non-secret database snapshot for cloud sync or backup."""
        from app.services.sync_store import export_full_snapshot

        return export_full_snapshot(db)

    @app.post("/sync/import", tags=["sync"])
    def sync_import_snapshot(
        snapshot: dict[str, Any],
        sync_settings: bool = Query(default=True),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Idempotently merge a JSON snapshot into this database."""
        from app.services.sync_store import import_full_snapshot

        try:
            stats = import_full_snapshot(db, snapshot, sync_settings=sync_settings)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "stats": stats}

    @app.post("/sync/push-to-cloud", tags=["sync"])
    async def sync_push_to_cloud(
        payload: CloudSyncRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Push this PC's campaigns, leads, audits, contacts, and sequences up to Render."""
        from app.services.sync_store import push_snapshot_to_cloud

        try:
            res = await push_snapshot_to_cloud(
                db,
                cloud_url=payload.cloud_url,
                password=payload.password,
                sync_settings=payload.sync_settings,
            )
            if payload.pause_local_after_push:
                set_runtime_setting(db, "autopilot_enabled", False)
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Cloud sync failed: {exc}") from exc
        return res

    @app.post("/sync/pull-from-cloud", tags=["sync"])
    async def sync_pull_from_cloud(
        payload: CloudSyncRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Pull new leads, replies, and sent status from Render down to this PC."""
        from app.services.sync_store import pull_snapshot_from_cloud

        try:
            return await pull_snapshot_from_cloud(
                db,
                cloud_url=payload.cloud_url,
                password=payload.password,
                sync_settings=False,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Cloud pull failed: {exc}") from exc

    @app.post("/telegram/webhook/{secret}", include_in_schema=False)
    async def telegram_hud_webhook(
        secret: str,
        payload: dict[str, Any],
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """24/7 HTTPS Telegram webhook receiver for instant Draft HUD Approve / Edit / Send Now / Skip."""
        if not verify_telegram_webhook_secret(secret):
            raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret.")
        return await process_telegram_update(db, payload)

    @app.post("/telegram/push-drafts", tags=["outreach"])
    def push_drafts_to_telegram_route(
        force_resend: bool = Query(default=True),
        limit: int = Query(default=5, ge=1, le=15),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Push waiting Draft sequences directly to Mhide's Telegram Approval HUD."""
        pushed = push_pending_drafts_to_telegram(
            db, limit=limit, force_resend=force_resend
        )
        return {"ok": True, "pushed": pushed}

    @app.post("/settings/telegram", tags=["safety"])
    def save_telegram_settings(
        payload: TelegramConfigRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Save Telegram bot token, auto-detect user chat_id after /start, and send test alert."""
        from app.services.env_store import update_env_values

        cfg_before = get_settings()
        token = payload.bot_token.strip() or cfg_before.telegram_bot_token.strip()
        chat_id = payload.chat_id.strip()

        env_updates: dict[str, str] = {}
        if payload.bot_token.strip():
            env_updates["TELEGRAM_BOT_TOKEN"] = payload.bot_token.strip()
        if chat_id:
            env_updates["TELEGRAM_CHAT_ID"] = chat_id
            set_runtime_setting(db, "telegram_chat_id", chat_id)
        if env_updates and cfg_before.app_env != "test":
            update_env_values(env_updates)
            get_settings.cache_clear()

        cfg = get_settings()
        detected: dict[str, Any] = {
            "ok": bool(chat_id),
            "chat_id": chat_id or str(get_runtime_setting(db, "telegram_chat_id", "")).strip() or None,
            "bot_username": None,
            "error": None,
        }
        if token and (payload.auto_detect or not detected["chat_id"]):
            detected = detect_and_save_chat_id(db, token_override=token, settings=cfg)

        test_sent = False
        if payload.send_test and detected.get("chat_id"):
            test_sent = send_telegram_alert(
                "🚀 <b>Mhide Outreach Engine Connected!</b>\n"
                "You'll now receive instant real-time alerts here whenever:\n"
                "• A client replies to your email\n"
                "• A prospect opens your email\n"
                "• Autopilot sends a real scheduled email\n\n"
                f"Dashboard: {cfg.public_base_url}",
                db=db,
                settings=cfg,
            )

        return {
            "saved": True,
            "telegram_configured": bool(token),
            "chat_id": detected.get("chat_id"),
            "bot_username": detected.get("bot_username"),
            "test_sent": test_sent,
            "error": detected.get("error"),
        }

    @app.post("/settings/cloud-sync", tags=["sync"])
    def save_cloud_sync_config(
        payload: CloudSyncConfigRequest, db: Session = Depends(get_db)
    ) -> dict[str, Any]:
        """Save Render cloud URL + passcode for automatic PC <-> Cloud background sync."""
        from app.services.env_store import update_env_values

        cfg_before = get_settings()
        clean_url = payload.cloud_url.strip().rstrip("/")
        if clean_url and not clean_url.startswith(("http://", "https://")):
            raise HTTPException(
                status_code=400, detail="Cloud URL must start with http:// or https://"
            )
        env_updates: dict[str, str] = {"CLOUD_SYNC_URL": clean_url}
        if payload.password.strip():
            env_updates["CLOUD_SYNC_PASSWORD"] = payload.password.strip()
        if cfg_before.app_env != "test":
            update_env_values(env_updates)
            get_settings.cache_clear()
        set_runtime_setting(db, "autopilot_auto_sync", bool(payload.auto_sync_enabled))
        cfg = get_settings()
        return {
            "saved": True,
            "cloud_sync_configured": bool(cfg.cloud_sync_url.strip()),
            "cloud_sync_url": cfg.cloud_sync_url.strip(),
            "autopilot_auto_sync": bool(payload.auto_sync_enabled),
        }

    @app.post("/mail/send-test", tags=["safety"])
    def send_test_to_self(db: Session = Depends(get_db)) -> dict[str, Any]:
        cfg = get_settings()
        is_dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
        adapter = GmailSMTPAdapter(settings=cfg)
        result = adapter.send(
            OutgoingEmail(
                to_email=cfg.sender_email,
                subject="Mhide Outreach Engine — self test",
                body=(
                    f"Hi {cfg.sender_name},\n\n"
                    f"Your outreach engine mailer is working cleanly.\n"
                    f"Mode: {'DRY RUN (simulated)' if is_dry_run else 'LIVE (real email)'}\n"
                    f"Daily cap: {cfg.effective_daily_cap()}/day\n"
                ),
                from_email=cfg.sender_email,
                from_name=cfg.sender_name,
            ),
            dry_run=is_dry_run,
        )
        return {
            "success": result.success,
            "dry_run": result.dry_run,
            "rfc_message_id": result.rfc_message_id,
            "error": result.error,
        }

    # ── Growth Weapons: Public Live Audit Pages, Buyer-Intent Radar & Zero-Cap Mission ──

    @app.get("/audit/{lead_id}", response_class=HTMLResponse, tags=["growth"])
    def public_lead_audit_page(
        lead_id: int,
        preview: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> HTMLResponse:
        from app.services.audit_page import record_audit_page_view, render_public_audit_html

        lead = db.get(Lead, lead_id)
        if lead is None:
            raise HTTPException(status_code=404, detail="Audit page not found.")
        if not preview:
            record_audit_page_view(db, lead)
        return HTMLResponse(content=render_public_audit_html(db, lead))

    @app.get("/radar/opportunities", tags=["growth"])
    def get_radar_opportunities(
        include_dismissed: bool = Query(default=False),
        signal_type: str | None = Query(default=None),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        from app.services.buyer_radar import list_radar_opportunities

        return list_radar_opportunities(
            db,
            include_dismissed=include_dismissed,
            signal_type=signal_type,
        )

    @app.post("/radar/scan", tags=["growth"])
    async def trigger_radar_scan(db: Session = Depends(get_db)) -> dict[str, Any]:
        from app.services.buyer_radar import run_buyer_radar_scan

        return await run_buyer_radar_scan(db)

    @app.post("/radar/scan-new-companies", tags=["growth"])
    async def trigger_new_companies_radar_scan(
        import_to_leads: bool = Query(default=True),
        max_candidates: int = Query(default=12, ge=1, le=30),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from app.services.buyer_radar import RADAR_SETTING_KEY
        from app.services.new_company_radar import scan_worldwide_new_companies

        res = await scan_worldwide_new_companies(
            db,
            verify_websites=True,
            import_to_leads=import_to_leads,
            max_candidates=max_candidates,
        )
        new_entries = res.get("radar_entries") or []
        if new_entries:
            existing = get_runtime_setting(db, RADAR_SETTING_KEY, [])
            if not isinstance(existing, list):
                existing = []
            seen = {str(x.get("url") or "").strip().lower() for x in existing if isinstance(x, dict)}
            added = [e for e in new_entries if str(e.get("url") or "").strip().lower() not in seen]
            if added:
                set_runtime_setting(db, RADAR_SETTING_KEY, (added + existing)[:80])
                db.commit()
        return res

    @app.post("/hunt/instant", tags=["growth"])
    async def run_instant_client_hunt(
        fresh_market: bool = Query(default=False),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Instant ~15s on-demand multi-source client hunt triggered from Prospectra iOS or Web."""
        from datetime import datetime, timezone

        from app.services.autopilot import auto_create_next_campaign
        from app.services.buyer_radar import run_buyer_radar_scan
        from app.services.whatsapp_verifier import probe_and_save_lead_whatsapp

        cfg = get_settings()

        async def _execute_hunt(active_db: Session) -> dict[str, Any]:
            now_utc = datetime.now(timezone.utc)

            # 1. Sweep Past-24h Live Hiring Radar (Web + Mobile App buyers)
            radar_res = await run_buyer_radar_scan(
                active_db,
                settings=cfg,
                notify_telegram=(cfg.app_env != "test"),
            )

            # 2. Pick high-reply owner-operated active campaign or spin up a fresh global market
            camp: Campaign | None = None
            if not fresh_market:
                active_camps = (
                    active_db.execute(
                        select(Campaign)
                        .where(Campaign.status == "active")
                        .order_by(Campaign.last_scan_at.asc().nulls_first(), Campaign.id.desc())
                        .limit(12)
                    )
                    .scalars()
                    .all()
                )
                high_reply_niches = {
                    "roofer_contractor",
                    "salon_spa",
                    "med_spa",
                    "interior_design",
                    "gym_fitness",
                    "plumber",
                    "hvac",
                    "boutique_hotel",
                    "auto_detailing",
                    "landscaping",
                }
                camp = next(
                    (c for c in active_camps if c.niche_key in high_reply_niches),
                    active_camps[0] if active_camps else None,
                )
            if camp is None:
                camp = auto_create_next_campaign(active_db, now_utc, settings=cfg)

            leads_found = 0
            hot_or_urgent = 0
            drafts_created = 0
            wa_verified = 0
            camp_id: int | None = None
            camp_name = "Global Radar Sweep"

            if camp is not None:
                camp_id = int(camp.id)
                camp_name = camp.name
                if cfg.app_env != "test":
                    try:
                        d_sum = await run_discovery(active_db, camp_id, limit=12, use_cache=True)
                        leads_found = int(d_sum.inserted)
                    except Exception:
                        logger.exception("Instant hunt discovery warning on campaign %s", camp_id)
                    try:
                        s_sum = await run_campaign_scan(active_db, camp_id, limit=12, use_pagespeed=False)
                        hot_or_urgent = int(s_sum.hot)
                    except Exception:
                        logger.exception("Instant hunt scan warning on campaign %s", camp_id)
                    try:
                        await run_campaign_places_enrichment(active_db, camp_id, limit=10, settings=cfg)
                    except Exception:
                        pass
                    try:
                        await run_email_finding(active_db, camp_id, limit=12)
                    except Exception:
                        pass
                try:
                    c_sum = await generate_drafts_for_campaign(active_db, camp_id, limit=10)
                    drafts_created = int(c_sum.sequences_created)
                except Exception:
                    logger.exception("Instant hunt draft generation warning on campaign %s", camp_id)

            # 3. Probe up to 4 unprobed hot/warm phone numbers for instant 1-tap WhatsApp outreach
            if cfg.app_env != "test":
                wa_candidates = (
                    active_db.execute(
                        select(Lead)
                        .where(
                            Lead.phone.isnot(None),
                            Lead.need_bucket.in_(("hot", "warm")),
                        )
                        .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
                        .limit(12)
                    )
                    .scalars()
                    .all()
                )
                probed = 0
                for lead in wa_candidates:
                    if probed >= 4:
                        break
                    if (lead.metadata_json or {}).get("whatsapp_probe_status"):
                        continue
                    try:
                        pr = await probe_and_save_lead_whatsapp(lead, timeout_seconds=5.0)
                        probed += 1
                        if pr.get("confirmed"):
                            wa_verified += 1
                    except Exception:
                        continue
                active_db.commit()

            if hot_or_urgent == 0:
                hot_or_urgent = int(
                    active_db.execute(
                        select(func.count(Lead.id)).where(Lead.need_bucket == "hot")
                    ).scalar()
                    or 0
                )

            recent_rows = (
                active_db.execute(
                    select(Lead)
                    .where(
                        Lead.status.not_in(("skipped", "rejected", "suppressed")),
                        Lead.need_bucket != "skip",
                    )
                    .order_by(Lead.id.desc())
                    .limit(20)
                )
                .scalars()
                .all()
            )
            recent_ids = [l.id for l in recent_rows]
            recent_contacts: dict[int, Contact] = {}
            if recent_ids:
                for c in active_db.execute(
                    select(Contact).where(
                        Contact.lead_id.in_(recent_ids),
                        Contact.is_primary.is_(True),
                    )
                ).scalars().all():
                    recent_contacts[c.lead_id] = c
            recent_leads = [
                _serialize_lead(
                    l,
                    primary_email=recent_contacts[l.id].email if l.id in recent_contacts else None,
                    primary_contact=recent_contacts.get(l.id),
                )
                for l in recent_rows
            ]

            return {
                "ok": True,
                "campaign_id": camp_id,
                "campaign_name": camp_name,
                "hunted_at": now_utc.isoformat(),
                "leads_found": leads_found,
                "hot_or_urgent": hot_or_urgent,
                "whatsapp_verified": wa_verified,
                "drafts_created": drafts_created,
                "radar_new": int(radar_res.get("new_found") or 0),
                "radar_total": int(radar_res.get("total_stored") or 0),
                "recent_leads": recent_leads,
            }

        if cfg.app_env == "test":
            return await _execute_hunt(db)

        def _worker() -> dict[str, Any]:
            sf = make_session_factory()
            with sf() as worker_db:
                return asyncio.run(_execute_hunt(worker_db))

        return await asyncio.to_thread(_worker)

    @app.get("/settings/search-provider", tags=["config"])
    def get_search_provider_config(db: Session = Depends(get_db)) -> dict[str, Any]:
        from app.adapters.search_api import get_search_provider_health

        cfg = get_settings()
        rt_provider = str(get_runtime_setting(db, "search_api_provider", "") or cfg.search_api_provider or "ddgs")
        brave_key = str(get_runtime_setting(db, "brave_api_key", "") or cfg.search_api_key or "").strip()
        yep_key = str(get_runtime_setting(db, "yep_api_key", "") or cfg.yep_api_key or "").strip()
        health = get_search_provider_health()
        return {
            "provider": rt_provider,
            "has_brave_key": bool(brave_key),
            "has_yep_key": bool(yep_key),
            "brave_api_key": brave_key,
            "yep_api_key": yep_key,
            "ddgs_available": True,
            "quota_exhausted": bool(health.get("quota_exhausted")),
            "providers_health": health.get("providers") or {},
        }

    @app.patch("/settings/search-provider", tags=["config"])
    def update_search_provider_config(
        payload: SearchProviderUpdateRequest,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from app.adapters.search_api import reset_search_runtime_cache
        from app.services.env_store import update_env_values

        cfg = get_settings()
        prov = payload.provider.strip().lower()
        clean_key = (payload.api_key or "").strip()

        set_runtime_setting(db, "search_api_provider", prov)
        env_updates: dict[str, str] = {"SEARCH_API_PROVIDER": prov}
        if clean_key:
            if prov == "yep":
                set_runtime_setting(db, "yep_api_key", clean_key)
                env_updates["YEP_API_KEY"] = clean_key
            elif prov == "brave":
                set_runtime_setting(db, "brave_api_key", clean_key)
                env_updates["SEARCH_API_KEY"] = clean_key

        reset_search_runtime_cache()
        if cfg.app_env != "test":
            try:
                update_env_values(env_updates)
                get_settings.cache_clear()
            except Exception:
                pass

        return {
            "ok": True,
            "provider": prov,
            "key_updated": bool(clean_key),
        }

    @app.post("/settings/search-provider/test", tags=["config"])
    async def test_search_providers_live(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Run a fast live diagnostic query against Yep, Brave, and Free DDGS."""
        from app.adapters.search_api import SearchAPIAdapter, reset_search_runtime_cache

        reset_search_runtime_cache()
        cfg = get_settings()
        brave_key = str(get_runtime_setting(db, "brave_api_key", "") or cfg.search_api_key or "").strip()
        yep_key = str(get_runtime_setting(db, "yep_api_key", "") or cfg.yep_api_key or "").strip()
        active_prov = str(get_runtime_setting(db, "search_api_provider", "") or cfg.search_api_provider or "yep").strip().lower()

        checks: dict[str, Any] = {}
        if yep_key:
            ad = SearchAPIAdapter(provider="yep", yep_api_key=yep_key, timeout_seconds=10.0)
            res, st, err = await ad.search_with_status("hair salon Birmingham", count=5)
            checks["yep"] = {"ok": bool(res), "count": len(res), "status": st, "error": err}
        else:
            checks["yep"] = {"ok": False, "count": 0, "status": "no_key", "error": None}

        if brave_key:
            ad = SearchAPIAdapter(provider="brave", api_key=brave_key, timeout_seconds=10.0)
            res, st, err = await ad.search_with_status("hair salon Birmingham", count=5)
            checks["brave"] = {"ok": bool(res), "count": len(res), "status": st, "error": err}
        else:
            checks["brave"] = {"ok": False, "count": 0, "status": "no_key", "error": None}

        ad_ddgs = SearchAPIAdapter(provider="ddgs", timeout_seconds=10.0)
        res_d, st_d, err_d = await ad_ddgs.search_with_status("hair salon Birmingham", count=5)
        checks["ddgs"] = {"ok": bool(res_d), "count": len(res_d), "status": st_d, "error": err_d}

        any_working = any(v.get("ok") for v in checks.values())
        return {
            "ok": any_working,
            "active_provider": active_prov,
            "engines": checks,
        }

    @app.post("/email/quick-send", tags=["outreach"])
    def quick_send_email(
        payload: QuickSendEmailPayload,
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        """Send a personalized email straight from the app via the configured Gmail SMTP account."""
        from datetime import datetime, timezone

        cfg = get_settings()
        lead: Lead | None = db.get(Lead, payload.lead_id) if payload.lead_id else None
        raw_to = (payload.to_email or "").strip()
        to_email = normalize_email(raw_to) or ""
        contact: Contact | None = None

        if lead is not None:
            contact = db.execute(
                select(Contact)
                .where(Contact.lead_id == lead.id, Contact.is_primary.is_(True))
                .limit(1)
            ).scalar_one_or_none()
            if not to_email and contact is not None:
                to_email = normalize_email(contact.email) or ""

        if not to_email:
            raise HTTPException(
                status_code=400,
                detail="Please enter a valid email address with no spaces (e.g. name@domain.com).",
            )

        # Respect global suppression list
        email_domain = to_email.split("@", 1)[-1]
        suppressed = db.execute(
            select(SuppressionEntry).where(
                or_(
                    func.lower(SuppressionEntry.value) == to_email,
                    func.lower(SuppressionEntry.value) == email_domain,
                )
            )
        ).scalars().first()
        if suppressed is not None:
            raise HTTPException(
                status_code=409,
                detail=f"{to_email} is on your suppression list.",
            )

        subj = (payload.subject or "").strip()
        if not subj:
            subj = (
                f"Quick note for {lead.business_name}"
                if lead is not None
                else "Quick idea for your website & app"
            )
        body_text = (payload.body or "").strip()
        if not body_text:
            raise HTTPException(status_code=400, detail="Email body cannot be empty.")

        is_dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
        now_utc = datetime.now(timezone.utc)

        # Render Free Tier blocks outbound SMTP (465/587). Attempting SMTP with retries blocked
        # the worker for 33s+ and caused iOS "The network connection was lost" (-1005).
        # In production live mode, queue immediately (<200ms) for our 24/7 GitHub Actions Gmail sender
        # (scripts/run_cloud_send_tick.py), with duplicate-tap protection.
        queued_for_cloud = False
        result = None
        if cfg.app_env == "production" and not is_dry_run:
            queued_for_cloud = True
        else:
            adapter = GmailSMTPAdapter(settings=cfg)
            result = adapter.send(
                OutgoingEmail(
                    to_email=to_email,
                    subject=subj,
                    body=body_text,
                    from_email=cfg.sender_email,
                    from_name=cfg.sender_name,
                ),
                dry_run=is_dry_run,
                socket_timeout=8.0,
                max_attempts=1,
                backoff_base_seconds=0.0,
            )

        # Save contact if user manually typed an email not yet attached to this lead
        if lead is not None and contact is None:
            local_p, dom_p = to_email.split("@", 1)
            contact = Contact(
                lead_id=lead.id,
                email=to_email,
                local_part=local_p[:120],
                domain=dom_p[:255],
                source="manual",
                is_primary=True,
                syntax_valid=True,
                verification_status="unverified",
            )
            db.add(contact)
            db.flush()

        # If direct non-prod SMTP was blocked/timed out, queue cleanly instead of hanging/failing!
        if result is not None and not result.success:
            err_low = (result.error or "").lower()
            is_network_block = any(
                m in err_low
                for m in ("timed out", "timeout", "network is unreachable", "connection refused", "errno 101", "errno 110", "oserror")
            )
            if is_network_block and not is_dry_run:
                queued_for_cloud = True
            else:
                raise HTTPException(
                    status_code=502,
                    detail=result.error or "Email send failed.",
                )

        # Duplicate double-tap guard for queued quick-sends
        if queued_for_cloud:
            dup_q = select(Message).where(
                Message.sequence_id.is_(None),
                Message.direction == "out",
                Message.channel == "email",
                Message.status == "approved",
                Message.error_message == f"to:{to_email}",
                Message.subject == subj,
            )
            if lead is not None:
                dup_q = dup_q.where(Message.lead_id == lead.id)
            existing_queued = db.execute(dup_q.limit(1)).scalar_one_or_none()
            if existing_queued is not None:
                return {
                    "ok": True,
                    "queued": True,
                    "duplicate_prevented": True,
                    "sent_to": to_email,
                    "dry_run": False,
                    "sent_at": now_utc.isoformat(),
                    "status_note": f"Already queued for {to_email} — cloud mailer will send via Gmail on the next tick.",
                }

        is_res_dry = bool(result.dry_run) if (result is not None and not queued_for_cloud) else False
        if lead is not None:
            db.add(
                Message(
                    lead_id=lead.id,
                    contact_id=contact.id if contact else None,
                    direction="out",
                    channel="email",
                    step=1,
                    subject=subj,
                    body=body_text,
                    status="approved" if queued_for_cloud else "sent",
                    dry_run=is_res_dry,
                    rfc_message_id=None if (queued_for_cloud or result is None) else result.rfc_message_id,
                    error_message=f"to:{to_email}" if queued_for_cloud else None,
                    sent_at=None if queued_for_cloud else now_utc,
                )
            )
            if lead.status not in ("replied", "won", "lost", "not_interested"):
                lead.status = "queued" if queued_for_cloud else "sent"
            db.add(
                SendLog(
                    campaign_id=lead.campaign_id,
                    lead_id=lead.id,
                    log_date=now_utc.strftime("%Y-%m-%d"),
                    event_type="quick_email_queued" if queued_for_cloud else "quick_email_sent",
                    detail=(
                        f"Queued for 24/7 cloud mailer → {to_email} ({subj[:50]})"
                        if queued_for_cloud
                        else f"Sent directly from Prospectra to {to_email} ({subj[:60]})"
                    ),
                )
            )
        else:
            db.add(
                SendLog(
                    log_date=now_utc.strftime("%Y-%m-%d"),
                    event_type="quick_email_queued" if queued_for_cloud else "quick_email_sent",
                    detail=(
                        f"Queued direct Radar email → {to_email} ({subj[:50]})"
                        if queued_for_cloud
                        else f"Direct Radar email sent to {to_email} ({subj[:60]})"
                    ),
                )
            )
        db.commit()

        # Optional non-blocking GitHub Actions wake-up (if GITHUB_TOKEN is configured on Render)
        if queued_for_cloud:
            import os as _os
            import threading as _threading

            gh_tok = (_os.environ.get("GITHUB_TOKEN") or "").strip()
            gh_repo = (_os.environ.get("GITHUB_REPO") or "Olamideakinade/mhide-outreach-engine").strip()
            if gh_tok:
                def _dispatch_cloud_mailer() -> None:
                    try:
                        import httpx as _httpx

                        _httpx.post(
                            f"https://api.github.com/repos/{gh_repo}/dispatches",
                            headers={
                                "Authorization": f"Bearer {gh_tok}",
                                "Accept": "application/vnd.github+json",
                            },
                            json={"event_type": "cloud_send_tick"},
                            timeout=5.0,
                        )
                    except Exception:
                        pass

                _threading.Thread(target=_dispatch_cloud_mailer, daemon=True).start()

        return {
            "ok": True,
            "queued": queued_for_cloud,
            "duplicate_prevented": False,
            "sent_to": to_email,
            "dry_run": is_res_dry,
            "sent_at": now_utc.isoformat(),
            "status_note": (
                f"Queued for {to_email} — 24/7 cloud mailer will deliver via Gmail on the next tick."
                if queued_for_cloud
                else f"Sent live to {to_email}!"
            ),
        }

    @app.post("/radar/{opp_id}/status", tags=["growth"])
    def set_radar_status(
        opp_id: str,
        status: str = Query(default="replied"),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        from app.services.buyer_radar import update_radar_opportunity_status

        if status not in ("new", "replied", "dismissed"):
            raise HTTPException(status_code=400, detail="Invalid status.")
        ok = update_radar_opportunity_status(db, opp_id, status)
        if not ok:
            raise HTTPException(status_code=404, detail="Opportunity not found.")
        return {"ok": True, "id": opp_id, "status": status}

    @app.get("/mission/today", tags=["growth"])
    def get_daily_zero_cap_mission(db: Session = Depends(get_db)) -> dict[str, Any]:
        """Return today's Zero-Cap Client-Hunting Mission: live hiring radar, 1-tap WhatsApp, Social/Form DMs, and Day-3 cross-channel follow-ups."""
        from datetime import datetime, timezone

        from app.services.audit_page import build_public_audit_url
        from app.services.buyer_radar import list_radar_opportunities
        from app.services.whatsapp_verifier import build_whatsapp_send_url, evaluate_lead_free_channels

        cfg = get_settings()
        radar_items = list_radar_opportunities(db)[:35]

        # 1. Verified 1-Tap WhatsApp Ready Leads (Zero Gmail Cap!)
        hot_warm_leads = (
            db.execute(
                select(Lead)
                .where(Lead.need_bucket.in_(("hot", "warm")))
                .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
                .limit(60)
            )
            .scalars()
            .all()
        )

        whatsapp_ready: list[dict[str, Any]] = []
        social_and_form: list[dict[str, Any]] = []
        followup_escalations: list[dict[str, Any]] = []
        now_utc = datetime.now(timezone.utc)

        # Preload primary email for mission leads so 1-tap Send Email inside Prospectra pre-fills instantly
        hw_ids = [l.id for l in hot_warm_leads]
        mission_email_map: dict[int, str] = {}
        if hw_ids:
            for lid, em in db.execute(
                select(Contact.lead_id, Contact.email).where(
                    Contact.lead_id.in_(hw_ids),
                    Contact.is_primary.is_(True),
                )
            ).all():
                mission_email_map[int(lid)] = em

        # Sort urgent broken/SSL-dead sites to the very top of today's mission
        sorted_leads = sorted(
            hot_warm_leads,
            key=lambda l: (
                1 if (l.metadata_json or {}).get("urgent_sniper_target") else 0,
                int(l.need_score or 0),
            ),
            reverse=True,
        )

        for lead in sorted_leads:
            meta = lead.metadata_json or {}
            audit_url = build_public_audit_url(lead.id, settings=cfg)
            wa_info = evaluate_lead_free_channels(lead)
            pain = (meta.get("review_pain_signals") or [None])[0]
            ws = (lead.audit.website_status if lead.audit else meta.get("website_status")) or ""
            is_urgent_broken = bool(
                meta.get("urgent_sniper_target")
                or ws in ("CONFIRMED_OFFLINE", "SSL_OR_TLS_ERROR", "DNS_FAILURE")
                or (lead.audit and lead.audit.is_parked_or_dead)
                or (lead.website_url and ".business.site" in lead.website_url.lower())
            )
            is_app_candidate = bool(
                meta.get("mobile_app_opportunity")
                or lead.opportunity_type == "MOBILE_APP_OPPORTUNITY"
            )

            if is_urgent_broken and lead.website_url:
                opener = (
                    f"Hi {lead.business_name} team — quick heads-up from Mhide (web & mobile app developer). "
                    f"Tried opening your website link earlier and it hit an error — put together a quick 1-page fix note for you here: {audit_url}"
                )
            elif is_app_candidate:
                opener = (
                    f"Hi {lead.business_name} team — I'm Mhide, an independent web & iOS/Android mobile app developer. "
                    f"Your website already looks solid — have you thought about a lightweight branded mobile app so regular clients in {lead.city} can rebook in one tap? Portfolio: https://mhidedev.netlify.app/"
                )
            elif pain:
                opener = (
                    f"Hi {lead.business_name} team — I'm Mhide, a web & mobile app developer. "
                    f"Saw a quick note in your reviews ({pain.lower()}) and put together a 1-page website review for you here: {audit_url} — worth a quick look?"
                )
            elif not lead.website_url:
                opener = (
                    f"Hi {lead.business_name} team — I'm Mhide, a web & mobile app developer. "
                    f"Put together a quick 1-page review showing how a simple mobile site could bring more local bookings in {lead.city}: {audit_url}"
                )
            else:
                opener = (
                    f"Hi {lead.business_name} team — I'm Mhide, a web & mobile app developer. "
                    f"I took a look at your site and put together 3 quick fixes on a 1-page audit for you here: {audit_url}"
                )

            # Check if emailed 3+ days ago with no reply → Cross-Channel Escalation!
            if lead.status == "sent" and lead.updated_at is not None:
                upd = lead.updated_at if lead.updated_at.tzinfo else lead.updated_at.replace(tzinfo=timezone.utc)
                if (now_utc - upd).days >= 3 and (wa_info.get("whatsapp_capable") or lead.social_url):
                    nudge = (
                        f"Hey {lead.business_name} team — sent a quick note to your email a few days ago with a 1-page site review ({audit_url}). "
                        f"Didn't want it to get buried in your inbox — happy to chat here if helpful!"
                    )
                    followup_escalations.append({
                        "lead_id": lead.id,
                        "business_name": lead.business_name,
                        "city": lead.city,
                        "primary_email": mission_email_map.get(lead.id),
                        "created_at": lead.created_at.isoformat() if lead.created_at else None,
                        "channel": "whatsapp" if wa_info.get("whatsapp_capable") else "social",
                        "action_url": (
                            build_whatsapp_send_url(wa_info.get("whatsapp_e164"), nudge)
                            if wa_info.get("whatsapp_capable")
                            else lead.social_url
                        ),
                        "audit_url": audit_url,
                        "message": nudge,
                    })

            if wa_info.get("whatsapp_capable") and len(whatsapp_ready) < 8:
                whatsapp_ready.append({
                    "lead_id": lead.id,
                    "business_name": lead.business_name,
                    "city": lead.city,
                    "country_code": lead.country_code,
                    "primary_email": mission_email_map.get(lead.id),
                    "created_at": lead.created_at.isoformat() if lead.created_at else None,
                    "need_score": lead.need_score,
                    "whatsapp_status": wa_info.get("whatsapp_status"),
                    "whatsapp_send_url": build_whatsapp_send_url(wa_info.get("whatsapp_e164"), opener),
                    "audit_url": audit_url,
                    "audit_views": int(meta.get("audit_page_views") or 0),
                    "message": opener,
                })
            elif (lead.social_url or lead.website_url) and len(social_and_form) < 8:
                target_url = lead.social_url or lead.website_url
                channel_label = (
                    "Instagram DM" if (target_url and "instagram.com" in target_url.lower())
                    else ("Facebook DM" if (target_url and "facebook.com" in target_url.lower()) else "Contact Form")
                )
                social_and_form.append({
                    "lead_id": lead.id,
                    "business_name": lead.business_name,
                    "city": lead.city,
                    "primary_email": mission_email_map.get(lead.id),
                    "created_at": lead.created_at.isoformat() if lead.created_at else None,
                    "channel": channel_label,
                    "action_url": target_url,
                    "audit_url": audit_url,
                    "audit_views": int(meta.get("audit_page_views") or 0),
                    "message": opener,
                })

        return {
            "radar_opportunities": radar_items,
            "whatsapp_ready": whatsapp_ready,
            "social_and_form": social_and_form,
            "followup_escalations": followup_escalations[:6],
        }

    _ = settings
    return app


app = create_app()
