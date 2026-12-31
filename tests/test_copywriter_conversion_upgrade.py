"""Conversion-focused copywriter upgrade tests covering all 7 required scenarios,
curiosity-driven CTAs, 10-dimension evaluation, anti-fabrication, and API compatibility.
"""

from __future__ import annotations

from app.models import Lead, WebsiteAudit
from app.services.outreach_composer import (
    audit_channel_message,
    build_business_dossier,
    compose_multichannel_outreach,
)

EXPECTED_DIMENSIONS = {
    "relevance",
    "accuracy",
    "personalization",
    "opening_strength",
    "opportunity_clarity",
    "cta_strength",
    "naturalness",
    "reply_likelihood",
    "spam_safety",
    "overall_persuasion",
    "business_context_understanding",
    "commercial_relevance",
    "customer_journey_alignment",
    "technical_to_business_translation",
    "industry_relevance",
    "opportunity_specificity",
}


def _lead_with_audit(
    lid: int,
    name: str,
    niche: str,
    city: str = "London",
    cc: str = "GB",
    website: str | None = "https://example.co.uk",
    audit_kwargs: dict | None = None,
    meta: dict | None = None,
) -> Lead:
    lead = Lead(
        id=lid,
        campaign_id=1,
        business_name=name,
        normalized_name=name.lower(),
        niche_key=niche,
        city=city,
        country_code=cc,
        timezone="Europe/London",
        website_url=website,
        source="overpass",
        source_ref=f"cw/{lid}",
        metadata_json=meta or {},
    )
    if audit_kwargs is not None:
        lead.audit = WebsiteAudit(lead_id=lid, **audit_kwargs)
    return lead


