"""Business-Context-First Opportunity Mapping & Deterministic Commercial Relevance Scoring.

Intermediate reasoning stage between verified lead research and outreach strategy selection.
Core rules:
  1. Understand what the business does, what differentiates it, and what customers need first.
  2. Strictly separate technical findings from commercially meaningful opportunities.
  3. Weak technical signals (missing metadata, missing schema, old footer year alone)
     MUST NOT automatically dominate or justify cold outreach.
  4. Never invent customer demographics, services, or website problems.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.models import Lead

# Minimum commercial relevance required before an opportunity merits cold outreach
MIN_OUTREACH_COMMERCIAL_SCORE = 55

_UNCERTAIN_SITE_STATUSES = {
    "BOT_PROTECTED",
    "ACCESS_RESTRICTED",
    "CONNECTION_TIMEOUT",
    "TEMPORARILY_UNAVAILABLE",
    "UNKNOWN",
    "DISCOVERY_INCONCLUSIVE",
    "NEEDS_MANUAL_REVIEW",
}

# Verified specialty / differentiator cues extracted ONLY from actual lead text
_SPECIALTY_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bcancer recovery\b|\boncology\b|\bpost[- ]cancer\b", "cancer recovery and oncology-focused movement"),
    (r"\bpost[- ]?op(?:erative)?\b|\brehab(?:ilitation)?\b|\binjury recovery\b", "rehabilitation and recovery-focused care"),
    (r"\bprenatal\b|\bpostnatal\b|\bmaternity\b", "prenatal and postnatal programs"),
    (r"\bceramic coating\b|\bpaint correction\b|\bppf\b|\bpaint protection\b", "ceramic coating and paint correction packages"),
    (r"\bbridal\b|\bwedding\b", "bridal and event bookings"),
    (r"\bluxury\b|\bbespoke\b|\bcustom\b", "bespoke, tailored client work"),
    (r"\bemergency\b|\b24\s*/\s*7\b|\bsame[- ]day\b", "urgent/same-day service calls"),
    (r"\binvisalign\b|\bimplants?\b|\bcosmetic dentistry\b|\bveneers?\b|\b(?:teeth )?whitening\b", "high-value cosmetic or restorative treatments"),
    (r"\bsports physio\b|\bosteopath\b|\bdry needling\b", "specialist physiotherapy and recovery treatments"),
    (r"\breformer pilates\b|\bclinical pilates\b", "clinical/reformer Pilates classes"),
)

# Contextual industry journeys (framing ONLY — grounded with actual lead data!)
_INDUSTRY_JOURNEYS: dict[str, dict[str, Any]] = {
    "real_estate": {
        "customer_goal": "explore properties, judge neighborhood fit, and enquire about viewings",
        "info_needed": ("listings", "areas covered", "direct viewing contact"),
        "key_action": "enquiring about a property or valuation",
        "appointment_driven": False,
        "mobile_critical": True,
    },
    "physiotherapy": {
        "customer_goal": "understand conditions treated, practitioner expertise, and how to book an assessment",
        "info_needed": ("conditions treated", "practitioner background", "session booking"),
        "key_action": "booking an initial assessment",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "pilates": {
        "customer_goal": "check program suitability, class options, and how to join safely",
        "info_needed": ("class suitability", "program details", "first-session enquiry"),
        "key_action": "enquiring about the right class or program",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "gym_fitness": {
        "customer_goal": "see training options, schedule suitability, and how to start a first session",
        "info_needed": ("programs and levels", "schedule", "trial or enquiry path"),
        "key_action": "booking an intro session or trial",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "dentist": {
        "customer_goal": "check available treatments, trust the clinicians, and book an appointment easily",
        "info_needed": ("treatments", "practitioner credentials", "appointment booking"),
        "key_action": "booking a dental appointment",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "clinic": {
        "customer_goal": "understand services offered, specialist expertise, and how to arrange a visit",
        "info_needed": ("services", "team expertise", "booking or enquiry path"),
        "key_action": "booking a consultation",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "salon_spa": {
        "customer_goal": "browse treatments, check pricing, and book a slot without back-and-forth",
        "info_needed": ("treatments", "pricing", "booking option"),
        "key_action": "booking a treatment",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "med_spa": {
        "customer_goal": "understand aesthetic treatments, feel confident in safety, and book a consultation",
        "info_needed": ("treatment explanations", "pricing or consultation info", "booking button"),
        "key_action": "booking a consultation",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "auto_detailing": {
        "customer_goal": "compare detailing packages, see what's included and priced, and book a drop-off",
        "info_needed": ("service packages", "pricing clarity", "booking process"),
        "key_action": "booking a detailing package",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "interior_design": {
        "customer_goal": "view finished projects, understand the studio's style/process, and enquire about a project",
        "info_needed": ("project gallery", "design approach", "project enquiry path"),
        "key_action": "sending a project enquiry",
        "appointment_driven": False,
        "mobile_critical": True,
    },
    "roofer_contractor": {
        "customer_goal": "verify past work, confirm service area, and request a straightforward quote",
        "info_needed": ("services covered", "past work proof", "quote request path"),
        "key_action": "requesting a quote",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "plumber": {
        "customer_goal": "confirm services and local coverage and call or request help quickly",
        "info_needed": ("services", "coverage area", "direct call/request option"),
        "key_action": "calling or requesting a visit",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "hvac": {
        "customer_goal": "confirm heating/cooling services and request an estimate easily",
        "info_needed": ("services", "response area", "quote or call option"),
        "key_action": "requesting a quote or service call",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "boutique_hotel": {
        "customer_goal": "preview rooms and location and book directly",
        "info_needed": ("rooms", "photos", "direct booking"),
        "key_action": "booking a stay",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "restaurant": {
        "customer_goal": "check the menu, hours, and book a table on a phone",
        "info_needed": ("menu", "opening hours", "reservation/location"),
        "key_action": "reserving a table or visiting",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "wedding_events": {
        "customer_goal": "see past events/menus, understand packages, and check date availability",
        "info_needed": ("past event photos", "package options", "date availability enquiry"),
        "key_action": "checking date availability",
        "appointment_driven": True,
        "mobile_critical": True,
    },
    "photography_studio": {
        "customer_goal": "browse portfolio style, understand session packages, and enquire about dates",
        "info_needed": ("portfolio gallery", "session details", "booking enquiry"),
        "key_action": "booking a session",
        "appointment_driven": True,
        "mobile_critical": True,
    },
}

_DEFAULT_JOURNEY: dict[str, Any] = {
    "customer_goal": "quickly understand what is offered and how to get in touch",
    "info_needed": ("core services", "trust details", "contact option"),
    "key_action": "sending an enquiry",
    "appointment_driven": True,
    "mobile_critical": True,
}


@dataclass
class BusinessContextProfile:
    """Verified business-context profile built before selecting any outreach strategy."""

    industry_key: str
    what_they_do: str
    primary_offerings: list[str]
    differentiator: str | None
    target_customers: str
    customer_goal: str
    info_needed_before_contact: list[str]
    key_site_action: str
    website_support_assessment: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MappedOpportunity:
    """Separates technical detection from commercial meaning and outreach worthiness."""

    category: str  # customer_discovery | service_presentation | customer_journey | trust_credibility | mobile_experience | conversion_opportunities | technical_discoverability
    mapped_strategy: str  # Maps cleanly to the 6 existing strategies (+ BOOKING_PLATFORM / ONLINE_PRESENCE)
    title: str
    technical_evidence: str
    why_it_matters: str
    evidence_strength: int  # 0-100
    business_relevance: int  # 0-100
    customer_impact: int  # 0-100
    conversion_relevance: int  # 0-100
    service_alignment: int  # 0-100
    practical_potential: int  # 0-100
    commercial_relevance_score: int  # weighted sum 0-100
    worth_cold_outreach: bool
    deprioritized_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(val: float | int) -> int:
    return max(0, min(100, round(val)))


def _resolve_industry_key(lead: Lead, evidence_blob: str) -> str:
    low = evidence_blob.lower()
    if "pilates" in low:
        return "pilates"
    if "physio" in low or "physiotherapy" in low or "osteopath" in low:
        return "physiotherapy"
    if "detailing" in low or "ceramic coating" in low or "paint correction" in low:
        return "auto_detailing"
    nk = (lead.niche_key or "").strip().lower()
    if nk in _INDUSTRY_JOURNEYS:
        return nk
    return "default"


def _extract_verified_differentiator(evidence_blob: str) -> str | None:
    for pattern, label in _SPECIALTY_PATTERNS:
        if re.search(pattern, evidence_blob, re.IGNORECASE):
            return label
    return None


def _compute_commercial_score(
    *,
    business_relevance: int,
    customer_impact: int,
    conversion_relevance: int,
    evidence_strength: int,
    service_alignment: int,
    practical_potential: int,
) -> int:
    return _clamp(
        0.25 * business_relevance
        + 0.25 * customer_impact
        + 0.20 * conversion_relevance
        + 0.15 * evidence_strength
        + 0.10 * service_alignment
        + 0.05 * practical_potential
    )


def map_business_opportunities(
    lead: Lead,
    *,
    what_they_do: str,
    target_customers: str,
    services: list[str],
    booking_platform: str | None,
) -> tuple[BusinessContextProfile, list[MappedOpportunity], MappedOpportunity | None]:
    """Build BusinessContextProfile + ranked MappedOpportunity list from verified DB data only."""
    meta = lead.metadata_json or {}
    audit = lead.audit
    evidence_blob = " ".join(
        str(x or "")
        for x in (
            lead.business_name,
            lead.brand_summary,
            " ".join(services),
            audit.raw_excerpt[:1800] if (audit and audit.raw_excerpt) else "",
            lead.niche_key,
        )
    )
    industry_key = _resolve_industry_key(lead, evidence_blob)
    journey = _INDUSTRY_JOURNEYS.get(industry_key, _DEFAULT_JOURNEY)
    differentiator = _extract_verified_differentiator(evidence_blob)

    ws = ((audit.website_status if audit else None) or meta.get("website_status") or "").upper()
    if not ws:
        ws = "NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN"
    opp_type = ((audit.opportunity_type if audit else None) or meta.get("opportunity_type") or lead.opportunity_type or "").upper()

    # Assess whether current site supports customer goal (strictly evidence-based)
    if not lead.website_url:
        support_msg = f"No standalone website found to support {journey['key_action']}."
    elif ws in _UNCERTAIN_SITE_STATUSES:
        support_msg = f"Automated review was inconclusive ({ws.replace('_', ' ').lower()}); cannot confirm website gaps."
    elif ws in ("CONFIRMED_OFFLINE", "DNS_FAILURE", "SSL_OR_TLS_ERROR"):
        support_msg = f"Site access/security issue ({ws.replace('_', ' ').lower()}) prevents visitors from reaching service information."
    elif audit and audit.has_mobile_viewport is False:
        support_msg = f"Website works on desktop but lacks proper mobile layout for {journey['key_action']} on phones."
    elif audit and audit.has_contact_form is False and audit.has_booking_cta is False:
        support_msg = f"Website loads, though no clear enquiry or booking path was detected for {journey['key_action']}."
    else:
        support_msg = "Website loads normally over HTTPS without obvious functional blockers."

    context = BusinessContextProfile(
        industry_key=industry_key,
        what_they_do=differentiator or what_they_do,
        primary_offerings=services[:3],
        differentiator=differentiator,
        target_customers=target_customers,
        customer_goal=str(journey["customer_goal"]),
        info_needed_before_contact=list(journey["info_needed"]),
        key_site_action=str(journey["key_action"]),
        website_support_assessment=support_msg,
    )

    opportunities: list[MappedOpportunity] = []

    # Do not manufacture opportunities on uncertain/bot-protected sites!
    if lead.website_url and ws in _UNCERTAIN_SITE_STATUSES:
        return context, opportunities, None

    # 1. Newly registered business / Linktree-only / Booking platform / No standalone website
    soc_low = f"{lead.social_url or ''} {lead.website_url or ''}".lower()
    is_bio_link_only = (not lead.website_url) and any(
        b in soc_low for b in ("linktr.ee", "beacons.ai", "bio.site", "carrd.co")
    )
    if meta.get("newly_registered") and not lead.website_url:
        ev_str = 90 if meta.get("website_double_checked") else 74
        sc = _compute_commercial_score(
            business_relevance=94, customer_impact=88, conversion_relevance=88,
            evidence_strength=ev_str, service_alignment=92, practical_potential=92,
        )
        inc_note = f" (incorporated {meta.get('incorporation_date')})" if meta.get("incorporation_date") else ""
        opportunities.append(MappedOpportunity(
            category="customer_discovery",
            mapped_strategy="ONLINE_PRESENCE",
            title=f"First dedicated website for newly registered business{inc_note}",
            technical_evidence=f"Newly registered in {meta.get('registry_source') or lead.country_code}; verified no standalone website yet.",
            why_it_matters=f"Gives first customers a credible home to understand {context.what_they_do} and complete {context.key_site_action} right from launch.",
            evidence_strength=ev_str, business_relevance=94, customer_impact=88,
            conversion_relevance=88, service_alignment=92, practical_potential=92,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))
    elif is_bio_link_only:
        sc = _compute_commercial_score(
            business_relevance=90, customer_impact=86, conversion_relevance=88,
            evidence_strength=88, service_alignment=90, practical_potential=90,
        )
        opportunities.append(MappedOpportunity(
            category="customer_discovery",
            mapped_strategy="ONLINE_PRESENCE",
            title="Dedicated branded website replacing bio-link hub",
            technical_evidence="Business directs traffic to a Linktree/Beacons bio page without a standalone domain.",
            why_it_matters=f"Converts social and paid-ad clicks better by showcasing {context.what_they_do}, pricing, and trust proof in one branded place.",
            evidence_strength=88, business_relevance=90, customer_impact=86,
            conversion_relevance=88, service_alignment=90, practical_potential=90,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))
    elif booking_platform and (not lead.website_url or opp_type == "NO_WEBSITE"):
        sc = _compute_commercial_score(
            business_relevance=90, customer_impact=85, conversion_relevance=88,
            evidence_strength=90, service_alignment=85, practical_potential=88,
        )
        opportunities.append(MappedOpportunity(
            category="customer_discovery",
            mapped_strategy="BOOKING_PLATFORM_INDEPENDENT_SITE",
            title=f"Independent branded home alongside {booking_platform}",
            technical_evidence=f"Booking profile hosted on {booking_platform} without standalone domain.",
            why_it_matters=f"Gives visitors one branded place to inspect {context.what_they_do}, pricing, and trust details before clicking straight to {booking_platform}.",
            evidence_strength=90, business_relevance=90, customer_impact=85,
            conversion_relevance=88, service_alignment=85, practical_potential=88,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))
    elif not lead.website_url:
        ev_str = 88 if (meta.get("website_double_checked") or meta.get("website_verified_at")) else 62
        sc = _compute_commercial_score(
            business_relevance=88, customer_impact=84, conversion_relevance=82,
            evidence_strength=ev_str, service_alignment=86, practical_potential=85,
        )
        opportunities.append(MappedOpportunity(
            category="customer_discovery",
            mapped_strategy="ONLINE_PRESENCE",
            title="Dedicated website for service discovery and enquiries",
            technical_evidence="No standalone website located for this business.",
            why_it_matters=f"Makes it straightforward for prospective clients to understand {context.what_they_do} and complete {context.key_site_action} in one place.",
            evidence_strength=ev_str, business_relevance=88, customer_impact=84,
            conversion_relevance=82, service_alignment=86, practical_potential=85,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))

    # 2. Genuine critical technical failure (offline / DNS / SSL / plain HTTP)
    if ws in ("CONFIRMED_OFFLINE", "DNS_FAILURE", "SSL_OR_TLS_ERROR"):
        sc = _compute_commercial_score(
            business_relevance=95, customer_impact=94, conversion_relevance=92,
            evidence_strength=90, service_alignment=82, practical_potential=90,
        )
        opportunities.append(MappedOpportunity(
            category="technical_discoverability",
            mapped_strategy="SPECIFIC_TECHNICAL_IMPROVEMENT",
            title="Website availability / security warning affecting visitor access",
            technical_evidence=f"Verified website status: {ws.replace('_', ' ').lower()}.",
            why_it_matters="Visitors clicking the listed link may be blocked from seeing services or trusting the page enough to enquire.",
            evidence_strength=90, business_relevance=95, customer_impact=94,
            conversion_relevance=92, service_alignment=82, practical_potential=90,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))
    elif audit and ws in ("WORKING", "WORKING_WITH_REDIRECT") and audit.has_https is False:
        sc = _compute_commercial_score(
            business_relevance=80, customer_impact=76, conversion_relevance=72,
            evidence_strength=92, service_alignment=75, practical_potential=85,
        )
        opportunities.append(MappedOpportunity(
            category="trust_credibility",
            mapped_strategy="SPECIFIC_TECHNICAL_IMPROVEMENT",
            title="Plain HTTP connection displays browser trust warning",
            technical_evidence="Verified site loads over HTTP rather than HTTPS.",
            why_it_matters="Modern browsers flag HTTP sites as Not Secure, which undermines trust before visitors enquire.",
            evidence_strength=92, business_relevance=80, customer_impact=76,
            conversion_relevance=72, service_alignment=75, practical_potential=85,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))

    # 3. Mobile usability gap (high commercial relevance for browsing/service niches)
    if audit and ws in ("WORKING", "WORKING_WITH_REDIRECT") and audit.has_mobile_viewport is False:
        cust_imp = 90 if journey["mobile_critical"] else 70
        sc = _compute_commercial_score(
            business_relevance=86, customer_impact=cust_imp, conversion_relevance=82,
            evidence_strength=90, service_alignment=86, practical_potential=86,
        )
        opportunities.append(MappedOpportunity(
            category="mobile_experience",
            mapped_strategy="MOBILE_EXPERIENCE",
            title="Mobile layout friction while browsing services",
            technical_evidence="Homepage lacks mobile viewport configuration.",
            why_it_matters=f"Most prospects check {context.what_they_do} on phones first — making browsing and {context.key_site_action} effortless on small screens matters directly.",
            evidence_strength=90, business_relevance=86, customer_impact=cust_imp,
            conversion_relevance=82, service_alignment=86, practical_potential=86,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))

    # 4. Conversion / booking / enquiry journey gap (critical for appointment-driven industries)
    if audit and ws in ("WORKING", "WORKING_WITH_REDIRECT") and audit.has_contact_form is False and audit.has_booking_cta is False:
        conv_rel = 92 if journey["appointment_driven"] else 78
        sc = _compute_commercial_score(
            business_relevance=88, customer_impact=84, conversion_relevance=conv_rel,
            evidence_strength=84, service_alignment=86, practical_potential=88,
        )
        opportunities.append(MappedOpportunity(
            category="conversion_opportunities",
            mapped_strategy="CONVERSION_IMPROVEMENT",
            title=f"Unclear path to {context.key_site_action}",
            technical_evidence="No obvious contact form or booking CTA detected on homepage.",
            why_it_matters=f"Interested visitors evaluating {context.what_they_do} need an obvious next step for {context.key_site_action}.",
            evidence_strength=84, business_relevance=88, customer_impact=84,
            conversion_relevance=conv_rel, service_alignment=86, practical_potential=88,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))

    # 5. Specialized service / package presentation opportunity (ONLY when verified differentiator, multi-service gap, or basic site structure!)
    if audit and ws in ("WORKING", "WORKING_WITH_REDIRECT") and (
        differentiator
        or (len(services) >= 2 and (audit.has_booking_cta is False or opp_type == "BASIC_WEBSITE"))
        or (industry_key == "auto_detailing" and meta.get("unclear_packages"))
        or opp_type == "BASIC_WEBSITE"
    ):
        missing_meta = sum(1 for f in (audit.has_title, audit.has_meta_description, audit.has_h1) if f is False)
        if missing_meta >= 1 or opp_type == "BASIC_WEBSITE" or meta.get("unclear_packages") or (audit.has_booking_cta is False):
            sc = _compute_commercial_score(
                business_relevance=88 if (differentiator or meta.get("unclear_packages")) else 78,
                customer_impact=82 if (differentiator or meta.get("unclear_packages")) else 74,
                conversion_relevance=76 if (differentiator or meta.get("unclear_packages")) else 70,
                evidence_strength=78,
                service_alignment=90 if (differentiator or meta.get("unclear_packages")) else 78,
                practical_potential=82,
            )
            if meta.get("unclear_packages"):
                label_focus = f"{differentiator}" if (differentiator and "package" in differentiator) else (
                    f"packages for {differentiator}" if differentiator else "core service packages"
                )
            else:
                label_focus = differentiator or ("clearer service presentation" if opp_type == "BASIC_WEBSITE" else "core service packages")
            opportunities.append(MappedOpportunity(
                category="service_presentation",
                mapped_strategy="CONVERSION_IMPROVEMENT" if (audit.has_booking_cta is False and not meta.get("unclear_packages")) else "WEBSITE_REDESIGN",
                title=f"Clearer presentation of {label_focus}",
                technical_evidence="Verified specialty/offerings present alongside incomplete page structure or enquiry flow." if (differentiator or meta.get("unclear_packages")) else "Basic website structure lacks clear modern service presentation.",
                why_it_matters=f"Helps visitors quickly understand {label_focus} and trust what makes {lead.business_name} right for them before reaching out.",
                evidence_strength=78,
                business_relevance=88 if (differentiator or meta.get("unclear_packages")) else 78,
                customer_impact=82 if (differentiator or meta.get("unclear_packages")) else 74,
                conversion_relevance=76 if (differentiator or meta.get("unclear_packages")) else 70,
                service_alignment=90 if (differentiator or meta.get("unclear_packages")) else 78,
                practical_potential=82,
                commercial_relevance_score=sc,
                worth_cold_outreach=True,
            ))

    # 6. Slow mobile performance (only meaningful when verified <55)
    if audit and ws in ("WORKING", "WORKING_WITH_REDIRECT") and audit.mobile_pagespeed_score is not None and audit.mobile_pagespeed_score < 55:
        sc = _compute_commercial_score(
            business_relevance=74, customer_impact=76, conversion_relevance=68,
            evidence_strength=88, service_alignment=72, practical_potential=78,
        )
        opportunities.append(MappedOpportunity(
            category="mobile_experience",
            mapped_strategy="PERFORMANCE_IMPROVEMENT",
            title=f"Slow mobile loading ({audit.mobile_pagespeed_score}/100)",
            technical_evidence=f"Verified mobile PageSpeed score: {audit.mobile_pagespeed_score}/100.",
            why_it_matters="Slow pages make mobile visitors abandon before reading about your services.",
            evidence_strength=88, business_relevance=74, customer_impact=76,
            conversion_relevance=68, service_alignment=72, practical_potential=78,
            commercial_relevance_score=sc, worth_cold_outreach=True,
        ))

    # Keep copyright year strictly non-primary when no other meaningful gap exists
    if audit and ws in ("WORKING", "WORKING_WITH_REDIRECT") and (
        audit.copyright_year is not None and audit.copyright_year <= 2021
    ):
        sc = _compute_commercial_score(
            business_relevance=34, customer_impact=26, conversion_relevance=24,
            evidence_strength=82, service_alignment=40, practical_potential=48,
        )
        opportunities.append(MappedOpportunity(
            category="trust_credibility",
            mapped_strategy="WEBSITE_REDESIGN",
            title=f"Outdated footer copyright year ({audit.copyright_year})",
            technical_evidence=f"Footer year reads {audit.copyright_year}.",
            why_it_matters="An old copyright year is a minor visual observation, NOT strong evidence of a business problem on its own.",
            evidence_strength=82, business_relevance=34, customer_impact=26,
            conversion_relevance=24, service_alignment=40, practical_potential=48,
            commercial_relevance_score=sc,
            worth_cold_outreach=False,
            deprioritized_reason="Outdated footer year alone does not justify a redesign cold email.",
        ))

    if audit and ws in ("WORKING", "WORKING_WITH_REDIRECT"):
        missing_seo = sum(1 for f in (audit.has_title, audit.has_meta_description, audit.has_h1) if f is False)
        if missing_seo >= 2 or meta.get("missing_schema"):
            sc = _compute_commercial_score(
                business_relevance=38, customer_impact=32, conversion_relevance=28,
                evidence_strength=78, service_alignment=42, practical_potential=52,
            )
            opportunities.append(MappedOpportunity(
                category="technical_discoverability",
                mapped_strategy="SPECIFIC_TECHNICAL_IMPROVEMENT",
                title="Incomplete metadata or schema markup",
                technical_evidence="Missing page title/description/H1 or structured schema on an otherwise working site.",
                why_it_matters="Technical discoverability hygiene matters, though rarely warrants cold outreach by itself when the customer experience is already strong.",
                evidence_strength=78, business_relevance=38, customer_impact=32,
                conversion_relevance=28, service_alignment=42, practical_potential=52,
                commercial_relevance_score=sc,
                worth_cold_outreach=False,
                deprioritized_reason="Missing metadata/schema alone does not justify an SEO cold email.",
            ))

    opportunities.sort(key=lambda o: (1 if o.worth_cold_outreach else 0, o.commercial_relevance_score), reverse=True)
    primary = next(
        (o for o in opportunities if o.worth_cold_outreach and o.commercial_relevance_score >= MIN_OUTREACH_COMMERCIAL_SCORE),
        None,
    )
    return context, opportunities, primary
