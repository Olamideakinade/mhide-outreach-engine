"""Grounded 3-step sequence builder, strict deliverability/spam linter, and review helpers."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import CopyContext, CopywriterAdapter, DraftEmail
from app.adapters.llm import (
    OPT_OUT_LINE,
    TemplateCopywriter,
    _draft_sequence_issues,
    build_factual_brief,
    get_copywriter,
    get_opt_out_line,
)
from app.config import get_settings
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.presets import get_niche_preset

logger = logging.getLogger(__name__)

_PLACEHOLDER_RE = re.compile(
    r"(\{\{[^}]+\}\}|\[(?:name|first\s*name|company|brand|city|link|url|insert[^\]]*|your[^\]]*)\]|"
    r"<(?:name|company|insert[^>]*)>|\bTBD\b|\bTODO\b|\bLOREM IPSUM\b)",
    re.IGNORECASE,
)

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_UNWANTED_MEDIA_RE = re.compile(r"\b(?:videos?|walk[\s-]?throughs?|recording)\b", re.IGNORECASE)
DEFAULT_OFFER_SUMMARY = "a brief written outline of two practical website improvements"

_GENERIC_SUBJECT_RE = re.compile(
    r"^(?:your website(?: error| access| is down| link)?|website(?: idea| redesign| update)?|"
    r"quick question(?: about your website)?|digital presence for .+|"
    r"online presence for .+|free website(?: idea| mockup)?)$",
    re.IGNORECASE,
)

_SPAM_PHRASES_RE = re.compile(
    r"\b(act now|limited time offer|100%\s*free|guaranteed results?|risk[- ]free|"
    r"buy now|click here|double your revenue|make money fast|urgent response|"
    r"congratulations|winner|free trial!!!|cash bonus|"
    r"unlock your potential|elevate your digital presence|transform your online experience|"
    r"i noticed an opportunity|one easy win|i believe there'?s an opportunity|"
    r"before committing to anything|worth sending over\?|"
    r"no pitch either way|just curious|no pressure whatsoever|"
    r"i completely understand if not|i won'?t bother you again|"
    r"i recently looked into your online visibility|"
    r"i noticed a gap in your digital presence|"
    r"unlock your business'?s full potential|"
    r"high[- ]converting websites?|"
    r"in today'?s digital landscape|"
    r"i believe your business could benefit|"
    r"i would love to explore the possibility|"
    r"i help businesses scale|"
    r"guaranteed (?:customers|bookings|rankings|leads)|"
    r"first[- ]page google rankings?|"
    r"owning the digital experience|renting space on a platform|"
    r"convert social followers into long[- ]term|"
    r"verify credibility before committing|bridge that gap|"
    r"turn local searches into scheduled|"
    r"third[- ]party social platform for your business identity|"
    r"performance[- ]focused websites|"
    r"based in [a-z]{3,}|local to [a-z]{3,}|"
    r"stuck on a verification screen|"
    r"scaring off (?:potential )?customers|"
    r"missing out on|"
    r"losing (?:potential )?(?:customers|clients|patients)|"
    r"costing you (?:customers|clients|patients|money|revenue))\b",
    re.IGNORECASE,
)

_STEP_WORD_BOUNDS: dict[int, tuple[int, int]] = {
    1: (30, 160),
    2: (15, 120),
    3: (15, 75),
}


@dataclass
class LintResult:
    """Validation outcome for a single outbound draft email."""

    passed: bool
    issues: list[str] = field(default_factory=list)
    word_count: int = 0
    link_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DraftGenerationSummary:
    """Metrics returned after generating 3-step drafts for a campaign."""

    campaign_id: int
    provider: str
    sequences_created: int = 0
    sequences_regenerated: int = 0
    skipped_existing: int = 0
    skipped_no_primary_email: int = 0
    lint_warnings: int = 0
    fallback_used: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def lint_draft(step: int, subject: str, body: str, *, language_code: str = "en") -> LintResult:
    """Block placeholders, spam phrasing, video offers, link overload, and bad length (multilingual-safe)."""
    issues: list[str] = []
    subj = (subject or "").strip()
    text = (body or "").strip()

    if not subj:
        issues.append("Subject is empty")
    elif len(subj) > 100:
        issues.append(f"Subject is too long ({len(subj)} chars; keep <= 100)")
    elif step == 1 and _GENERIC_SUBJECT_RE.match(subj):
        issues.append(
            f"Subject is too generic ('{subj}') — include the actual business name or street"
        )

    if not text:
        return LintResult(passed=False, issues=issues + ["Body is empty"])

    combined = f"{subj}\n{text}"
    placeholder_hits = _PLACEHOLDER_RE.findall(combined)
    if placeholder_hits:
        issues.append(f"Leftover placeholder detected: {placeholder_hits[0]}")

    spam_hits = _SPAM_PHRASES_RE.findall(combined)
    if spam_hits:
        issues.append(f"Spam-trigger phrase detected: '{spam_hits[0]}'")

    if _UNWANTED_MEDIA_RE.search(combined):
        issues.append("Offer a brief written outline instead of a video or walkthrough")

    if "!!" in combined or combined.count("!") > 2:
        issues.append("Too many exclamation marks (keep plain and conversational)")

    # Flag excessive ALL-CAPS words (>= 4 letters, excluding short acronyms like SEO/SSL/HTTP)
    allowed_caps = {"HTTP", "HTTPS", "SEO", "HTML", "CSS", "HVAC", "PDF", "FAQ", "CTA"}
    all_caps = [
        w
        for w in re.findall(r"\b[A-Z]{4,}\b", combined)
        if w not in allowed_caps
    ]
    if len(all_caps) >= 2:
        issues.append(f"Excessive ALL-CAPS words: {', '.join(all_caps[:3])}")

    links = _URL_RE.findall(text)
    link_count = len(links)
    if step == 1 and link_count > 0:
        issues.append(
            f"Step 1 must contain 0 links for Gmail deliverability (found {link_count})"
        )
    elif link_count > 1:
        issues.append(f"Too many links in follow-up (found {link_count}; max 1)")

    words = text.split()
    word_count = len(words)
    min_w, max_w = _STEP_WORD_BOUNDS.get(step, (15, 160))
    if word_count < min_w:
        issues.append(f"Draft too short for step {step} ({word_count} words; min {min_w})")
    elif word_count > max_w:
        issues.append(f"Draft too long for step {step} ({word_count} words; max {max_w})")

    if step == 1:
        low_text = (
            text.lower()
            .replace("’", "'")
            .replace("‘", "'")
            .replace("“", '"')
            .replace("”", '"')
        )
        if not any(
            kw in low_text
            for kw in (
                "reply 'no'",
                'reply "no"',
                "won't reach out",
                "won't follow up",
                "wont reach out",
                "wont follow up",
                "no further",
                "unsubscribe",
                "opt out",
                "stop reaching out",
                # French / Spanish / German / Italian / Portuguese / Dutch / Arabic / Turkish / Polish / CJK
                "répondez",
                "recontacterai",
                "responde simplemente",
                "volveré a escribirte",
                "antworten sie einfach",
                "melde mich nicht",
                "rispondi semplicemente",
                "non ti scriverò",
                "basta responder",
                "não entrarei mais",
                "antwoord dan",
                "geen contact meer",
                "ردّوا",
                "لن أتواصل",
                "tekrar yazmam",
                "wystarczy odpisać",
                "ご返信ください",
                "연락드리지 않겠습니다",
                "不需要",
            )
        ):
            issues.append("Step 1 should include a polite opt-out line")
        if "?" not in text and "؟" not in text and "？" not in text:
            issues.append("Step 1 should include one clear question inviting a reply")

    return LintResult(
        passed=len(issues) == 0,
        issues=issues,
        word_count=word_count,
        link_count=link_count,
    )


def infer_business_specialty(lead: Lead, niche_label: str) -> str:
    """Determine what the business ACTUALLY does from its own name, URLs, summary, and site text."""
    audit = lead.audit
    meta = lead.metadata_json or {}
    url_hints = " ".join(
        part for part in (lead.website_url or "", lead.social_url or "") if part
    ).lower()
    blob = " ".join(
        part
        for part in (
            lead.business_name or "",
            url_hints,
            lead.brand_summary or "",
            (audit.raw_excerpt[:500] if (audit and audit.raw_excerpt) else ""),
            str(meta.get("description") or ""),
            str(meta.get("cuisine") or ""),
        )
        if part
    ).lower()
    name_and_url = f"{lead.business_name or ''} {url_hints}".lower()

    if any(k in name_and_url for k in ("supplies", "supply", "wholesale", "distributor", "manufacturing")):
        return "B2B materials supplier / wholesale distributor (likely not a local retail service)"
    if any(k in name_and_url for k in ("allergy", "asthma")):
        return "allergy and asthma medical clinic"
    if "orthodont" in name_and_url:
        return "orthodontic dental practice"
    if any(k in name_and_url for k in ("barber", "kutting", "fade", "barbershop")):
        return "barbershop"
    if any(k in name_and_url for k in ("nail", "nails")):
        return "nail and beauty salon"
    if any(k in name_and_url for k in ("tan ", "tanning", "tan it", "tanit")):
        return "tanning studio"
    if any(k in name_and_url for k in ("salon", "coiffure", "hair")):
        return "hair and beauty salon"
    if "polyclinic" in name_and_url or "medical center" in name_and_url or "medical centre" in name_and_url:
        return "medical clinic"
    if any(k in name_and_url for k in ("dent", "smile", "tooth", "teeth")):
        return "dental practice"
    if any(k in name_and_url for k in ("boot camp", "bootcamp", "weightlifting", "crossfit", "athlet")):
        return "fitness training gym"
    if "pilates" in name_and_url or "yoga" in name_and_url:
        return "Pilates and yoga studio"
    if any(k in name_and_url for k in ("tennis", "padel", "pickleball")):
        return "racquet and sports club"
    if any(k in name_and_url for k in ("insurance", "tax", "accounting", "cpa", "bookkeeping")):
        return "accounting and tax firm"
    if any(k in name_and_url for k in ("architect", "interior")):
        return "architecture and interior design studio"
    if any(k in name_and_url for k in ("roof", "contractor", "construction", "builder")):
        return "roofing and contracting company"
    if any(k in blob for k in ("botox", "filler", "laser", "medspa", "med spa", "aesthetics")):
        return "med-spa and aesthetics clinic"
    if any(k in name_and_url for k in ("beauty", "spa")):
        return "beauty salon and spa"
    return niche_label


def match_relevant_project_proof(
    specialty: str,
    *,
    niche_key: str = "",
    business_name: str = "",
    is_mobile_app_pitch: bool = False,
) -> str | None:
    """Match the prospect's industry to one of Mhide's 9 real scanned sites, or None if none fits."""
    from app.services.portfolio_matcher import format_portfolio_proof_plain, match_portfolio_project

    proj = match_portfolio_project(
        niche_key=niche_key,
        business_name=business_name,
        specialty=specialty,
        is_mobile_app_pitch=is_mobile_app_pitch,
    )
    return format_portfolio_proof_plain(proj)


def _clean_page_excerpt(raw: str | None, max_chars: int = 1600) -> str | None:
    """Strip cookie/nav boilerplate so Gemini sees actual business services & copy."""
    if not raw:
        return None
    cleaned = re.sub(
        r"\b(skip to (?:main )?content|accept (?:all )?cookies|cookie policy|privacy policy|terms of service|all rights reserved)\b",
        " ",
        raw,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_chars] if cleaned else None


def normalize_offer_summary(offer_summary: str | None) -> str:
    """Ignore saved offers that ask the copywriter to propose a video or walkthrough."""
    candidate = (offer_summary or "").strip()
    if not candidate or _UNWANTED_MEDIA_RE.search(candidate):
        return DEFAULT_OFFER_SUMMARY
    return candidate


def build_copy_context(
    lead: Lead,
    *,
    primary_email: str | None = None,
    offer_summary: str | None = None,
) -> CopyContext:
    """Build rich, strictly verified business & website inputs from DB records."""
    from app.services.owner_finder import extract_decision_maker_name

    cfg = get_settings()
    niche = get_niche_preset(lead.niche_key)
    niche_label = niche.label if niche else lead.niche_key.replace("_", " ").title()
    audit = lead.audit
    raw_reasons = list(audit.reasons_json) if (audit and audit.reasons_json) else []
    if lead.website_url and not bool(audit and audit.redirects_to_social):
        reasons = [
            r
            for r in raw_reasons
            if not any(
                stale in (r or "").lower()
                for stale in (
                    "no website listed",
                    "no official standalone website",
                    "only uses a social/link-in-bio",
                    "redirects straight to a social",
                )
            )
        ]
    else:
        reasons = raw_reasons
    if lead.website_url and ".business.site" in lead.website_url.lower():
        note = "Listed link uses Google's discontinued .business.site service, which now leads to a dead 404 page"
        if not any("business.site" in r.lower() for r in reasons):
            reasons.insert(0, note)

    ps_score = audit.mobile_pagespeed_score if audit else None
    meta = lead.metadata_json or {}
    specialty = infer_business_specialty(lead, niche_label)
    excerpt = _clean_page_excerpt(audit.raw_excerpt if audit else None)

    dm_name = meta.get("decision_maker_name")
    if not dm_name:
        emails = [primary_email] if primary_email else [c.email for c in (lead.contacts or []) if c.is_primary]
        dm_name = extract_decision_maker_name(
            lead.business_name,
            emails=[e for e in emails if e],
            text_blobs=[lead.brand_summary, excerpt],
        )

    effective_offer = normalize_offer_summary(offer_summary)
    pain_signals = [str(p).strip() for p in (meta.get("review_pain_signals") or []) if str(p).strip()]
    for pain in pain_signals[:2]:
        if pain not in reasons:
            reasons.append(pain)

    from app.services.research_intelligence import detect_communication_language

    social_text = " ".join(
        str(meta.get(k) or "") for k in ("social_bio", "social_description", "instagram_bio")
    ).strip()
    listing_text = " ".join(
        [lead.business_name or "", lead.brand_summary or "", " ".join(str(s) for s in (meta.get("services_found") or []))]
    ).strip()
    lang_info = detect_communication_language(
        country_code=lead.country_code,
        city=lead.city or "",
        html_lang=(audit.detected_language if audit else None),
        page_text=excerpt or "",
        social_text=social_text,
        listing_text=listing_text,
    )

    from app.services.portfolio_matcher import format_portfolio_proof_plain, match_portfolio_project

    is_app_pitch = (lead.opportunity_type or "").upper() == "MOBILE_APP_OPPORTUNITY"
    matched_proj = match_portfolio_project(
        niche_key=lead.niche_key,
        business_name=lead.business_name,
        specialty=specialty,
        is_mobile_app_pitch=is_app_pitch,
    )

    return CopyContext(
        business_name=lead.business_name,
        niche_label=niche_label,
        city=lead.city,
        country_code=lead.country_code,
        need_score=int(lead.need_score or 0),
        audit_reasons=reasons,
        website_url=lead.website_url,
        mobile_pagespeed_score=ps_score,
        brand_summary=lead.brand_summary,
        sender_name=cfg.sender_name,
        sender_title=cfg.sender_title,
        sender_portfolio_url=cfg.sender_portfolio_url,
        inferred_specialty=specialty,
        website_excerpt=excerpt,
        website_status=(audit.website_status if audit else meta.get("website_status")),
        social_url=lead.social_url,
        detected_tech=audit.detected_tech if audit else None,
        copyright_year=audit.copyright_year if audit else None,
        has_booking_cta=audit.has_booking_cta if audit else None,
        has_contact_form=audit.has_contact_form if audit else None,
        google_rating=meta.get("google_rating"),
        google_review_count=meta.get("google_review_count"),
        address=lead.address,
        opening_hours=str(meta.get("opening_hours")) if meta.get("opening_hours") else None,
        has_phone=bool(lead.phone),
        final_url=audit.final_url if audit else None,
        decision_maker_name=str(dm_name) if dm_name else None,
        matching_project_proof=format_portfolio_proof_plain(matched_proj),
        matching_project_url=matched_proj.url if matched_proj else None,
        matching_project_name=matched_proj.name if matched_proj else None,
        offer_summary=effective_offer,
        language_code=str(lang_info["code"]),
        language_name=str(lang_info["name"]),
    )


def _get_primary_valid_contact(db: Session, lead_id: int) -> Contact | None:
    return db.execute(
        select(Contact)
        .where(
            Contact.lead_id == lead_id,
            Contact.is_primary.is_(True),
            Contact.verification_status.in_(("valid", "unverified")),
        )
        .order_by(Contact.rank_score.desc())
        .limit(1)
    ).scalar_one_or_none()


async def generate_drafts_for_lead(
    db: Session,
    lead: Lead,
    *,
    copywriter: CopywriterAdapter | None = None,
    regenerate: bool = False,
) -> tuple[Sequence | None, str, int, bool]:
    """Create or regenerate a 3-step outreach sequence for a single lead.

    Returns (sequence, outcome['created'|'regenerated'|'skipped_existing'|'no_email'], lint_warning_count, used_fallback).
    """
    existing_seq = db.execute(
        select(Sequence).where(Sequence.lead_id == lead.id)
    ).scalar_one_or_none()
    if existing_seq is not None and not regenerate:
        return existing_seq, "skipped_existing", 0, False
    if existing_seq is not None and existing_seq.state in ("active", "completed", "replied", "stopped"):
        return existing_seq, "skipped_existing", 0, False

    primary = _get_primary_valid_contact(db, lead.id)
    if primary is None:
        return None, "no_email", 0, False
    from app.services.normalization import detect_email_typo_reason

    typo_reason = detect_email_typo_reason(primary.email)
    if typo_reason:
        logger.warning("Skipping draft for lead %s (%s): %s", lead.id, primary.email, typo_reason)
        return None, "no_email", 0, False

    campaign = db.get(Campaign, lead.campaign_id)
    if campaign is None:
        return None, "no_email", 0, False

    # ZERO-COST ACCURACY GATE: before drafting a "no website" email for any lead,
    # double-check via free Search API (Yep -> Brave -> DDGS) + live audit so we NEVER
    # pitch "you don't have a website" to a business that secretly has a working site!
    cfg = get_settings()
    meta_now = dict(lead.metadata_json or {})
    if (
        not lead.website_url
        and not meta_now.get("website_double_checked")
        and cfg.app_env != "test"
    ):
        try:
            from app.adapters.search_api import SearchAPIAdapter
            from app.services.scanner import audit_lead_website, persist_lead_audit

            search = SearchAPIAdapter()
            found_site, found_root = await search.find_business_website(
                lead.business_name, lead.city, country_code=lead.country_code
            )
            if found_site and found_root:
                lead.website_url = found_site
                lead.root_domain = found_root
                ares = await audit_lead_website(lead, use_pagespeed=False)
                if ares.website_status == "IDENTITY_MISMATCH":
                    lead.website_url = None
                    lead.root_domain = None
                    meta_now["website_double_checked"] = True
                    meta_now["website_verified_at"] = datetime.now(timezone.utc).isoformat()
                    lead.metadata_json = meta_now
                else:
                    persist_lead_audit(db, lead, ares)
                    if ares.need_bucket == "skip" or ares.website_status in (
                        "BOT_PROTECTED",
                        "ACCESS_RESTRICTED",
                        "CONNECTION_TIMEOUT",
                        "TEMPORARILY_UNAVAILABLE",
                    ):
                        lead.status = "skipped"
                        lead.need_bucket = "skip"
                        db.commit()
                        return None, "skipped_existing", 0, False
            else:
                meta_now["website_double_checked"] = True
                meta_now["website_verified_at"] = datetime.now(timezone.utc).isoformat()
                lead.metadata_json = meta_now
        except Exception as exc:
            logger.debug("Pre-draft free website verification skipped for lead %s: %s", lead.id, exc)

    from app.services.scheduler import get_runtime_setting

    offer_note = str(get_runtime_setting(db, "offer_summary", "") or "").strip() or None
    writer = copywriter or get_copywriter()
    ctx = build_copy_context(lead, primary_email=primary.email, offer_summary=offer_note)
    drafts = await writer.generate_sequence(ctx)
    fallback_reason = getattr(writer, "last_fallback_reason", None)
    used_fallback = bool(fallback_reason)
    if fallback_reason:
        logger.warning(
            "Copywriter '%s' used template fallback for lead %s: %s",
            writer.name,
            lead.id,
            fallback_reason,
        )
    brief = getattr(writer, "last_brief", None) or build_factual_brief(ctx)

    # Auto-ensure Step 1 includes a clean localized opt-out line if the LLM omitted or varied it
    localized_opt_out = get_opt_out_line(ctx.language_code)
    for d in drafts:
        if d.step == 1:
            chk1 = lint_draft(d.step, d.subject, d.body, language_code=ctx.language_code)
            if "Step 1 should include a polite opt-out line" in chk1.issues:
                d.body = f"{d.body.rstrip()}\n\n{localized_opt_out}"

    # Validate every draft through our strict linter; if an LLM draft fails lint,
    # fall back cleanly to our deterministic grounded template so bad copy never ships.
    lint_results = [lint_draft(d.step, d.subject, d.body, language_code=ctx.language_code) for d in drafts]
    lint_warnings = sum(1 for r in lint_results if not r.passed)
    if lint_warnings > 0 and writer.name != "template":
        logger.warning(
            "Copywriter '%s' drafts for lead %s failed lint; using safe template fallback.",
            writer.name,
            lead.id,
        )
        drafts = await TemplateCopywriter().generate_sequence(ctx)
        lint_results = [lint_draft(d.step, d.subject, d.body, language_code=ctx.language_code) for d in drafts]
        lint_warnings = sum(1 for r in lint_results if not r.passed)
        used_fallback = True
        if not brief:
            brief = build_factual_brief(ctx)

    grounding_issues = _draft_sequence_issues(drafts, ctx)
    if grounding_issues and writer.name != "template":
        logger.warning(
            "Copywriter '%s' drafts for lead %s failed grounding checks; using safe template fallback: %s",
            writer.name,
            lead.id,
            "; ".join(grounding_issues[:3]),
        )
        drafts = await TemplateCopywriter().generate_sequence(ctx)
        used_fallback = True
        grounding_issues = _draft_sequence_issues(drafts, ctx)
    if grounding_issues:
        raise ValueError(
            f"Generated outreach failed evidence checks for lead {lead.id}: "
            + "; ".join(grounding_issues[:3])
        )

    lead.metadata_json = {**(lead.metadata_json or {}), "outreach_brief": brief}

    review_mode = bool(campaign.review_mode)
    seq_state = "draft" if review_mode else "approved"
    msg_status = "draft" if review_mode else "approved"

    if existing_seq is not None:
        # Remove old draft/approved/discarded outbound messages and replace cleanly.
        for msg in list(existing_seq.messages):
            if msg.direction == "out" and msg.status in ("draft", "approved", "discarded"):
                db.delete(msg)
        db.flush()
        seq = existing_seq
        seq.contact_id = primary.id
        seq.current_step = 1
        seq.state = seq_state
        seq.stop_reason = None
        outcome = "regenerated"
    else:
        seq = Sequence(
            lead_id=lead.id,
            campaign_id=campaign.id,
            contact_id=primary.id,
            current_step=1,
            max_steps=3,
            state=seq_state,
        )
        db.add(seq)
        db.flush()
        outcome = "created"

    from app.services.outreach_quality import score_outreach_message

    prior_msgs = [
        (ps or "", pb or "")
        for ps, pb in db.execute(
            select(Message.subject, Message.body)
            .where(
                Message.direction == "out",
                Message.step == 1,
                Message.lead_id != lead.id,
                Message.status.in_(("draft", "approved", "sent")),
            )
            .order_by(Message.id.desc())
            .limit(40)
        ).all()
    ]
    audit = lead.audit
    lang_code = (
        (audit.detected_language if audit else None)
        or lead.preferred_language
        or "en"
    )
    opp_type = (audit.opportunity_type if audit else None) or lead.opportunity_type
    verified_id = (lead.identity_status or "UNVERIFIED") not in ("IDENTITY_MISMATCH", "REJECTED")

    for draft in drafts:
        q_rep = score_outreach_message(
            channel="email",
            step=draft.step,
            subject=draft.subject,
            body=draft.body,
            business_name=lead.business_name,
            city=lead.city,
            website_excerpt=(audit.raw_excerpt if audit else None),
            has_verified_identity=verified_id,
            has_evidence_for_defect=True,
            opportunity_type=opp_type,
            language_code=lang_code,
            expected_language=lang_code,
            prior_messages=prior_msgs if draft.step == 1 else [],
        )
        db.add(
            Message(
                sequence_id=seq.id,
                lead_id=lead.id,
                contact_id=primary.id,
                direction="out",
                channel="email",
                language_code=lang_code,
                quality_score=q_rep.total_score,
                originality_score=q_rep.originality.get("originality_score", 100),
                quality_report_json=q_rep.to_dict(),
                step=draft.step,
                subject=draft.subject,
                body=draft.body,
                status=msg_status,
                dry_run=get_settings().dry_run,
            )
        )

    if not review_mode:
        lead.status = "queued"
    return seq, outcome, lint_warnings, used_fallback


async def generate_drafts_for_campaign(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 30,
    regenerate: bool = False,
    copywriter: CopywriterAdapter | None = None,
    progress_cb: Any | None = None,
) -> DraftGenerationSummary:
    """Generate 3-step grounded outreach drafts for qualified/warm leads with emails."""
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")

    writer = copywriter or get_copywriter()
    has_seq_subq = select(Sequence.lead_id)
    unverified_timeout_sites = select(WebsiteAudit.lead_id).where(
        WebsiteAudit.website_status.in_(
            ("CONNECTION_TIMEOUT", "TEMPORARILY_UNAVAILABLE", "BOT_PROTECTED", "ACCESS_RESTRICTED")
        )
    )
    stmt = (
        select(Lead)
        .where(
            Lead.campaign_id == campaign_id,
            Lead.status.in_(("qualified", "warm", "queued")),
            Lead.call_dm_only.is_(False),
            Lead.id.notin_(unverified_timeout_sites),
        )
        .order_by(
            Lead.id.in_(has_seq_subq).asc(),
            Lead.need_score.desc().nulls_last(),
            Lead.id.asc(),
        )
        .limit(limit)
    )
    leads = db.execute(stmt).scalars().all()

    summary = DraftGenerationSummary(campaign_id=campaign_id, provider=writer.name)
    total = len(leads)
    for idx, lead in enumerate(leads, start=1):
        if progress_cb is not None:
            progress_cb(idx, total, lead.business_name)
        _seq, outcome, warnings, used_fallback = await generate_drafts_for_lead(
            db, lead, copywriter=writer, regenerate=regenerate
        )
        if outcome == "created":
            summary.sequences_created += 1
        elif outcome == "regenerated":
            summary.sequences_regenerated += 1
        elif outcome == "skipped_existing":
            summary.skipped_existing += 1
        elif outcome == "no_email":
            summary.skipped_no_primary_email += 1
        summary.lint_warnings += warnings
        if used_fallback:
            summary.fallback_used += 1

    db.commit()
    return summary


def update_draft_message(
    db: Session,
    message_id: int,
    *,
    subject: str | None = None,
    body: str | None = None,
) -> tuple[Message, LintResult]:
    """Edit a draft/approved outbound email and re-run linter validation."""
    msg = db.get(Message, message_id)
    if msg is None:
        raise ValueError(f"Message {message_id} not found.")
    if msg.direction != "out" or msg.status not in ("draft", "approved"):
        raise PermissionError("Only unsent draft or approved messages can be edited.")

    if subject is not None:
        msg.subject = subject.strip()
    if body is not None:
        msg.body = body.strip()

    result = lint_draft(msg.step, msg.subject, msg.body)
    db.commit()
    db.refresh(msg)
    return msg, result


def approve_sequence(db: Session, sequence_id: int) -> Sequence:
    """Approve a drafted sequence for timezone-aware sending (requires lint pass)."""
    seq = db.get(Sequence, sequence_id)
    if seq is None:
        raise ValueError(f"Sequence {sequence_id} not found.")
    if seq.state not in ("draft", "approved"):
        raise PermissionError(f"Cannot approve sequence in state '{seq.state}'.")

    # Real-time email typo & bounce pre-check before letting any email into the approved queue
    from app.services.normalization import detect_email_typo_reason

    contact = db.get(Contact, seq.contact_id) if seq.contact_id else None
    if contact is not None:
        if (contact.verification_status or "").lower() == "bounced":
            raise ValueError(f"Cannot approve: recipient '{contact.email}' previously hard-bounced.")
        typo_err = detect_email_typo_reason(contact.email)
        if typo_err:
            raise ValueError(f"Cannot approve: email typo guard blocked '{contact.email}' — {typo_err}.")

    outbound = [m for m in seq.messages if m.direction == "out" and m.status in ("draft", "approved")]
    if not outbound:
        raise ValueError("Sequence has no outbound draft messages to approve.")

    for msg in outbound:
        check = lint_draft(msg.step, msg.subject, msg.body)
        if not check.passed and msg.step == 1 and check.issues == ["Step 1 should include a polite opt-out line"]:
            msg.body = f"{msg.body.rstrip()}\n\n{OPT_OUT_LINE}"
            check = lint_draft(msg.step, msg.subject, msg.body)
        if not check.passed:
            raise ValueError(
                f"Step {msg.step} failed safety lint: {'; '.join(check.issues)}"
            )
        q_rep = msg.quality_report_json or {}
        if q_rep.get("hard_blocked"):
            raise ValueError(
                f"Step {msg.step} blocked by quality/originality guard: {'; '.join((q_rep.get('issues') or [])[:3])}"
            )

    for msg in outbound:
        msg.status = "approved"
    seq.state = "approved"
    seq.next_send_at = seq.next_send_at or datetime.now(timezone.utc)
    if seq.lead.status in ("new", "qualified", "warm"):
        seq.lead.status = "queued"
    db.commit()
    db.refresh(seq)
    return seq


def discard_sequence(db: Session, sequence_id: int, *, reason: str = "manual_discard") -> Sequence:
    """Discard a drafted sequence so it will never be sent."""
    seq = db.get(Sequence, sequence_id)
    if seq is None:
        raise ValueError(f"Sequence {sequence_id} not found.")
    if seq.state in ("completed", "replied"):
        raise PermissionError(f"Cannot discard sequence in state '{seq.state}'.")

    for msg in seq.messages:
        if msg.direction == "out" and msg.status in ("draft", "approved"):
            msg.status = "discarded"
    seq.state = "stopped"
    seq.stop_reason = reason
    seq.next_send_at = None
    db.commit()
    db.refresh(seq)
    return seq
