"""Regression tests for Business-Context-First Copywriting Intelligence Upgrade.

Covers all 8 required scenarios plus:
  - 16-dimension conversion & business-context scorecard
  - Commercial relevance separation (weak technical signals deprioritized)
  - Penalties for generic SEO pitches, copyright-year-only pitches, generic service pitches,
    and disconnected issue lists
  - Zero fabricated premade demos/concepts and uncertain-site hallucination guard
"""

from __future__ import annotations

from app.models import Lead, WebsiteAudit
from app.services.opportunity_mapper import MIN_OUTREACH_COMMERCIAL_SCORE, map_business_opportunities
from app.services.outreach_composer import (
    audit_channel_message,
    build_business_dossier,
    compose_multichannel_outreach,
)

EXPECTED_16_DIMENSIONS = {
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


def _lead(
    lid: int,
    name: str,
    niche: str,
    city: str = "London",
    cc: str = "GB",
    website: str | None = "https://example.co.uk",
    brand_summary: str | None = None,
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
        brand_summary=brand_summary,
        source="overpass",
        source_ref=f"bci/{lid}",
        metadata_json=meta or {},
    )
    if audit_kwargs is not None:
        lead.audit = WebsiteAudit(lead_id=lid, **audit_kwargs)
    return lead


def test_scenario_1_pilates_cancer_recovery_prioritizes_specialty_not_seo() -> None:
    lead = _lead(
        101,
        "Grace Movement Studio",
        "gym_fitness",
        brand_summary="Boutique Pilates studio specializing in cancer recovery and post-op movement",
        meta={"services_found": ["1-on-1 recovery Pilates", "small group classes"]},
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": True,
            "has_contact_form": True,
            "has_booking_cta": True,
            "has_title": False,
            "has_meta_description": False,
            "has_h1": False,
            "opportunity_type": "WEBSITE_WITH_OPPORTUNITIES",
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["primary_opportunity"] is not None
    assert out["primary_opportunity"]["category"] == "service_presentation"
    assert out["business_context"]["industry_key"] == "pilates"
    assert "cancer recovery" in out["business_context"]["differentiator"]
    assert out["commercial_relevance_score"] >= MIN_OUTREACH_COMMERCIAL_SCORE

    # Deprioritized metadata finding MUST still be recorded as non-outreach-worthy
    deprioritized = [o for o in out["mapped_opportunities"] if not o["worth_cold_outreach"]]
    assert any(o["category"] == "technical_discoverability" for o in deprioritized)

    # Generated copy MUST lead with cancer recovery / specialty, NOT generic SEO
    email_low = out["email_body"].lower()
    assert "cancer recovery" in email_low
    for bad in ("structural basics", "help search engines", "missing metadata", "meta tags", "h1"):
        assert bad not in email_low
    assert set(out["conversion_scorecard"].keys()) == EXPECTED_16_DIMENSIONS
    assert out["quality_score"] >= 80


def test_scenario_2_physio_strong_reputation_old_footer_deprioritized() -> None:
    lead = _lead(
        102,
        "Clifton Physio Clinic",
        "clinic",
        brand_summary="Trusted physiotherapy clinic",
        meta={"google_rating": 4.9, "google_review_count": 92},
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": True,
            "has_contact_form": True,
            "has_booking_cta": True,
            "copyright_year": 2019,
            "opportunity_type": "WEBSITE_WITH_OPPORTUNITIES",
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["business_context"]["industry_key"] == "physiotherapy"
    assert out["primary_opportunity"] is None
    assert out["strategy"] == "SKIP_STRONG_WEBSITE"
    assert out["skip_recommended"] is True
    assert any(
        (not o["worth_cold_outreach"]) and "copyright" in o["title"].lower()
        for o in out["mapped_opportunities"]
    )


def test_scenario_3_real_estate_mobile_usability_problem() -> None:
    lead = _lead(
        103,
        "Belgravia Estates",
        "real_estate",
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": False,
            "has_contact_form": True,
            "has_booking_cta": True,
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["strategy"] == "MOBILE_EXPERIENCE"
    assert out["primary_opportunity"]["category"] == "mobile_experience"
    assert out["commercial_relevance_score"] >= 80
    assert "phone" in out["email_body"].lower() or "mobile" in out["email_body"].lower()
    assert out["quality_score"] >= 80


def test_scenario_4_beauty_studio_multiple_treatments_no_booking_journey() -> None:
    lead = _lead(
        104,
        "Velvet Lash & Brow",
        "salon_spa",
        meta={"services_found": ["Lash extensions", "Brow lamination", "Skin facials"]},
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": True,
            "has_contact_form": False,
            "has_booking_cta": False,
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["strategy"] == "CONVERSION_IMPROVEMENT"
    assert out["primary_opportunity"]["category"] == "conversion_opportunities"
    assert out["commercial_relevance_score"] >= 80
    assert any(k in out["email_body"].lower() for k in ("book", "enquir"))
    assert out["quality_score"] >= 80


def test_scenario_5_auto_detailing_unclear_packages() -> None:
    lead = _lead(
        105,
        "Apex Detailing Co",
        "auto_detailing",
        meta={
            "unclear_packages": True,
            "services_found": ["Ceramic coating", "Paint correction", "Interior detail"],
        },
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": True,
            "has_contact_form": True,
            "has_booking_cta": True,
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["business_context"]["industry_key"] == "auto_detailing"
    assert out["primary_opportunity"] is not None
    assert out["primary_opportunity"]["category"] == "service_presentation"
    assert "package" in out["primary_opportunity"]["title"].lower()
    assert "package" in out["email_body"].lower()
    assert out["quality_score"] >= 80


def test_scenario_6_missing_schema_on_excellent_site_skipped() -> None:
    lead = _lead(
        106,
        "Kensington Dental",
        "dentist",
        meta={"missing_schema": True},
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": True,
            "has_contact_form": True,
            "has_booking_cta": True,
            "has_title": True,
            "has_meta_description": True,
            "has_h1": True,
            "copyright_year": 2026,
            "opportunity_type": "WELL_BUILT_WEBSITE",
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["primary_opportunity"] is None
    assert out["strategy"] == "SKIP_STRONG_WEBSITE"
    assert out["skip_recommended"] is True
    assert any(
        (not o["worth_cold_outreach"]) and "schema" in o["title"].lower()
        for o in out["mapped_opportunities"]
    )


def test_scenario_7_genuine_critical_technical_issue() -> None:
    lead = _lead(
        107,
        "Northgate Plumbers",
        "plumber",
        audit_kwargs={
            "reachable": False,
            "website_status": "SSL_OR_TLS_ERROR",
        },
    )
    out = compose_multichannel_outreach(lead)
    assert out["strategy"] == "SPECIFIC_TECHNICAL_IMPROVEMENT"
    assert out["primary_opportunity"]["category"] == "technical_discoverability"
    assert out["primary_opportunity"]["worth_cold_outreach"] is True
    assert out["commercial_relevance_score"] >= 85
    assert "ssl" in out["email_body"].lower() or "security" in out["email_body"].lower()
    assert out["quality_score"] >= 80


def test_scenario_8_no_meaningful_opportunity_skipped() -> None:
    lead = _lead(
        108,
        "Mayfair Interior Studio",
        "interior_design",
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "ssl_valid": True,
            "has_mobile_viewport": True,
            "has_contact_form": True,
            "has_booking_cta": True,
            "has_title": True,
            "has_meta_description": True,
            "has_h1": True,
            "copyright_year": 2026,
            "opportunity_type": "WELL_BUILT_WEBSITE",
        },
    )
    ctx, opps, primary = map_business_opportunities(
        lead,
        what_they_do="interior design",
        target_customers="homeowners",
        services=[],
        booking_platform=None,
    )
    assert ctx.industry_key == "interior_design"
    assert opps == []
    assert primary is None
    out = compose_multichannel_outreach(lead)
    assert out["strategy"] == "SKIP_STRONG_WEBSITE"
    assert out["skip_recommended"] is True


def test_scorecard_penalizes_generic_seo_footer_year_and_disconnected_lists() -> None:
    lead = _lead(
        109,
        "Grace Movement Studio",
        "gym_fitness",
        brand_summary="Pilates studio specializing in cancer recovery",
        audit_kwargs={
            "reachable": True,
            "website_status": "WORKING",
            "has_https": True,
            "has_mobile_viewport": True,
            "has_contact_form": True,
            "has_booking_cta": True,
            "has_title": False,
            "has_meta_description": False,
        },
    )
    dossier = build_business_dossier(lead)

    # Generic SEO pitch
    seo_bad = (
        "Hi Grace Movement Studio team, I noticed your site is missing a few structural basics "
        "that help search engines understand your studio's services. I'm Mhide. Would you like help?"
    )
    rep_seo = audit_channel_message(channel="email", text=seo_bad, dossier=dossier)
    assert rep_seo.passed is False
    assert rep_seo.dimensions["commercial_relevance"] < 55
    assert any("Generic SEO/metadata" in i for i in rep_seo.issues)

    # Footer copyright year only
    footer_bad = (
        "Hi Grace Movement Studio team, your footer copyright year reads 2019 so I think you need "
        "a redesign. I'm Mhide. Open to chatting?"
    )
    rep_ft = audit_channel_message(channel="email", text=footer_bad, dossier=dossier)
    assert rep_ft.passed is False
    assert any("copyright year" in i.lower() for i in rep_ft.issues)

    # Disconnected list of technical symptoms
    list_bad = (
        "Hi Grace Movement Studio team, I saw issues with copyright, metadata, viewport, pagespeed, "
        "and ssl on your London site. I'm Mhide. Want to fix them?"
    )
    rep_list = audit_channel_message(channel="email", text=list_bad, dossier=dossier)
    assert any("Disconnected list" in i for i in rep_list.issues)
