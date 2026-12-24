"""SQLAlchemy ORM models for the client acquisition & outreach pipeline."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class TimestampMixin:
    """Reusable created_at / updated_at columns."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class Campaign(TimestampMixin, Base):
    """Target market configuration (geography, niches, pacing, review mode)."""

    __tablename__ = "campaigns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    country_code: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    city_preset_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    niche_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    sources_json: Mapped[list[str]] = mapped_column(
        JSON, default=lambda: ["overpass"], nullable=False
    )

    daily_cap: Mapped[int] = mapped_column(Integer, default=15, nullable=False)
    review_mode: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # ISO weekdays allowed to send: 0=Mon .. 6=Sun (default Mon-Fri)
    send_weekdays_json: Mapped[list[int]] = mapped_column(
        JSON, default=lambda: [0, 1, 2, 3, 4], nullable=False
    )
    seq_delay_step2_days: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    seq_delay_step3_days: Mapped[int] = mapped_column(Integer, default=9, nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), default="active", nullable=False, index=True
    )  # active | paused | archived
    last_scan_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    leads: Mapped[list["Lead"]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan", passive_deletes=True
    )
    sequences: Mapped[list["Sequence"]] = relationship(
        back_populates="campaign", cascade="all, delete-orphan", passive_deletes=True
    )


