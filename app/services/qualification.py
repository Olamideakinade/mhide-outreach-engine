"""Phase 1 (P0.2): Unified 5-factor Lead Scoring & Qualification Engine.

Single authoritative source of truth for:
  - overall_score (0–100)
  - 5 weighted factor scores (Opportunity 30%, Reachability 25%, Identity 20%, Business Value 15%, Digital Maturity Fit 10%)
  - qualification category: HOT | WARM | NEEDS_REVIEW | UNREACHABLE | SKIP
  - synchronized legacy fields: lead.need_score, lead.need_bucket, lead.qualification_label, lead.qualification_reason
  - complete explainability (positive_factors, negative_factors, missing_information)
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Contact, Lead, WebsiteAudit
from app.services.normalization import detect_email_typo_reason, normalize_phone

ENGINE_VERSION = "p0.2-v1"

WEIGHTS: dict[str, float] = {
    "opportunity_evidence": 0.30,
    "reachability": 0.25,
    "identity_confidence": 0.20,
    "business_value": 0.15,
    "digital_maturity_fit": 0.10,
}

# Realistic commercial project value priors by niche (never fabricated client facts)
_NICHE_VALUE_SCORES: dict[str, int] = {
    "med_spa": 88,
    "clinic": 86,
    "dentist": 84,
    "law_firm": 84,
    "accountant": 78,
    "interior_design": 82,
    "roofer_contractor": 80,
    "boutique_hotel": 82,
    "real_estate": 78,
    "hvac": 76,
    "plumber": 74,
    "salon_spa": 72,
    "gym_fitness": 70,
    "restaurant": 66,
}

_GENERIC_JUNK_NAMES = {
    "home",
    "homepage",
    "contents",
    "index",
    "welcome",
    "about",
    "about us",
    "contact",
    "contact us",
    "unknown",
    "untitled",
    "website",
    "services",
    "menu",
    "main",
    "page",
}

_UNCERTAIN_WEBSITE_STATUSES = {
    "BOT_PROTECTED",
    "ACCESS_RESTRICTED",
    "CONNECTION_TIMEOUT",
    "TEMPORARILY_UNAVAILABLE",
    "UNKNOWN",
    "DISCOVERY_INCONCLUSIVE",
    "NEEDS_MANUAL_REVIEW",
}


@dataclass
class QualificationResult:
    """Explainable, reproducible result from the unified 5-factor qualification engine."""

    category: str  # HOT | WARM | NEEDS_REVIEW | UNREACHABLE | SKIP
    overall_score: int
    opportunity_score: int
    reachability_score: int
    identity_confidence_score: int
    business_value_score: int
    digital_maturity_fit_score: int
    has_usable_contact: bool
    contact_routes: list[str] = field(default_factory=list)
    positive_factors: list[str] = field(default_factory=list)
    negative_factors: list[str] = field(default_factory=list)
    missing_information: list[str] = field(default_factory=list)
    qualification_reason: str = ""
    weights: dict[str, float] = field(default_factory=lambda: dict(WEIGHTS))
    engine_version: str = ENGINE_VERSION
    evaluated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def need_bucket(self) -> str:
        """Synchronized lowercase legacy bucket matching qualification_label 1-to-1."""
        return self.category.lower()

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "qualification_label": self.category,
            "need_bucket": self.need_bucket,
            "overall_score": self.overall_score,
            "opportunity_score": self.opportunity_score,
            "reachability_score": self.reachability_score,
            "identity_confidence_score": self.identity_confidence_score,
            "business_value_score": self.business_value_score,
            "digital_maturity_fit_score": self.digital_maturity_fit_score,
            "has_usable_contact": self.has_usable_contact,
            "contact_routes": list(self.contact_routes),
            "positive_factors": list(self.positive_factors),
            "negative_factors": list(self.negative_factors),
            "missing_information": list(self.missing_information),
            "qualification_reason": self.qualification_reason,
            "weights": dict(self.weights),
            "engine_version": self.engine_version,
            "evaluated_at": self.evaluated_at,
            # Legacy compatibility keys used by existing web/iOS views
            "score": self.overall_score,
            "bucket": self.need_bucket,
            "primary_reason": self.qualification_reason,
        }


def _clamp(val: float | int, lo: int = 0, hi: int = 100) -> int:
    return max(lo, min(hi, int(round(val))))


def _is_suspect_generic_name(name: str | None) -> bool:
    clean = (name or "").strip().lower()
    if not clean or len(clean) <= 2:
        return True
    if clean in _GENERIC_JUNK_NAMES:
        return True
    return False


def evaluate_lead_qualification(
    lead: Lead,
    *,
    audit: WebsiteAudit | None = None,
    contacts: list[Contact] | None = None,
) -> QualificationResult:
    """Compute unified, evidence-based 5-factor qualification for a lead.

    Guaranteed invariants:
      1. A lead with NO usable contact route can NEVER be HOT (becomes UNREACHABLE if opportunity exists).
      2. A missing website alone NEVER forces HOT status.
      3. Uncertain/conflicting audits (BOT_PROTECTED, TIMEOUT, IDENTITY_MISMATCH, etc.) become NEEDS_REVIEW.
      4. Enterprise/chain/well-built sites without an app opportunity become SKIP.
      5. overall_score mathematically equals the exact rounded weighted sum of the 5 factor scores.
    """
    eff_audit = audit if audit is not None else lead.audit
    eff_contacts = list(contacts) if contacts is not None else list(lead.contacts or [])
    meta = lead.metadata_json or {}

    positives: list[str] = []
    negatives: list[str] = []
    missing: list[str] = []

    website_url = (lead.website_url or "").strip() or None
    social_url = (lead.social_url or "").strip() or None
    ws = ((eff_audit.website_status if eff_audit else None) or meta.get("website_status") or "").upper()
    if not ws:
        ws = "NO_WEBSITE_FOUND" if not website_url else "UNKNOWN"
    opp_type = ((eff_audit.opportunity_type if eff_audit else None) or meta.get("opportunity_type") or lead.opportunity_type or "").upper()
    id_status = ((eff_audit.identity_status if eff_audit else None) or lead.identity_status or "UNVERIFIED").upper()
    id_conflicts = list(meta.get("identity_conflicts") or [])
    reasons = list((eff_audit.reasons_json if eff_audit else None) or [])

    # ------------------------------------------------------------------
    # 1. OPPORTUNITY EVIDENCE (30%)
    # ------------------------------------------------------------------
    opp_score = 0
    is_disqualified = opp_type == "ENTERPRISE_OR_CHAIN"
    is_uncertain_site = False
    is_well_built = opp_type == "WELL_BUILT_WEBSITE"
    is_app_pitch = opp_type == "MOBILE_APP_OPPORTUNITY"
    redirects_to_social = bool(eff_audit and eff_audit.redirects_to_social)
    has_confirmed_no_site = (not website_url or redirects_to_social) and (
        ws == "NO_WEBSITE_FOUND" or opp_type == "NO_WEBSITE" or redirects_to_social
    )
    has_verified_double_check = bool(meta.get("website_double_checked") or meta.get("website_verified_at"))

    if is_disqualified:
        opp_score = 5
        negatives.append("Identified as enterprise, franchise, or multi-location chain")
    elif ws in ("CONFIRMED_OFFLINE",):
        opp_score = 92
        positives.append("Official website confirmed offline / discontinued")
    elif ws == "DNS_FAILURE":
        opp_score = 80
        positives.append("Official domain failing DNS resolution")
    elif ws == "SSL_OR_TLS_ERROR":
        opp_score = 78
        positives.append("Verified SSL/TLS security error on official website")
    elif ws in _UNCERTAIN_WEBSITE_STATUSES and website_url:
        opp_score = 35
        is_uncertain_site = True
        negatives.append(f"Website check inconclusive ({ws.replace('_', ' ').lower()})")
        missing.append("Conclusive website audit")
    elif opp_type == "INSUFFICIENT_EVIDENCE":
        opp_score = 30
        is_uncertain_site = True
        negatives.append("Insufficient website audit evidence")
        missing.append("Additional website research")
    elif is_app_pitch:
        opp_score = 74
        positives.append("Strong repeat-client business suited for a branded mobile app")
    elif has_confirmed_no_site:
        # Missing website alone is NOT automatically 95/HOT — require corroborating signals!
        if has_verified_double_check:
            opp_score = 68
            positives.append("Double-checked discovery found no independent website")
        else:
            opp_score = 52
            positives.append("No standalone website found in initial discovery")
            missing.append("Independent website double-check confirmation")
        if redirects_to_social:
            opp_score = max(opp_score, 72)
            positives.append("Domain redirects directly to social media instead of a standalone website")
        elif social_url:
            opp_score = min(100, opp_score + 12)
            positives.append("Active social profile without an independent branded website")
    elif eff_audit is not None and ws in ("WORKING", "WORKING_WITH_REDIRECT"):
        # Score concrete verified technical/conversion issues only
        pts = 0
        if eff_audit.has_https is False or eff_audit.ssl_valid is False:
            pts += 32
            positives.append("Site loads over insecure HTTP ('Not Secure')")
        if eff_audit.has_mobile_viewport is False:
            pts += 26
            positives.append("Missing mobile viewport tag for phone visitors")
        if eff_audit.mobile_pagespeed_score is not None and eff_audit.mobile_pagespeed_score < 50:
            pts += 24
            positives.append(f"Slow mobile PageSpeed score ({eff_audit.mobile_pagespeed_score}/100)")
        elif eff_audit.mobile_pagespeed_score is not None and eff_audit.mobile_pagespeed_score < 70:
            pts += 12
            positives.append(f"Below-average mobile speed ({eff_audit.mobile_pagespeed_score}/100)")
        if eff_audit.copyright_year is not None and datetime.now(timezone.utc).year - eff_audit.copyright_year >= 3:
            pts += 16
            positives.append(f"Outdated footer copyright year ({eff_audit.copyright_year})")
        if eff_audit.has_contact_form is False and eff_audit.has_booking_cta is False:
            pts += 18
            positives.append("No clear booking CTA or contact form detected")
        missing_seo = sum(
            1 for f in (eff_audit.has_title, eff_audit.has_meta_description, eff_audit.has_h1) if f is False
        )
        if missing_seo >= 2:
            pts += 12
            positives.append("Multiple foundational SEO tags missing")
        if eff_audit.detected_tech in ("GoDaddy Website Builder", "Weebly", "Jimdo"):
            pts += 12
            positives.append(f"Uses basic legacy builder ({eff_audit.detected_tech})")
        if pts > 0:
            opp_score = _clamp(pts)
        elif is_well_built:
            opp_score = 12
            negatives.append("Existing website appears modern and well-built with no verified defects")
        else:
            opp_score = 20
            negatives.append("No strong verified digital defect detected")
    elif not website_url:
        # Unaudited lead with no URL yet — uncertain, NOT HOT!
        opp_score = 35
        is_uncertain_site = True
        missing.append("Website discovery and audit")
    else:
        opp_score = 25
        is_uncertain_site = True
        missing.append("Website audit")

    opp_score = _clamp(opp_score)

    # ------------------------------------------------------------------
    # 2. REACHABILITY (25%)
    # ------------------------------------------------------------------
    reach_pts = 0
    routes: list[str] = []
    usable_email_found = False
    verified_email_found = False

    for c in eff_contacts:
        st = (c.verification_status or "unverified").lower()
        if st in ("invalid", "bounced"):
            continue
        if detect_email_typo_reason(c.email):
            continue
        usable_email_found = True
        if st == "valid":
            verified_email_found = True

    if verified_email_found:
        reach_pts += 82
        routes.append("verified_email")
        positives.append("Verified reachable email address")
    elif usable_email_found:
        reach_pts += 52
        routes.append("unverified_email")
        positives.append("Public email found (mailbox unconfirmed)")
        missing.append("Verified email confirmation")

    wa_capable = bool(meta.get("whatsapp_capable"))
    phone_digits = normalize_phone(lead.phone)
    if wa_capable:
        reach_pts += 32 if usable_email_found else 78
        routes.append("whatsapp")
        positives.append("Confirmed WhatsApp-capable contact number")
    elif phone_digits:
        reach_pts += 18 if usable_email_found else 42
        routes.append("phone")
        positives.append("Published business phone number")

    if social_url or (redirects_to_social and eff_audit and eff_audit.final_url):
        reach_pts += 12 if routes else 34
        routes.append("social_dm")
        positives.append("Social profile contact route available")

    has_usable_contact = bool(routes)
    reach_score = _clamp(reach_pts) if has_usable_contact else 0
    if not has_usable_contact:
        negatives.append("No usable email, phone, WhatsApp, or social contact route")
        missing.extend(["Business email address", "Phone / WhatsApp number"])

    # ------------------------------------------------------------------
    # 3. IDENTITY CONFIDENCE (20%)
    # ------------------------------------------------------------------
    suspect_name = _is_suspect_generic_name(lead.business_name)
    if suspect_name:
        id_score = 5
        negatives.append(f"Generic or invalid business name ('{lead.business_name}')")
    elif id_status == "VERIFIED":
        id_score = 95
        positives.append("Business identity verified")
    elif id_status == "LIKELY_MATCH":
        id_score = 76
        positives.append("Likely business identity match")
    elif id_status == "NEEDS_REVIEW":
        id_score = 40
        negatives.append("Identity requires review")
        missing.append("Stronger identity verification")
    elif id_status == "IDENTITY_MISMATCH":
        id_score = 8
        negatives.append("Conflicting business/website identity detected")
    elif id_status == "REJECTED":
        id_score = 0
        negatives.append("Business identity rejected")
    else:
        # UNVERIFIED — give modest base only if sourced from structured geo directory with city
        id_score = 38 if (lead.source in ("overpass", "nominatim", "google_places") and lead.city) else 25
        missing.append("Identity verification")

    if id_conflicts:
        id_score = max(0, id_score - min(30, len(id_conflicts) * 15))
        negatives.append(f"{len(id_conflicts)} identity conflict(s) recorded")
    id_score = _clamp(id_score)

    # ------------------------------------------------------------------
    # 4. BUSINESS VALUE (15%)
    # ------------------------------------------------------------------
    val_score = _NICHE_VALUE_SCORES.get((lead.niche_key or "").lower(), 58)
    rating = meta.get("google_rating")
    review_cnt = meta.get("google_review_count")
    if isinstance(rating, (int, float)) and rating >= 4.2:
        val_score += 8
        positives.append(f"Strong customer rating ({rating:.1f}★)")
    if isinstance(review_cnt, int):
        if review_cnt >= 50:
            val_score += 10
            positives.append(f"Established business ({review_cnt} reviews)")
        elif review_cnt >= 15:
            val_score += 5
    elif rating is None and review_cnt is None:
        missing.append("Google rating / review volume")
    val_score = _clamp(val_score)

    # ------------------------------------------------------------------
    # 5. DIGITAL MATURITY FIT (10%)
    # ------------------------------------------------------------------
    if is_disqualified or suspect_name:
        fit_score = 10
    elif ws in ("CONFIRMED_OFFLINE", "DNS_FAILURE", "SSL_OR_TLS_ERROR"):
        fit_score = 92
    elif has_confirmed_no_site and social_url:
        fit_score = 90
    elif has_confirmed_no_site:
        fit_score = 78
    elif is_app_pitch:
        fit_score = 80
    elif opp_score >= 45 and not is_well_built:
        fit_score = 82
    elif is_well_built:
        fit_score = 18
    else:
        fit_score = 45
    fit_score = _clamp(fit_score)

    # ------------------------------------------------------------------
    # WEIGHTED OVERALL SCORE (EXACT, REPRODUCIBLE)
    # ------------------------------------------------------------------
    overall_score = _clamp(
        opp_score * WEIGHTS["opportunity_evidence"]
        + reach_score * WEIGHTS["reachability"]
        + id_score * WEIGHTS["identity_confidence"]
        + val_score * WEIGHTS["business_value"]
        + fit_score * WEIGHTS["digital_maturity_fit"]
    )

    # ------------------------------------------------------------------
    # AUTHORITATIVE CATEGORY DECISION (Single Source of Truth)
    # ------------------------------------------------------------------
    if suspect_name or is_disqualified or id_status == "REJECTED":
        category = "SKIP"
        reason = (
            "Generic/invalid business name"
            if suspect_name
            else ("Enterprise/chain outside target independent SMB scope" if is_disqualified else "Identity rejected")
        )
    elif id_status == "IDENTITY_MISMATCH":
        category = "NEEDS_REVIEW"
        reason = "Conflicting business and website identity signals — verify before contacting"
    elif is_well_built and not is_app_pitch and opp_score < 35:
        category = "SKIP"
        reason = "Existing website is already strong with no verified improvement opportunity"
    elif is_uncertain_site:
        category = "NEEDS_REVIEW"
        reason = (
            reasons[0]
            if reasons
            else f"Website status uncertain ({ws.replace('_', ' ').lower()}) — manual check needed"
        )
    elif not has_usable_contact:
        if opp_score >= 40:
            category = "UNREACHABLE"
            reason = "Potential opportunity found, but no usable email, phone, WhatsApp, or social contact route yet"
        else:
            category = "SKIP"
            reason = "Weak opportunity evidence and no usable contact route"
    elif overall_score >= 62 and opp_score >= 50 and id_score >= 55 and reach_score >= 45 and has_usable_contact:
        category = "HOT"
        reason = (
            f"Verified opportunity ({opp_score}/100) with usable contact ({', '.join(routes[:2])}) "
            f"and reliable identity ({id_score}/100)"
        )
    elif opp_score >= 35 or (overall_score >= 45 and has_usable_contact):
        category = "WARM"
        if id_score < 55:
            reason = "Opportunity and contact found, but identity confidence needs strengthening"
        elif not verified_email_found and not wa_capable:
            reason = "Potential opportunity, but stronger contact verification would boost reply odds"
        else:
            reason = "Moderate digital opportunity — worth reviewing before outreach"
    else:
        category = "SKIP"
        reason = "Weak verified improvement opportunity relative to outreach effort"

    return QualificationResult(
        category=category,
        overall_score=overall_score,
        opportunity_score=opp_score,
        reachability_score=reach_score,
        identity_confidence_score=id_score,
        business_value_score=val_score,
        digital_maturity_fit_score=fit_score,
        has_usable_contact=has_usable_contact,
        contact_routes=routes,
        positive_factors=positives[:6],
        negative_factors=negatives[:6],
        missing_information=list(dict.fromkeys(missing))[:5],
        qualification_reason=reason,
    )


def apply_unified_qualification(
    db: Session,
    lead: Lead,
    *,
    audit: WebsiteAudit | None = None,
    contacts: list[Contact] | None = None,
    save_rollback_snapshot: bool = False,
    update_lead_status: bool = True,
) -> QualificationResult:
    """Evaluate and synchronize lead.need_score, need_bucket, qualification_label, qualification_reason, and metadata."""
    eff_contacts = (
        contacts
        if contacts is not None
        else list(
            db.execute(select(Contact).where(Contact.lead_id == lead.id))
            .scalars()
            .all()
        )
    )
    res = evaluate_lead_qualification(lead, audit=audit, contacts=eff_contacts)

    meta = dict(lead.metadata_json or {})
    if save_rollback_snapshot and "pre_phase1_qualification" not in meta:
        meta["pre_phase1_qualification"] = {
            "need_score": lead.need_score,
            "need_bucket": lead.need_bucket,
            "qualification_label": lead.qualification_label,
            "qualification_reason": lead.qualification_reason,
            "status": lead.status,
            "backed_up_at": datetime.now(timezone.utc).isoformat(),
        }

    lead.need_score = res.overall_score
    lead.qualification_label = res.category
    lead.need_bucket = res.need_bucket
    lead.qualification_reason = res.qualification_reason
    meta["qualification"] = res.to_dict()
    lead.metadata_json = meta

    # Preserve terminal/active outreach statuses; only update pre-outreach pipeline statuses!
    if update_lead_status and lead.status in ("new", "qualified", "warm", "skipped", "no_email"):
        if res.category == "HOT":
            lead.status = "qualified"
        elif res.category == "WARM":
            lead.status = "warm"
        elif res.category == "UNREACHABLE":
            lead.status = "no_email"
        elif res.category == "SKIP":
            lead.status = "skipped"

    return res
