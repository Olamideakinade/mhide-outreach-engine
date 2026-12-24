"""Resumable 11-stage autonomous discovery, verification, auditing & qualification pipeline."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Campaign, Contact, Lead
from app.services.discovery import run_discovery
from app.services.email_finder import find_and_verify_for_lead
from app.services.scanner import audit_lead_website, persist_lead_audit

logger = logging.getLogger(__name__)

PIPELINE_STAGES: tuple[str, ...] = (
    "DISCOVER",
    "DEDUPLICATE",
    "VERIFY_BUSINESS",
    "IDENTIFY_WEBSITE",
    "AUDIT_WEBSITE",
    "FIND_EMAIL",
    "VERIFY_CONTACT",
    "QUALIFY",
    "SCORE",
    "SAVE_EVIDENCE",
    "QUEUE",
)


@dataclass
class PipelineStageReport:
    """Transparent stage-by-stage execution report for one campaign run."""

    campaign_id: int
    stages_completed: list[str] = field(default_factory=list)
    discovered: int = 0
    duplicates_prevented: int = 0
    verified_businesses: int = 0
    audited: int = 0
    working_sites: int = 0
    temp_unavailable_sites: int = 0
    confirmed_offline_sites: int = 0
    no_website_found: int = 0
    identity_mismatches: int = 0
    emails_found: int = 0
    verified_public_emails: int = 0
    hot: int = 0
    warm: int = 0
    cold: int = 0
    rejected: int = 0
    needs_review: int = 0
    provider_errors: list[str] = field(default_factory=list)
    stage_failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _record_lead_stage(
    lead: Lead, stage: str, status: str, detail: str = ""
) -> None:
    meta = dict(lead.metadata_json or {})
    stages = dict(meta.get("pipeline_stages") or {})
    stages[stage] = {
        "status": status,  # completed | skipped | failed | needs_review
        "detail": detail[:240],
        "at": datetime.now(timezone.utc).isoformat(),
    }
    meta["pipeline_stages"] = stages
    lead.metadata_json = meta


def _lead_stage_done(lead: Lead, stage: str) -> bool:
    stages = (lead.metadata_json or {}).get("pipeline_stages") or {}
    rec = stages.get(stage)
    return isinstance(rec, dict) and rec.get("status") == "completed"


async def run_resumable_pipeline(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 30,
    resume: bool = True,
    use_pagespeed: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
    progress_cb: Any | None = None,
) -> PipelineStageReport:
    """Execute the full evidence-backed 11-stage pipeline without sending any emails."""
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")

    report = PipelineStageReport(campaign_id=campaign_id)

    # 1. DISCOVER + 2. DEDUPLICATE
    d_sum = await run_discovery(db, campaign_id, limit=limit, use_cache=True)
    report.discovered = d_sum.inserted
    report.duplicates_prevented = d_sum.duplicates_skipped
    report.provider_errors.extend(d_sum.errors)
    report.stages_completed.extend(["DISCOVER", "DEDUPLICATE"])

    leads = (
        db.execute(
            select(Lead)
            .where(Lead.campaign_id == campaign_id)
            .order_by(Lead.id.asc())
            .limit(limit * 2)
        )
        .scalars()
        .all()
    )

    total = len(leads)
    for idx, lead in enumerate(leads, start=1):
        if progress_cb is not None:
            progress_cb(idx, total, lead.business_name)
        _record_lead_stage(lead, "DISCOVER", "completed", f"source={lead.source}")
        _record_lead_stage(lead, "DEDUPLICATE", "completed", f"ref={lead.source_ref}")

        # 3. VERIFY_BUSINESS + 4. IDENTIFY_WEBSITE + 5. AUDIT_WEBSITE
        if resume and _lead_stage_done(lead, "AUDIT_WEBSITE") and lead.audit is not None:
            ws = lead.audit.website_status or "UNKNOWN"
        else:
            try:
                if not lead.website_url and transport is None:
                    from app.services.web_enricher import discover_verified_website

                    existing_emails = list(
                        db.execute(
                            select(Contact.email).where(Contact.lead_id == lead.id)
                        ).scalars().all()
                    )
                    found_site, found_root, src = await discover_verified_website(
                        lead.business_name,
                        lead.city,
                        lead.country_code,
                        existing_emails=existing_emails,
                    )
                    if found_site and found_root:
                        lead.website_url = found_site
                        lead.root_domain = found_root
                        _record_lead_stage(lead, "IDENTIFY_WEBSITE", "completed", f"found via {src}")
                    else:
                        _record_lead_stage(lead, "IDENTIFY_WEBSITE", "completed", "no standalone website found")
                else:
                    _record_lead_stage(lead, "IDENTIFY_WEBSITE", "completed", lead.website_url or "none")

                audit_res = await audit_lead_website(
                    lead, use_pagespeed=use_pagespeed, transport=transport
                )
                try:
                    with db.begin_nested():
                        persist_lead_audit(db, lead, audit_res)
                        db.flush()
                except IntegrityError:
                    # Another worker (e.g., Render cloud autopilot) wrote WebsiteAudit concurrently; update it cleanly
                    persist_lead_audit(db, lead, audit_res)
                ws = audit_res.website_status
                _record_lead_stage(lead, "VERIFY_BUSINESS", "completed", audit_res.identity_status)
                _record_lead_stage(lead, "AUDIT_WEBSITE", "completed", ws)
                db.commit()
                report.audited += 1
            except Exception as exc:
                db.rollback()
                msg = f"lead {lead.id} audit failed: {exc}"
                logger.warning(msg)
                report.stage_failures.append(msg)
                _record_lead_stage(lead, "AUDIT_WEBSITE", "failed", str(exc))
                continue

        if lead.identity_status in ("VERIFIED", "LIKELY_MATCH"):
            report.verified_businesses += 1
        if ws in ("WORKING", "WORKING_WITH_REDIRECT"):
            report.working_sites += 1
        elif ws in ("TEMPORARILY_UNAVAILABLE", "CONNECTION_TIMEOUT"):
            report.temp_unavailable_sites += 1
        elif ws == "CONFIRMED_OFFLINE":
            report.confirmed_offline_sites += 1
        elif ws == "NO_WEBSITE_FOUND":
            report.no_website_found += 1
        elif ws == "IDENTITY_MISMATCH":
            report.identity_mismatches += 1

        # 6. FIND_EMAIL + 7. VERIFY_CONTACT (skip rejected/mismatch leads to save quota & time)
        q_label = (lead.qualification_label or "").upper()
        if q_label not in ("REJECTED",):
            if not (resume and _lead_stage_done(lead, "VERIFY_CONTACT")):
                try:
                    has_valid, saved, _inv = await find_and_verify_for_lead(
                        db, lead, transport=transport
                    )
                    report.emails_found += saved
                    _record_lead_stage(
                        lead,
                        "FIND_EMAIL",
                        "completed",
                        f"saved={saved}",
                    )
                    _record_lead_stage(
                        lead,
                        "VERIFY_CONTACT",
                        "completed",
                        "valid_primary" if has_valid else "no_confirmed_email",
                    )
                    db.commit()
                except Exception as exc:
                    db.rollback()
                    msg = f"lead {lead.id} email step failed: {exc}"
                    logger.warning(msg)
                    report.stage_failures.append(msg)
                    _record_lead_stage(lead, "FIND_EMAIL", "failed", str(exc))

        primary_c = db.execute(
            select(Contact)
            .where(Contact.lead_id == lead.id, Contact.is_primary.is_(True))
            .limit(1)
        ).scalar_one_or_none()
        if primary_c is not None and primary_c.email_status == "VERIFIED_PUBLIC_BUSINESS_EMAIL":
            report.verified_public_emails += 1

        # 8. QUALIFY + 9. SCORE + 10. SAVE_EVIDENCE + 11. QUEUE
        q_label = (lead.qualification_label or "").upper()
        if q_label == "HOT":
            report.hot += 1
        elif q_label == "WARM":
            report.warm += 1
        elif q_label == "COLD":
            report.cold += 1
        elif q_label == "REJECTED":
            report.rejected += 1
        else:
            report.needs_review += 1

        _record_lead_stage(lead, "QUALIFY", "completed", q_label or "NEEDS_REVIEW")
        _record_lead_stage(lead, "SCORE", "completed", f"score={lead.need_score}")
        _record_lead_stage(lead, "SAVE_EVIDENCE", "completed", "evidence persisted")
        _record_lead_stage(
            lead,
            "QUEUE",
            "completed" if q_label in ("HOT", "WARM") else "skipped",
            "review_required_no_autosend",
        )

    report.stages_completed.extend(
        [
            "VERIFY_BUSINESS",
            "IDENTIFY_WEBSITE",
            "AUDIT_WEBSITE",
            "FIND_EMAIL",
            "VERIFY_CONTACT",
            "QUALIFY",
            "SCORE",
            "SAVE_EVIDENCE",
            "QUEUE",
        ]
    )
    db.commit()
    return report