class Lead(TimestampMixin, Base):
    """Normalized prospective client business."""

    __tablename__ = "leads"
    __table_args__ = (
        UniqueConstraint("source", "source_ref", name="uq_leads_source_ref"),
        Index("ix_leads_name_city", "normalized_name", "city"),
        Index("ix_leads_status_score", "status", "need_score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )

    business_name: Mapped[str] = mapped_column(String(240), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(240), nullable=False)
    niche_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    region: Mapped[str | None] = mapped_column(String(120), nullable=True)
    country_code: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)

    address: Mapped[str | None] = mapped_column(String(360), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    normalized_phone: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True
    )
    website_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    root_domain: Mapped[str | None] = mapped_column(
        String(255), nullable=True, index=True
    )
    social_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(180), nullable=False)

    # new | qualified | warm | skipped | no_email | queued | sent | replied | won | bounced | suppressed
    status: Mapped[str] = mapped_column(
        String(32), default="new", nullable=False, index=True
    )
    need_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # hot | warm | skip | unscored | needs_review
    need_bucket: Mapped[str] = mapped_column(
        String(16), default="unscored", nullable=False, index=True
    )
    identity_status: Mapped[str | None] = mapped_column(
        String(32), default="UNVERIFIED", nullable=True
    )
    identity_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    qualification_label: Mapped[str | None] = mapped_column(
        String(24), nullable=True, index=True
    )  # HOT | WARM | COLD | REJECTED | NEEDS_REVIEW
    qualification_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovery_status: Mapped[str | None] = mapped_column(
        String(40), default="UNKNOWN", nullable=True, index=True
    )
    opportunity_type: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True
    )
    preferred_language: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )
    call_dm_only: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    brand_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False
    )

    campaign: Mapped["Campaign"] = relationship(back_populates="leads")
    audit: Mapped["WebsiteAudit | None"] = relationship(
        back_populates="lead",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    contacts: Mapped[list["Contact"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", passive_deletes=True
    )
    sequence: Mapped["Sequence | None"] = relationship(
        back_populates="lead",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    messages: Mapped[list["Message"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan", passive_deletes=True
    )


class WebsiteAudit(Base):
    """Technical website audit findings used for qualification and copy grounding."""

    __tablename__ = "website_audits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    scanned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )

    final_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reachable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_parked_or_dead: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    redirects_to_social: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    has_https: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ssl_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ssl_error: Mapped[str | None] = mapped_column(String(240), nullable=True)

    has_mobile_viewport: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mobile_pagespeed_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mobile_lcp_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    copyright_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    has_contact_form: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_booking_cta: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_title: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_meta_description: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_h1: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    has_og_tags: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    detected_tech: Mapped[str | None] = mapped_column(String(120), nullable=True)

    need_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # WORKING | WORKING_WITH_REDIRECT | TEMPORARILY_UNAVAILABLE | BOT_PROTECTED | ACCESS_RESTRICTED
    # DNS_FAILURE | SSL_OR_TLS_ERROR | CONNECTION_TIMEOUT | CONFIRMED_OFFLINE | NO_WEBSITE_FOUND
    # IDENTITY_MISMATCH | UNKNOWN
    website_status: Mapped[str | None] = mapped_column(
        String(40), default="UNKNOWN", nullable=True, index=True
    )
    # Separated existence & availability classifications (Master Engine Repair Phase 5)
    # existence: WEBSITE_VERIFIED | WEBSITE_LIKELY | DIRECTORY_ONLY | SOCIAL_ONLY
    #            | NO_WEBSITE_FOUND | DISCOVERY_INCONCLUSIVE | NEEDS_MANUAL_REVIEW
    existence_status: Mapped[str | None] = mapped_column(
        String(40), default="UNKNOWN", nullable=True, index=True
    )
    # availability: ONLINE | REDIRECTING | TEMPORARILY_UNAVAILABLE | BLOCKED_BY_HOST
    #               | DNS_ERROR | SSL_ERROR | HTTP_ERROR | UNKNOWN
    availability_status: Mapped[str | None] = mapped_column(
        String(40), default="UNKNOWN", nullable=True, index=True
    )
    # opportunity: NO_WEBSITE | BASIC_WEBSITE | WEBSITE_WITH_OPPORTUNITIES
    #              | WELL_BUILT_WEBSITE | ENTERPRISE_OR_CHAIN | INSUFFICIENT_EVIDENCE
    opportunity_type: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True
    )
    detected_language: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )
    pages_inspected_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    dns_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    redirect_chain_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    identity_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    identity_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    reasons_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    raw_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)

    lead: Mapped["Lead"] = relationship(back_populates="audit")


class Contact(TimestampMixin, Base):
    """Email contact discovered and verified for a lead."""

    __tablename__ = "contacts"
    __table_args__ = (
        UniqueConstraint("lead_id", "email", name="uq_contacts_lead_email"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    local_part: Mapped[str] = mapped_column(String(120), nullable=False)
    domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(48), nullable=False)  # osm|website|search|manual
    # personal | generic | unknown
    contact_type: Mapped[str] = mapped_column(String(24), default="unknown", nullable=False)
    rank_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    syntax_valid: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_disposable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mx_valid: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mx_hosts_json: Mapped[list[str]] = mapped_column(JSON, default=list, nullable=False)
    # unverified | valid | invalid | risky | catch_all | bounced
    verification_status: Mapped[str] = mapped_column(
        String(24), default="unverified", nullable=False, index=True
    )
    # VERIFIED_PUBLIC_BUSINESS_EMAIL | VERIFIED_BUSINESS_DOMAIN | MX_AVAILABLE_UNCONFIRMED_MAILBOX
    # UNVERIFIED | INVALID_SYNTAX | DOMAIN_NOT_FOUND | ROLE_BASED_EMAIL | PERSONAL_EMAIL
    # CONFLICTING_EMAIL | NO_PUBLIC_EMAIL_FOUND
    email_status: Mapped[str | None] = mapped_column(
        String(48), default="UNVERIFIED", nullable=True, index=True
    )
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ownership_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    lead: Mapped["Lead"] = relationship(back_populates="contacts")


class Sequence(TimestampMixin, Base):
    """Per-lead outreach sequence state machine (up to 3 touches)."""

    __tablename__ = "sequences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    campaign_id: Mapped[int] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[int] = mapped_column(
        ForeignKey("contacts.id", ondelete="CASCADE"), nullable=False, index=True
    )

    current_step: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    max_steps: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    # draft | approved | active | paused | completed | replied | stopped
    state: Mapped[str] = mapped_column(
        String(24), default="draft", nullable=False, index=True
    )
    next_send_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    stop_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)

    lead: Mapped["Lead"] = relationship(back_populates="sequence")
    campaign: Mapped["Campaign"] = relationship(back_populates="sequences")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="sequence", cascade="all, delete-orphan", passive_deletes=True
    )