def test_seven_distinct_strategy_scenarios() -> None:
    # 1. Real estate agency with outdated/basic website -> WEBSITE_REDESIGN
    l_redesign = _lead_with_audit(
        1, "Harbour Realty", "real_estate",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": True,
            "has_mobile_viewport": True, "has_contact_form": True, "has_booking_cta": True,
            "copyright_year": 2019, "opportunity_type": "BASIC_WEBSITE",
        },
    )
    # 2. Verified mobile responsiveness problem -> MOBILE_EXPERIENCE
    l_mobile = _lead_with_audit(
        2, "Glow Hair Studio", "salon_spa",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": True,
            "has_mobile_viewport": False, "has_contact_form": True, "has_booking_cta": True,
        },
    )
    # 3. Good site but poor enquiry/booking flow -> CONVERSION_IMPROVEMENT
    l_conv = _lead_with_audit(
        3, "Apex Roofers", "roofer_contractor",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": True,
            "has_mobile_viewport": True, "has_contact_form": False, "has_booking_cta": False,
        },
    )
    # 4. No website -> ONLINE_PRESENCE
    l_nosite = _lead_with_audit(
        4, "Kensington Plumbers", "plumber", website=None,
        meta={"website_double_checked": True},
    )
    # 5. Already excellent website -> SKIP_STRONG_WEBSITE
    l_strong = _lead_with_audit(
        5, "Mayfair Atelier", "interior_design",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": True,
            "ssl_valid": True, "has_mobile_viewport": True, "has_contact_form": True,
            "has_booking_cta": True, "copyright_year": 2026,
            "opportunity_type": "WELL_BUILT_WEBSITE",
        },
    )
    # 6. Unverified / bot-protected technical check -> UNCERTAIN_WEBSITE_CAUTIOUS
    l_uncertain = _lead_with_audit(
        6, "Bespoke Interiors", "interior_design",
        audit_kwargs={"reachable": False, "website_status": "BOT_PROTECTED"},
    )
    # 7. Multiple opportunities (mobile + slow + outdated) -> picks ONE best strategy cleanly (MOBILE_EXPERIENCE)
    l_multi = _lead_with_audit(
        7, "Soho Fit Club", "gym_fitness",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": False,
            "has_mobile_viewport": False, "mobile_pagespeed_score": 32,
            "has_contact_form": False, "copyright_year": 2018,
        },
    )
    # Bonus: Slow loading ONLY -> PERFORMANCE_IMPROVEMENT
    l_perf = _lead_with_audit(
        8, "West End Med Spa", "med_spa",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": True,
            "has_mobile_viewport": True, "has_contact_form": True,
            "has_booking_cta": True, "mobile_pagespeed_score": 38,
        },
    )

    r_red = compose_multichannel_outreach(l_redesign)
    r_mob = compose_multichannel_outreach(l_mobile)
    r_cnv = compose_multichannel_outreach(l_conv)
    r_non = compose_multichannel_outreach(l_nosite)
    r_str = compose_multichannel_outreach(l_strong)
    r_unc = compose_multichannel_outreach(l_uncertain)
    r_mul = compose_multichannel_outreach(l_multi)
    r_prf = compose_multichannel_outreach(l_perf)

    assert r_red["strategy"] == "WEBSITE_REDESIGN"
    assert r_mob["strategy"] == "MOBILE_EXPERIENCE"
    assert r_cnv["strategy"] == "CONVERSION_IMPROVEMENT"
    assert r_non["strategy"] == "ONLINE_PRESENCE"
    assert r_str["strategy"] == "SKIP_STRONG_WEBSITE" and r_str["skip_recommended"] is True
    assert r_unc["strategy"] == "UNCERTAIN_WEBSITE_CAUTIOUS"
    assert r_mul["strategy"] == "MOBILE_EXPERIENCE"
    assert r_prf["strategy"] == "PERFORMANCE_IMPROVEMENT"

    # Backward-compatible API keys + 10-dimension scorecard present
    for bundle in (r_red, r_mob, r_cnv, r_non, r_unc, r_prf):
        assert "sales_angle" in bundle and "outreach_angle" in bundle
        assert "strategy_label" in bundle
        assert set(bundle["conversion_scorecard"].keys()) == EXPECTED_DIMENSIONS
        assert bundle["quality_score"] >= 80
        assert "?" in bundle["email_body"]
        assert "http" not in bundle["email_body"].lower()
        assert "already put together" not in bundle["email_body"].lower()
        assert "would you be interested in my services" not in bundle["email_body"].lower()

    # Uncertain site MUST NEVER claim the site is broken/down
    unc_low = (r_unc["email_body"] + " " + r_unc["whatsapp_message"]).lower()
    for bad in ("isn't loading", "not loading", "is down", "broken", "failed to load"):
        assert bad not in unc_low

    # Genuine variation across businesses (different openings & email subjects)
    subjects = {r_red["email_subject"], r_mob["email_subject"], r_cnv["email_subject"], r_non["email_subject"], r_prf["email_subject"]}
    assert len(subjects) == 5


def test_evaluator_blocks_fabricated_demo_and_generic_cta() -> None:
    lead = _lead_with_audit(
        9, "Oakwood Roofing", "roofer_contractor",
        audit_kwargs={
            "reachable": True, "website_status": "WORKING", "has_https": True,
            "has_mobile_viewport": True, "has_contact_form": False, "has_booking_cta": False,
        },
    )
    dossier = build_business_dossier(lead)

    bad_premade = (
        "Hi Oakwood Roofing team, I already put together a redesign concept for your London site. "
        "I'm Mhide. Would you be interested in my services?"
    )
    rep = audit_channel_message(channel="email", text=bad_premade, dossier=dossier)
    assert rep.passed is False
    assert rep.dimensions["accuracy"] <= 50
    assert rep.dimensions["spam_safety"] <= 50
    assert any("Fabricated premade" in i for i in rep.issues)
    assert any("Generic service-pitch CTA" in i for i in rep.issues)

    # Uncertain website claiming broken site MUST fail accuracy gate
    unc_lead = _lead_with_audit(
        10, "Vault Spa", "salon_spa",
        audit_kwargs={"reachable": False, "website_status": "BOT_PROTECTED"},
    )
    unc_dossier = build_business_dossier(unc_lead)
    bad_claim = "Hi Vault Spa team, your site isn't loading right now in London. I'm Mhide. Want help?"
    rep_unc = audit_channel_message(channel="whatsapp", text=bad_claim, dossier=unc_dossier)
    assert rep_unc.passed is False
    assert any("Unsupported website failure" in i for i in rep_unc.issues)
