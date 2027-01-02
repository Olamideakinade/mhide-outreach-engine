"""Phase 7: Reachable-First Opportunity Queue.

Reuses the single authoritative qualification engine (app.services.qualification)
and cached Intelligence Card without inventing a second scoring system.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.models import Contact, Lead
from app.services.email_finder import describe_email_verification_consistency
from app.services.normalization import normalize_phone
from app.services.qualification import QualificationResult, evaluate_lead_qualification

# Statuses already in active/queued/completed outreach (excluded from pre-outreach queue unless requested)
_TERMINAL_OUTREACH_STATUSES = (
    "queued",
    "sent",
    "replied",
    "won",
    "lost",
    "not_interested",
    "bounced",
    "suppressed",
)

# Statuses surfaced inside the dedicated Sent / Contacted tab
_CONTACTED_SENT_STATUSES = (
    "queued",
    "sent",
    "replied",
    "won",
    "lost",
    "not_interested",
)

SOURCE_CHANNEL_LABELS: dict[str, str] = {
    "campaign": "Campaign",
    "new_company": "New Co",
    "web3_builder": "Web3",
    "linktree_brand": "Bio / Ads",
    "indie_mvp": "Startup MVP",
}

_STREAM_SOURCE_CHANNELS = ("new_company", "web3_builder", "linktree_brand", "indie_mvp")


def classify_lead_source_channel(lead: Lead) -> str:
    """Return canonical lead channel category so campaign leads and radar streams are distinguishable."""
    src = (lead.source or "").strip().lower()
    meta = lead.metadata_json if isinstance(lead.metadata_json, dict) else {}
    sig = str(meta.get("signal_type") or "").strip().lower()
    if src == "new_company_registry" or meta.get("newly_registered") or sig == "new_company":
        return "new_company"
    if src == "web3_builder" or sig == "web3_builder":
        return "web3_builder"
    if src == "linktree_brand" or sig == "linktree_brand":
        return "linktree_brand"
    if src == "indie_mvp" or sig == "indie_mvp":
        return "indie_mvp"
    return "campaign"


def _is_whatsapp_verified(meta: dict[str, Any]) -> bool:
    """Strictly check whether WhatsApp reachability is explicitly verified (never treats 'unverified' as verified)."""
    wa_capable = bool(meta.get("whatsapp_capable"))
    wa_status = str(meta.get("whatsapp_status") or "").lower()
    return (
        wa_capable
        and "unverified" not in wa_status
        and "unconfirmed" not in wa_status
        and "not_" not in wa_status
        and "failed" not in wa_status
        and "no_phone" not in wa_status
        and any(
            tok in wa_status for tok in ("verified", "confirmed", "active", "reachable", "live")
        )
    )


def _extract_contact_methods(lead: Lead) -> tuple[list[dict[str, Any]], bool, dict[str, Any]]:
    """Return (contact_methods, has_verified_contact, primary_summary) strictly honoring verification state.

    Hard rule: NEVER treat an unverified phone/mobile number as verified WhatsApp.
    """
    meta = lead.metadata_json or {}
    methods: list[dict[str, Any]] = []
    has_verified = False
    primary_email: str | None = None
    primary_email_verified = False
    primary_email_status: str | None = None
    primary_email_label: str | None = None

    contacts = list(lead.contacts or [])
    contacts.sort(
        key=lambda c: (
            0 if describe_email_verification_consistency(c)["is_verified_business_email"] else 1,
            0 if (c.verification_status or "") == "valid" else 1,
            0 if c.is_primary else 1,
        )
    )
    for c in contacts:
        vs = (c.verification_status or "unverified").lower()
        if vs in ("invalid", "bounced"):
            continue
        cons = describe_email_verification_consistency(c)
        is_ver = bool(cons["is_verified_business_email"])
        if is_ver:
            has_verified = True
        primary_email = c.email
        primary_email_verified = is_ver
        primary_email_status = c.email_status or vs
        primary_email_label = str(cons["label"])
        methods.append(
            {
                "type": "email",
                "value": c.email,
                "verified": is_ver,
                "status": primary_email_status,
                "label": primary_email_label,
                "source": c.source,
            }
        )
        break

    wa_capable = bool(meta.get("whatsapp_capable"))
    wa_status = str(meta.get("whatsapp_status") or "").lower()
    wa_explicitly_verified = _is_whatsapp_verified(meta)
    if wa_explicitly_verified:
        has_verified = True
        methods.append(
            {
                "type": "whatsapp",
                "value": meta.get("whatsapp_e164") or lead.phone,
                "verified": True,
                "status": wa_status,
                "source": "wa_probe",
            }
        )
    elif normalize_phone(lead.phone):
        # Published phone number — NOT marked as verified WhatsApp!
        methods.append(
            {
                "type": "phone",
                "value": lead.phone,
                "verified": False,
                "status": wa_status or "whatsapp_unverified",
                "source": lead.source,
            }
        )

    if lead.social_url:
        methods.append(
            {
                "type": "social",
                "value": lead.social_url,
                "verified": False,
                "status": "listed",
                "source": lead.source,
            }
        )

    summary = {
        "primary_email": primary_email,
        "primary_email_verified": primary_email_verified,
        "primary_email_status": primary_email_status,
        "primary_email_label": primary_email_label,
        "whatsapp_capable": wa_capable,
        "whatsapp_verified": wa_explicitly_verified,
        "whatsapp_status": wa_status or None,
        "whatsapp_e164": meta.get("whatsapp_e164") if wa_explicitly_verified else None,
        "whatsapp_url": meta.get("whatsapp_url") if wa_capable else None,
    }
    return methods, has_verified, summary


def _client_fit_qualification(lead: Lead, has_verified_contact: bool) -> QualificationResult | None:
    """Return the authoritative fit score only when identity, opportunity, and contact are proven."""
    if (lead.identity_status or "").upper() != "VERIFIED" or not has_verified_contact:
        return None

    result = evaluate_lead_qualification(
        lead,
        audit=lead.audit,
        contacts=list(lead.contacts or []),
    )
    if result.category not in ("HOT", "WARM") or result.opportunity_score < 60:
        return None
    return result


def build_opportunity_queue(
    db: Session,
    *,
    bucket: str = "priority",  # priority | HOT | WARM | NEEDS_REVIEW | UNREACHABLE | ALL | SENT
    niche_key: str | None = None,
    campaign_id: int | None = None,
    source_category: str | None = None,  # all | campaign | new_company | web3_builder | linktree_brand | indie_mvp
    q: str | None = None,
    whatsapp_only: bool = False,
    include_contacted: bool = False,
    limit: int = 40,
    offset: int = 0,
) -> dict[str, Any]:
    """Return fast, paginated, reachable-first opportunities using existing qualification fields."""
    norm_bucket = (bucket or "priority").strip().upper()
    norm_source = (source_category or "").strip().lower()
    if norm_source in ("", "all"):
        norm_source = ""
    is_sent_bucket = norm_bucket == "SENT"
    is_client_fit_bucket = norm_bucket == "CLIENT_FIT"
    # When filtering explicitly to a radar stream channel (New Co / Web3 / Bio / Startups),
    # include all non-SKIP qualification labels so freshly imported leads always appear immediately!
    if norm_bucket == "PRIORITY" and norm_source in _STREAM_SOURCE_CHANNELS:
        target_labels = ("HOT", "WARM", "NEEDS_REVIEW", "UNREACHABLE")
    elif norm_bucket in ("PRIORITY", "CLIENT_FIT"):
        target_labels = ("HOT", "WARM")
    elif norm_bucket in ("HOT", "WARM", "NEEDS_REVIEW", "UNREACHABLE", "SKIP"):
        target_labels = (norm_bucket,)
    else:
        # ALL explicitly excludes SKIP so junk doesn't clutter daily work
        target_labels = ("HOT", "WARM", "NEEDS_REVIEW", "UNREACHABLE")

    # Single aggregate query for live bucket tab counts (never includes SKIP in PRIORITY)
    count_stmt = select(Lead.qualification_label, func.count(Lead.id)).group_by(Lead.qualification_label)
    if not include_contacted:
        count_stmt = count_stmt.where(Lead.status.not_in(_TERMINAL_OUTREACH_STATUSES))
    if campaign_id is not None:
        count_stmt = count_stmt.where(Lead.campaign_id == campaign_id)
    if niche_key and niche_key.strip():
        count_stmt = count_stmt.where(Lead.niche_key == niche_key.strip().lower())
    raw_counts = db.execute(count_stmt).all()
    bucket_counts: dict[str, int] = {
        "HOT": 0,
        "WARM": 0,
        "NEEDS_REVIEW": 0,
        "UNREACHABLE": 0,
        "SKIP": 0,
    }
    for lbl, cnt in raw_counts:
        key = str(lbl or "NEEDS_REVIEW").upper()
        if key in ("COLD", "REJECTED"):
            key = "SKIP"
        if key in bucket_counts:
            bucket_counts[key] += int(cnt)
    bucket_counts["PRIORITY"] = bucket_counts["HOT"] + bucket_counts["WARM"]

    sent_cnt_stmt = select(func.count(Lead.id)).where(Lead.status.in_(_CONTACTED_SENT_STATUSES))
    if campaign_id is not None:
        sent_cnt_stmt = sent_cnt_stmt.where(Lead.campaign_id == campaign_id)
    if niche_key and niche_key.strip():
        sent_cnt_stmt = sent_cnt_stmt.where(Lead.niche_key == niche_key.strip().lower())
    bucket_counts["SENT"] = int(db.execute(sent_cnt_stmt).scalar() or 0)

    # Cross-DB exact count of verified WhatsApp leads (never counts unverified mobile numbers!)
    wa_meta_stmt = select(Lead.id, Lead.metadata_json).where(
        Lead.qualification_label.in_(("HOT", "WARM", "NEEDS_REVIEW", "UNREACHABLE"))
    )
    if not include_contacted:
        wa_meta_stmt = wa_meta_stmt.where(Lead.status.not_in(_TERMINAL_OUTREACH_STATUSES))
    if campaign_id is not None:
        wa_meta_stmt = wa_meta_stmt.where(Lead.campaign_id == campaign_id)
    if niche_key and niche_key.strip():
        wa_meta_stmt = wa_meta_stmt.where(Lead.niche_key == niche_key.strip().lower())
    wa_verified_ids: list[int] = []
    source_counts: dict[str, int] = {
        "all": 0,
        "campaign": 0,
        "new_company": 0,
        "web3_builder": 0,
        "linktree_brand": 0,
        "indie_mvp": 0,
    }
    source_ids: dict[str, list[int]] = {k: [] for k in _STREAM_SOURCE_CHANNELS}
    for lid, lsrc, lmeta in db.execute(
        select(Lead.id, Lead.source, Lead.metadata_json).where(
            Lead.qualification_label.in_(("HOT", "WARM", "NEEDS_REVIEW", "UNREACHABLE")),
            *((Lead.status.not_in(_TERMINAL_OUTREACH_STATUSES),) if not include_contacted else ()),
            *((Lead.campaign_id == campaign_id,) if campaign_id is not None else ()),
            *((Lead.niche_key == niche_key.strip().lower(),) if (niche_key and niche_key.strip()) else ()),
        )
    ).all():
        md = lmeta if isinstance(lmeta, dict) else {}
        if _is_whatsapp_verified(md):
            wa_verified_ids.append(int(lid))
        s_low = (lsrc or "").strip().lower()
        sig = str(md.get("signal_type") or "").strip().lower()
        if s_low == "new_company_registry" or md.get("newly_registered") or sig == "new_company":
            ch_key = "new_company"
        elif s_low == "web3_builder" or sig == "web3_builder":
            ch_key = "web3_builder"
        elif s_low == "linktree_brand" or sig == "linktree_brand":
            ch_key = "linktree_brand"
        elif s_low == "indie_mvp" or sig == "indie_mvp":
            ch_key = "indie_mvp"
        else:
            ch_key = "campaign"
        source_counts[ch_key] += 1
        source_counts["all"] += 1
        if ch_key in source_ids:
            source_ids[ch_key].append(int(lid))
    bucket_counts["WHATSAPP_VERIFIED"] = len(wa_verified_ids)

    # Main paginated query with eager-loaded audit + contacts (zero N+1 roundtrips!)
    client_fit_wa_ids: list[int] = []
    if is_client_fit_bucket:
        fit_wa_stmt = select(Lead.id, Lead.metadata_json).where(
            Lead.identity_status == "VERIFIED"
        )
        if not include_contacted:
            fit_wa_stmt = fit_wa_stmt.where(Lead.status.not_in(_TERMINAL_OUTREACH_STATUSES))
        if campaign_id is not None:
            fit_wa_stmt = fit_wa_stmt.where(Lead.campaign_id == campaign_id)
        if niche_key and niche_key.strip():
            fit_wa_stmt = fit_wa_stmt.where(Lead.niche_key == niche_key.strip().lower())
        for lead_id, metadata in db.execute(fit_wa_stmt).all():
            if _is_whatsapp_verified(metadata if isinstance(metadata, dict) else {}):
                client_fit_wa_ids.append(int(lead_id))

    if is_sent_bucket:
        base_where = [Lead.status.in_(_CONTACTED_SENT_STATUSES)]
    elif is_client_fit_bucket:
        verified_business_email = (
            select(Contact.id)
            .where(
                Contact.lead_id == Lead.id,
                Contact.verification_status == "valid",
                Contact.email_status.in_(
                    ("VERIFIED_PUBLIC_BUSINESS_EMAIL", "VERIFIED_BUSINESS_DOMAIN")
                ),
                Contact.is_disposable.is_(False),
                Contact.mx_valid.is_not(False),
            )
            .exists()
        )
        base_where = [
            Lead.identity_status == "VERIFIED",
            or_(verified_business_email, Lead.id.in_(client_fit_wa_ids)),
        ]
        if whatsapp_only:
            base_where.append(Lead.id.in_(client_fit_wa_ids))
        if not include_contacted:
            base_where.append(Lead.status.not_in(_TERMINAL_OUTREACH_STATUSES))
    else:
        base_where = [Lead.qualification_label.in_(target_labels)]
        if whatsapp_only:
            if not wa_verified_ids:
                return {
                    "bucket": norm_bucket,
                    "source_category": norm_source or "all",
                    "total": 0,
                    "limit": limit,
                    "offset": offset,
                    "has_more": False,
                    "bucket_counts": bucket_counts,
                    "source_counts": source_counts,
                    "items": [],
                }
            base_where.append(Lead.id.in_(wa_verified_ids))
        if not include_contacted:
            base_where.append(Lead.status.not_in(_TERMINAL_OUTREACH_STATUSES))

    if norm_source in _STREAM_SOURCE_CHANNELS and not is_client_fit_bucket:
        stream_match_ids = source_ids[norm_source]
        if not stream_match_ids:
            return {
                "bucket": norm_bucket,
                "source_category": norm_source,
                "total": 0,
                "limit": limit,
                "offset": offset,
                "has_more": False,
                "bucket_counts": bucket_counts,
                "source_counts": source_counts,
                "items": [],
            }
        base_where.append(Lead.id.in_(stream_match_ids))
    elif norm_source == "campaign" and not is_client_fit_bucket:
        all_stream_ids = [i for ids in source_ids.values() for i in ids]
        if all_stream_ids:
            base_where.append(Lead.id.not_in(all_stream_ids))
    if campaign_id is not None:
        base_where.append(Lead.campaign_id == campaign_id)
    if niche_key and niche_key.strip():
        base_where.append(Lead.niche_key == niche_key.strip().lower())
    if q and q.strip():
        needle = f"%{q.strip().lower()}%"
        base_where.append(
            func.lower(Lead.business_name).like(needle)
            | func.lower(Lead.city).like(needle)
            | func.lower(func.coalesce(Lead.root_domain, "")).like(needle)
        )

    total = int(
        db.execute(select(func.count(Lead.id)).where(*base_where)).scalar() or 0
    )

    priority_rank = case(
        (Lead.qualification_label == "HOT", 0),
        (Lead.qualification_label == "WARM", 1),
        (Lead.qualification_label == "NEEDS_REVIEW", 2),
        (Lead.qualification_label == "UNREACHABLE", 3),
        else_=4,
    )
    identity_rank = case(
        (Lead.identity_status == "VERIFIED", 0),
        (Lead.identity_status == "LIKELY_MATCH", 1),
        else_=2,
    )

    safe_limit = max(1, min(int(limit), 100))
    safe_offset = max(0, int(offset))

    order_cols = (
        (Lead.updated_at.desc(), Lead.id.desc())
        if is_sent_bucket
        else (
            priority_rank.asc(),
            identity_rank.asc(),
            Lead.need_score.desc().nulls_last(),
            Lead.id.desc(),
        )
    )
    fit_results: dict[int, QualificationResult] = {}
    if is_client_fit_bucket:
        candidates = (
            db.execute(
                select(Lead)
                .options(joinedload(Lead.audit), selectinload(Lead.contacts))
                .where(*base_where)
                .order_by(*order_cols)
            )
            .unique()
            .scalars()
            .all()
        )
        fit_candidates: list[tuple[Lead, QualificationResult]] = []
        fit_source_counts: dict[str, int] = {
            "all": 0,
            "campaign": 0,
            "new_company": 0,
            "web3_builder": 0,
            "linktree_brand": 0,
            "indie_mvp": 0,
        }
        for candidate in candidates:
            source_channel = classify_lead_source_channel(candidate)
            if norm_source and source_channel != norm_source:
                continue
            _, has_verified_contact, _ = _extract_contact_methods(candidate)
            result = _client_fit_qualification(candidate, has_verified_contact)
            if result is not None:
                fit_candidates.append((candidate, result))
                fit_source_counts[source_channel] += 1
                fit_source_counts["all"] += 1

        total = len(fit_candidates)
        bucket_counts["CLIENT_FIT"] = total
        source_counts = fit_source_counts
        page = fit_candidates[safe_offset : safe_offset + safe_limit]
        rows = [lead for lead, _ in page]
        fit_results = {lead.id: result for lead, result in page}
    else:
        rows = (
            db.execute(
                select(Lead)
                .options(joinedload(Lead.audit), selectinload(Lead.contacts))
                .where(*base_where)
                .order_by(*order_cols)
                .offset(safe_offset)
                .limit(safe_limit)
            )
            .unique()
            .scalars()
            .all()
        )

    items: list[dict[str, Any]] = []
    for lead in rows:
        meta = lead.metadata_json or {}
        dossier = meta.get("ai_dossier") if isinstance(meta.get("ai_dossier"), dict) else None
        recs = (dossier.get("ai_recommendations") or {}) if dossier else {}
        qual = meta.get("qualification") if isinstance(meta.get("qualification"), dict) else {}
        fit_result = fit_results.get(lead.id)

        methods, has_verified, csum = _extract_contact_methods(lead)
        verified_contact = next(
            (
                contact
                for contact in lead.contacts or []
                if describe_email_verification_consistency(contact)[
                    "is_verified_business_email"
                ]
            ),
            None,
        )
        evidence_summary = (
            fit_result.qualification_reason
            if fit_result
            else (
                str(recs.get("why_relevant") or "").strip()
                or str(lead.qualification_reason or "").strip()
                or "Evaluated by unified 5-factor qualification engine."
            )
        )
        recommended_service = str(recs.get("recommended_service") or "").strip() or (
            "Independent branded website" if not lead.website_url else "Targeted website improvement"
        )
        fit_reasons: list[str] = []
        if fit_result:
            contact_reason = (
                f"Verified business contact: {csum['primary_email_label']}"
                if csum["primary_email_verified"]
                else "Explicitly verified WhatsApp contact"
            )
            opportunity_reasons = [
                reason
                for reason in fit_result.positive_factors
                if reason not in (
                    "Business identity verified",
                    "Verified reachable email address",
                    "Confirmed WhatsApp-capable contact number",
                )
            ]
            fit_reasons = [
                "Business identity verified",
                contact_reason,
                *opportunity_reasons[:3],
            ]
        items.append(
            {
                "id": lead.id,
                "campaign_id": lead.campaign_id,
                "business_name": lead.business_name,
                "niche_key": lead.niche_key,
                "city": lead.city,
                "country_code": lead.country_code,
                "timezone": lead.timezone,
                "phone": lead.phone,
                "website_url": lead.website_url,
                "root_domain": lead.root_domain,
                "social_url": lead.social_url,
                "primary_email": csum["primary_email"],
                "primary_email_verified": csum["primary_email_verified"],
                "primary_email_status": csum["primary_email_status"],
                "primary_email_label": csum["primary_email_label"],
                "whatsapp_capable": csum["whatsapp_capable"],
                "whatsapp_verified": csum["whatsapp_verified"],
                "whatsapp_status": csum["whatsapp_status"],
                "whatsapp_e164": csum["whatsapp_e164"],
                "whatsapp_url": csum["whatsapp_url"],
                "status": lead.status,
                "qualification_label": (
                    fit_result.category
                    if fit_result
                    else (lead.qualification_label or "NEEDS_REVIEW")
                ),
                "need_bucket": lead.need_bucket,
                "overall_score": (
                    fit_result.overall_score
                    if fit_result
                    else int(lead.need_score or 0)
                ),
                "client_fit_score": fit_result.overall_score if fit_result else None,
                "client_fit_reasons": fit_reasons,
                "client_fit_score_factors": (
                    {
                        "opportunity_evidence": fit_result.opportunity_score,
                        "reachability": fit_result.reachability_score,
                        "identity_confidence": fit_result.identity_confidence_score,
                        "business_value": fit_result.business_value_score,
                        "digital_maturity_fit": fit_result.digital_maturity_fit_score,
                    }
                    if fit_result
                    else None
                ),
                "source_reference": lead.source_ref if fit_result else None,
                "website_evidence_url": (
                    (lead.audit.final_url if lead.audit else None) or lead.website_url
                    if fit_result
                    else None
                ),
                "contact_evidence_url": (
                    verified_contact.source_url if verified_contact and fit_result else None
                ),
                "identity_status": lead.identity_status or "UNVERIFIED",
                "identity_confidence": lead.identity_confidence,
                "opportunity_type": lead.opportunity_type,
                "website_status": (lead.audit.website_status if lead.audit else meta.get("website_status")) or ("NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN"),
                "recommended_service": recommended_service,
                "evidence_summary": evidence_summary,
                "outreach_angle": recs.get("outreach_angle"),
                "contact_methods": methods,
                "has_verified_contact": has_verified,
                "detected_language": lead.preferred_language or meta.get("detected_language"),
                "google_rating": meta.get("google_rating"),
                "google_review_count": meta.get("google_review_count"),
                "has_cached_dossier": dossier is not None,
                "positive_factors": (
                    fit_result.positive_factors[:3]
                    if fit_result
                    else (qual.get("positive_factors") or [])[:3]
                ),
                "missing_information": (
                    fit_result.missing_information[:2]
                    if fit_result
                    else (qual.get("missing_information") or [])[:2]
                ),
                "source": lead.source,
                "source_category": classify_lead_source_channel(lead),
                "source_label": SOURCE_CHANNEL_LABELS.get(classify_lead_source_channel(lead), "Campaign"),
                "preferred_channel": meta.get("preferred_channel"),
                "created_at": lead.created_at.isoformat() if lead.created_at else None,
            }
        )

    return {
        "bucket": norm_bucket,
        "source_category": norm_source or "all",
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(items)) < total,
        "bucket_counts": bucket_counts,
        "source_counts": source_counts,
        "items": items,
    }
