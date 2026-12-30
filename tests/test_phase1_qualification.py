"""Phase 1 (P0.2) tests: Unified 5-factor Lead Scoring & Qualification Engine."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, WebsiteAudit
from app.services.qualification import (
    WEIGHTS,
    apply_unified_qualification,
    evaluate_lead_qualification,
)


def _make_lead(
    *,
    name: str = "Glow Hair Studio",
    niche: str = "salon_spa",
    city: str = "London",
    cc: str = "GB",
    website_url: str | None = None,
    social_url: str | None = None,
    phone: str | None = None,
    identity_status: str = "VERIFIED",
    meta: dict | None = None,
) -> Lead:
    return Lead(
        campaign_id=1,
        business_name=name,
        normalized_name=name.lower(),
        niche_key=niche,
        city=city,
        country_code=cc,
        timezone="Europe/London",
        website_url=website_url,
        social_url=social_url,
        phone=phone,
        identity_status=identity_status,
        source="overpass",
        source_ref=f"node/{name}",
        metadata_json=dict(meta or {}),
    )


def test_unreachable_missing_website_cannot_be_hot() -> None:
    lead = _make_lead(
        name="No Contact Salon",
        website_url=None,
        phone=None,
        social_url=None,
        identity_status="VERIFIED",
        meta={"website_status": "NO_WEBSITE_FOUND", "website_double_checked": True},
    )
    res = evaluate_lead_qualification(lead, contacts=[])
    assert res.has_usable_contact is False
    assert res.reachability_score == 0
    assert res.category == "UNREACHABLE"
    assert res.need_bucket == "unreachable"
    assert res.category != "HOT"
    assert any("No usable" in n for n in res.negative_factors)


def test_verified_missing_website_with_real_contact_becomes_hot() -> None:
    lead = _make_lead(
        name="Velvet Brow Studio",
        website_url=None,
        social_url="https://instagram.com/velvetbrow",
        phone="+447911123456",
        identity_status="VERIFIED",
        meta={
            "website_status": "NO_WEBSITE_FOUND",
            "website_double_checked": True,
            "whatsapp_capable": True,
            "google_rating": 4.8,
            "google_review_count": 62,
        },
    )
    contact = Contact(
        lead_id=1,
        email="owner@velvetbrow.co.uk",
        local_part="owner",
        domain="velvetbrow.co.uk",
        source="website",
        verification_status="valid",
        is_primary=True,
    )
    res = evaluate_lead_qualification(lead, contacts=[contact])
    assert res.category == "HOT"
    assert res.need_bucket == "hot"
    assert res.has_usable_contact is True
    # Exact weighted-sum reproducibility check
    expected = round(
        res.opportunity_score * WEIGHTS["opportunity_evidence"]
        + res.reachability_score * WEIGHTS["reachability"]
        + res.identity_confidence_score * WEIGHTS["identity_confidence"]
        + res.business_value_score * WEIGHTS["business_value"]
        + res.digital_maturity_fit_score * WEIGHTS["digital_maturity_fit"]
    )
    assert res.overall_score == expected


def test_missing_website_alone_with_unverified_identity_is_not_hot() -> None:
    lead = _make_lead(
        name="Mystery Barber",
        website_url=None,
        phone="+447911123456",
        identity_status="UNVERIFIED",
        meta={"website_status": "NO_WEBSITE_FOUND"},
    )
    res = evaluate_lead_qualification(lead, contacts=[])
    assert res.category != "HOT"
    assert res.category == "WARM"


def test_uncertain_audit_and_identity_mismatch_route_to_needs_review() -> None:
    waf_lead = _make_lead(
        name="Protected Clinic",
        niche="clinic",
        website_url="https://protected.example",
        identity_status="VERIFIED",
        meta={"website_status": "BOT_PROTECTED"},
    )
    waf_res = evaluate_lead_qualification(waf_lead, contacts=[])
    assert waf_res.category == "NEEDS_REVIEW"

    mismatch_lead = _make_lead(
        name="City Plumbing",
        niche="plumber",
        website_url="https://wrongsite.example",
        identity_status="IDENTITY_MISMATCH",
        meta={"website_status": "WORKING"},
    )
    mismatch_res = evaluate_lead_qualification(mismatch_lead, contacts=[])
    assert mismatch_res.category == "NEEDS_REVIEW"


def test_well_built_site_and_generic_junk_name_become_skip() -> None:
    good_lead = _make_lead(
        name="Apex Law Partners",
        niche="law_firm",
        website_url="https://apexlaw.example",
        identity_status="VERIFIED",
        meta={"website_status": "WORKING", "opportunity_type": "WELL_BUILT_WEBSITE"},
    )
    good_audit = WebsiteAudit(
        lead_id=1,
        reachable=True,
        has_https=True,
        ssl_valid=True,
        has_mobile_viewport=True,
        has_contact_form=True,
        has_booking_cta=True,
        has_title=True,
        has_meta_description=True,
        has_h1=True,
        website_status="WORKING",
        opportunity_type="WELL_BUILT_WEBSITE",
        identity_status="VERIFIED",
    )
    assert evaluate_lead_qualification(good_lead, audit=good_audit, contacts=[]).category == "SKIP"

    junk_lead = _make_lead(name="Home", website_url=None, identity_status="VERIFIED")
    assert evaluate_lead_qualification(junk_lead, contacts=[]).category == "SKIP"


def test_qualification_sync_upgrade_on_contact_and_api(tmp_path) -> None:
    db_file = tmp_path / "phase1.db"
    engine = create_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _override_db():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _override_db
    client = TestClient(app)

    with SessionCls() as db:
        camp = Campaign(
            name="London Salons",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Studio Ember",
            normalized_name="studio ember",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            website_url=None,
            social_url=None,
            phone=None,
            identity_status="VERIFIED",
            source="overpass",
            source_ref="node/ember-1",
            status="qualified",
            need_score=90,
            need_bucket="hot",
            qualification_label="HOT",
            metadata_json={"website_status": "NO_WEBSITE_FOUND", "website_double_checked": True},
        )
        db.add(lead)
        db.flush()

        # First backfill saves rollback snapshot and downgrades unreachable HOT -> UNREACHABLE
        r1 = apply_unified_qualification(db, lead, save_rollback_snapshot=True)
        db.commit()
        assert r1.category == "UNREACHABLE"
        assert lead.need_bucket == "unreachable"
        assert lead.qualification_label == "UNREACHABLE"
        assert lead.metadata_json["pre_phase1_qualification"]["qualification_label"] == "HOT"

        # Adding verified contact immediately promotes to HOT
        ct = Contact(
            lead_id=lead.id,
            email="hello@studioember.co.uk",
            local_part="hello",
            domain="studioember.co.uk",
            source="website",
            verification_status="valid",
            is_primary=True,
        )
        db.add(ct)
        db.flush()
        r2 = apply_unified_qualification(db, lead, contacts=[ct])
        db.commit()
        assert r2.category == "HOT"
        assert lead.need_bucket == "hot"
        assert lead.qualification_label == "HOT"
        lead_id = lead.id

    resp = client.get(f"/leads/{lead_id}/qualification")
    assert resp.status_code == 200
    body = resp.json()
    assert body["category"] == "HOT"
    assert body["overall_score"] == body["score"]
    assert body["has_usable_contact"] is True
    assert "verified_email" in body["contact_routes"]
    assert "positive_factors" in body and "missing_information" in body