class Message(TimestampMixin, Base):
    """Individual outbound or inbound email tied to a lead and sequence."""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_status_scheduled", "status", "scheduled_for"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sequence_id: Mapped[int | None] = mapped_column(
        ForeignKey("sequences.id", ondelete="CASCADE"), nullable=True, index=True
    )
    lead_id: Mapped[int] = mapped_column(
        ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    contact_id: Mapped[int | None] = mapped_column(
        ForeignKey("contacts.id", ondelete="SET NULL"), nullable=True, index=True
    )

    direction: Mapped[str] = mapped_column(String(8), nullable=False)  # out | in
    channel: Mapped[str | None] = mapped_column(String(24), default="email", nullable=True)
    language_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    quality_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    originality_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    quality_report_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    step: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)

    rfc_message_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    in_reply_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    thread_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # draft | approved | sending | sent | failed | bounced | discarded | received
    status: Mapped[str] = mapped_column(
        String(24), default="draft", nullable=False, index=True
    )
    # positive | question | not_interested | unsubscribe | ooo | unknown
    sentiment: Mapped[str | None] = mapped_column(String(32), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    scheduled_for: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    received_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    sequence: Mapped["Sequence | None"] = relationship(back_populates="messages")
    lead: Mapped["Lead"] = relationship(back_populates="messages")


class SuppressionEntry(Base):
    """Global do-not-contact list for unsubscribes, hard bounces, and opt-outs."""

    __tablename__ = "suppression_list"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    value: Mapped[str] = mapped_column(String(320), nullable=False, unique=True, index=True)
    entry_type: Mapped[str] = mapped_column(String(16), default="email", nullable=False)  # email|domain
    reason: Mapped[str] = mapped_column(String(64), nullable=False)  # unsubscribe|hard_bounce|not_interested|manual
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class DeletedLead(Base):
    """Permanent tombstones for deleted or already-emailed leads so they never reappear in discovery."""

    __tablename__ = "deleted_leads"
    __table_args__ = (
        UniqueConstraint("source", "source_ref", name="uq_deleted_leads_source_ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ref: Mapped[str] = mapped_column(String(180), nullable=False)
    normalized_name: Mapped[str | None] = mapped_column(String(220), nullable=True)
    city: Mapped[str | None] = mapped_column(String(120), nullable=True)
    root_domain: Mapped[str | None] = mapped_column(String(255), nullable=True)
    normalized_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason: Mapped[str] = mapped_column(String(32), default="deleted", nullable=False)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class SendLog(Base):
    """Audit trail of scans, sends, bounces, replies, and safety events."""

    __tablename__ = "send_logs"
    __table_args__ = (
        Index("ix_send_logs_date_type", "log_date", "event_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    log_date: Mapped[str] = mapped_column(String(10), nullable=False)  # YYYY-MM-DD (UTC)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    campaign_id: Mapped[int | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), nullable=True
    )
    lead_id: Mapped[int | None] = mapped_column(
        ForeignKey("leads.id", ondelete="SET NULL"), nullable=True
    )
    message_id: Mapped[int | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), nullable=True
    )
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class AppSetting(Base):
    """Key-value store for non-secret runtime settings toggled via dashboard."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ArchiveSnapshot(Base):
    """Recoverable archive snapshots created before campaign resets/cleanups."""

    __tablename__ = "archive_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(180), nullable=False)
    reason: Mapped[str] = mapped_column(String(120), default="campaign_reset", nullable=False)
    summary_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    backup_file: Mapped[str | None] = mapped_column(String(360), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
