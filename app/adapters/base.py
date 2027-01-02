"""Abstract interfaces allowing free-to-paid upgrades without rewriting core logic."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class RawLead:
    """Normalized record emitted by any lead discovery adapter."""

    source: str
    source_ref: str
    business_name: str
    niche_key: str
    city: str
    country_code: str
    timezone: str
    region: str | None = None
    address: str | None = None
    phone: str | None = None
    website_url: str | None = None
    social_url: str | None = None
    email: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class LeadSourceAdapter(ABC):
    """Contract for lead discovery sources (Overpass, Search API, Companies House, etc.)."""

    name: str

    @abstractmethod
    async def discover(
        self,
        *,
        city: str,
        country_code: str,
        timezone: str,
        niche_key: str,
        bbox: tuple[float, float, float, float] | None = None,
        limit: int = 50,
    ) -> list[RawLead]:
        """Fetch raw prospective client businesses for the target campaign."""


@dataclass
class VerificationResult:
    """Outcome returned by an email verification adapter."""

    email: str
    syntax_valid: bool
    is_disposable: bool
    mx_valid: bool | None
    mx_hosts: list[str] = field(default_factory=list)
    status: str = "unverified"  # valid | invalid | risky | catch_all | unverified
    detail: str | None = None


class EmailVerifierAdapter(ABC):
    """Contract for DNS/MX or third-party email verification providers."""

    name: str

    @abstractmethod
    async def verify(self, email: str) -> VerificationResult:
        """Verify deliverability status of a single email address."""


@dataclass
class OutgoingEmail:
    """Email payload handed to a mailer adapter."""

    to_email: str
    subject: str
    body: str
    from_email: str
    from_name: str
    rfc_message_id: str | None = None
    in_reply_to: str | None = None
    references: str | None = None
    html_body: str | None = None
    # Prefer the mailbox that sent earlier steps so follow-ups stay in the same thread/sender
    preferred_mailbox: str | None = None


@dataclass
class SendResult:
    """Result from sending a single outbound email."""

    success: bool
    rfc_message_id: str | None = None
    thread_ref: str | None = None
    error: str | None = None
    dry_run: bool = False
    # Which mailbox actually sent it (set by the multi-mailbox router)
    sender_mailbox: str | None = None


@dataclass
class IncomingEmail:
    """Inbound reply or bounce message fetched from mailbox."""

    rfc_message_id: str | None
    from_email: str
    subject: str
    body: str
    in_reply_to: str | None = None
    references: str | None = None
    received_at: datetime | None = None
    is_bounce: bool = False


class MailerAdapter(ABC):
    """Contract for outbound sending and inbound reply/bounce monitoring."""

    name: str

    @abstractmethod
    def send(self, email: OutgoingEmail, *, dry_run: bool = True) -> SendResult:
        """Send an outbound email (or simulate cleanly when dry_run=True)."""

    @abstractmethod
    def fetch_recent_inbound(self, *, since: datetime | None = None) -> list[IncomingEmail]:
        """Poll recent replies and delivery-failure bounces."""


@dataclass
class CopyContext:
    """Verified, factual inputs passed to the copywriter (anti-hallucination guard)."""

    business_name: str
    niche_label: str
    city: str
    country_code: str
    need_score: int
    audit_reasons: list[str]
    website_url: str | None
    mobile_pagespeed_score: int | None
    brand_summary: str | None
    sender_name: str
    sender_title: str
    sender_portfolio_url: str
    inferred_specialty: str | None = None
    website_excerpt: str | None = None
    website_status: str | None = None
    social_url: str | None = None
    detected_tech: str | None = None
    copyright_year: int | None = None
    has_booking_cta: bool | None = None
    has_contact_form: bool | None = None
    google_rating: float | None = None
    google_review_count: int | None = None
    address: str | None = None
    opening_hours: str | None = None
    has_phone: bool = False
    final_url: str | None = None
    decision_maker_name: str | None = None
    matching_project_proof: str | None = None
    matching_project_url: str | None = None
    matching_project_name: str | None = None
    offer_summary: str | None = None
    language_code: str = "en"
    language_name: str = "English"


@dataclass
class DraftEmail:
    """Single generated outreach touch."""

    step: int
    subject: str
    body: str


class CopywriterAdapter(ABC):
    """Contract for template or LLM-backed outreach sequence writers."""

    name: str

    @abstractmethod
    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        """Return grounded 3-step sequence drafts for a qualified lead."""
