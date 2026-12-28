"""Tests for Review Pain Mining, Live Buyer-Intent Radar, Public Audit Pages, and Zero-Cap Mission."""

from __future__ import annotations

import asyncio

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.adapters.base import CopyContext
from app.adapters.llm import TemplateCopywriter, build_factual_brief, classify_situation
from app.config import Settings, get_settings
from app.db import Base, create_db_engine, get_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message, Sequence
from app.services.buyer_radar import (
    build_radar_pitch,
    list_radar_opportunities,
    pick_best_portfolio_match,
    run_buyer_radar_scan,
)
from app.services.places_enricher import extract_review_pain_signals


def test_review_pain_mining_detects_booking_and_website_complaints() -> None:
    text = (
        "Great dentist in person, but I couldn't book online and their website doesn't work on my phone. "
        "Also no prices listed anywhere."
    )
    signals = extract_review_pain_signals(text)
    assert any("booking" in s.lower() for s in signals)
    assert any("website" in s.lower() for s in signals)
    assert any("prices" in s.lower() for s in signals)


def test_buyer_radar_portfolio_matching_and_pitch() -> None:
    name, url = pick_best_portfolio_match("Need a Shopify ecommerce store redesign")
    assert "thusessentials.com" in url
    assert "eCommerce" in name

    _proj_name, proj_url, pitch = build_radar_pitch(
        "[Hiring] Need a web developer for boutique hotel booking site ($1500)",
        "Looking for custom booking flow",
    )
    assert "limogroup.ng" in proj_url
    assert "mhidedev.netlify.app" in pitch
    assert "Mhide" in pitch


def test_buyer_radar_scan_filters_for_hire_and_deduplicates(tmp_path) -> None:
    db_path = tmp_path / "radar.db"
    engine = create_db_engine(f"sqlite:///{db_path}")
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "[Hiring] Looking for a web developer for dental clinic ($2000)",
                            "url": "https://reddit.com/r/forhire/comments/abc123/hiring_web_dev",
                            "description": "Need a modern site with appointment booking. Budget $2000.",
                        },
                        {
                            "title": "[For Hire] Experienced React web developer available",
                            "url": "https://reddit.com/r/forhire/comments/zzz999/for_hire_dev",
                            "description": "I am a web developer looking for work.",
                        },
                    ]
                }
            },
        )

    cfg = Settings(
        app_env="test",
        database_url=f"sqlite:///{db_path}",
        search_api_provider="brave",
        search_api_key="test-brave-key",
    )
    transport = httpx.MockTransport(handler)
    with SessionLocal() as db:
        res1 = asyncio.run(run_buyer_radar_scan(db, settings=cfg, notify_telegram=False, transport=transport))
        assert res1["new_found"] == 1
        items = list_radar_opportunities(db)
        assert len(items) == 1
        assert items[0]["budget_hint"] == "$2000"

        # Second scan deduplicates the same URL
        res2 = asyncio.run(run_buyer_radar_scan(db, settings=cfg, notify_telegram=False, transport=transport))
        assert res2["new_found"] == 0


def test_public_audit_page_and_zero_cap_mission_endpoints(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "growth.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "secret-pass")
    get_settings.cache_clear()

    app = create_app()
    engine = create_db_engine(f"sqlite:///{db_path}")
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db

    with SessionLocal() as db:
        camp = Campaign(
            name="Austin Dentists",
            country_code="US",
            city="Austin",
            timezone="America/Chicago",
            niche_key="dentist",
            status="active",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            source="overpass",
            source_ref="node/99999",
            business_name="Bright Smile Dental",
            normalized_name="bright smile dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            phone="+1 512 555 0199",
            social_url="https://instagram.com/brightsmileaustin",
            need_score=86,
            need_bucket="hot",
            status="qualified",
            metadata_json={"review_pain_signals": ["Customers mention trouble booking online"]},
        )
        db.add(lead)
        db.commit()
        lead_id = lead.id

    client = TestClient(app)
    # 1. Public /audit/{lead_id} must work WITHOUT dashboard passcode!
    r_audit = client.get(f"/audit/{lead_id}")
    assert r_audit.status_code == 200
    assert "Bright Smile Dental" in r_audit.text
    assert "mhidedev.netlify.app" in r_audit.text

    # Verify view counter incremented
    with SessionLocal() as db:
        refreshed = db.get(Lead, lead_id)
        assert refreshed is not None
        assert (refreshed.metadata_json or {}).get("audit_page_views") == 1

    # 2. /mission/today requires auth and returns structured zero-cap payload
    r_unauth = client.get("/mission/today")
    assert r_unauth.status_code == 401

    r_mission = client.get("/mission/today", headers={"X-Dashboard-Password": "secret-pass"})
    assert r_mission.status_code == 200
    body = r_mission.json()
    assert "radar_opportunities" in body
    assert "whatsapp_ready" in body
    assert "social_and_form" in body
    assert "followup_escalations" in body
    get_settings.cache_clear()


def test_lane_b_mobile_app_pitch_for_established_repeat_client_business() -> None:
    ctx = CopyContext(
        business_name="Glow Pilates Studio",
        niche_label="Gyms, Pilates & Fitness Studios",
        inferred_specialty="Pilates and yoga studio",
        city="London",
        country_code="GB",
        need_score=38,
        audit_reasons=[],
        website_url="https://glowpilateslondon.co.uk",
        mobile_pagespeed_score=88,
        brand_summary="Glow Pilates Studio London",
        sender_name="Mhide",
        sender_title="Web & Mobile App Developer",
        sender_portfolio_url="https://mhidedev.netlify.app/",
        google_rating=4.8,
        google_review_count=94,
    )
    assert classify_situation(ctx) == "APP"
    brief = build_factual_brief(ctx)
    assert brief["recommendation"] == "CONTACT"
    assert "mobile" in brief["opportunity"].lower() or "app" in brief["opportunity"].lower()

    drafts = asyncio.run(TemplateCopywriter().generate_sequence(ctx))
    assert len(drafts) == 3
    assert "mobile app" in drafts[0].subject.lower()
    assert "web & mobile app developer" in drafts[0].body.lower()

    # Expanded Lane B also captures established 4★+ dental clinics with >=10 reviews
    dent_ctx = CopyContext(
        business_name="Harbor Dental Care",
        niche_label="Dentists & Dental Clinics",
        inferred_specialty="dental practice",
        city="Sydney",
        country_code="AU",
        need_score=25,
        audit_reasons=[],
        website_url="https://harbordentalcare.com.au",
        mobile_pagespeed_score=91,
        brand_summary="Harbor Dental Care",
        sender_name="Mhide",
        sender_title="Web & Mobile App Developer",
        sender_portfolio_url="https://mhidedev.netlify.app/",
        google_rating=4.6,
        google_review_count=18,
    )
    assert classify_situation(dent_ctx) == "APP"


def test_urgent_broken_site_sniper_and_web_app_radar_category(tmp_path) -> None:
    from app.services.buyer_radar import classify_radar_category

    assert classify_radar_category("[Hiring] Need a SwiftUI iOS developer for booking app") == "MOBILE APP"
    assert classify_radar_category("[Hiring] Need a custom React Native mobile app") == "MOBILE APP"
    assert classify_radar_category("[Hiring] Redesign my bakery website") == "WEB"

    broken_ctx = CopyContext(
        business_name="Oakridge Roofing",
        niche_label="Roofers & Home Contractors",
        inferred_specialty="roofing and contracting company",
        city="Austin",
        country_code="US",
        need_score=92,
        audit_reasons=["Website has an invalid or expired SSL certificate"],
        website_url="https://oakridgeroofing.com",
        mobile_pagespeed_score=None,
        brand_summary="Oakridge Roofing",
        sender_name="Mhide",
        sender_title="Web & Mobile App Developer",
        sender_portfolio_url="https://mhidedev.netlify.app/",
        google_rating=4.7,
        google_review_count=52,
    )
    assert classify_situation(broken_ctx) == "D"
    drafts = asyncio.run(TemplateCopywriter().generate_sequence(broken_ctx))
    assert "heads-up" in drafts[0].body.lower()
    assert "ssl" in drafts[0].body.lower()


def test_instant_hunt_endpoint(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "hunt.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "")
    get_settings.cache_clear()

    app = create_app()
    engine = create_db_engine(f"sqlite:///{db_path}")
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    with SessionLocal() as db:
        camp = Campaign(
            name="London Clinics",
            country_code="GB",
            city="London",
            timezone="Europe/London",
            niche_key="clinic",
            status="active",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            source="overpass",
            source_ref="node/555",
            business_name="Thames Physio Studio",
            normalized_name="thames physio studio",
            niche_key="clinic",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            need_score=82,
            need_bucket="hot",
            status="qualified",
        )
        db.add(lead)
        db.commit()
        lead_id = lead.id

    client = TestClient(app)
    r = client.post("/hunt/instant")
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert "campaign_name" in data
    assert "hunted_at" in data
    assert "radar_total" in data
    assert "drafts_created" in data
    assert isinstance(data["recent_leads"], list)
    assert len(data["recent_leads"]) == 1
    assert data["recent_leads"][0]["business_name"] == "Thames Physio Studio"
    assert data["recent_leads"][0]["created_at"] is not None

    # Test GET /leads?sort=newest
    r_newest = client.get("/leads?sort=newest&limit=10")
    assert r_newest.status_code == 200
    assert r_newest.json()[0]["business_name"] == "Thames Physio Studio"

    # Test POST /email/quick-send (in test mode with dry_run=True)
    r_send = client.post(
        "/email/quick-send",
        json={
            "lead_id": lead_id,
            "to_email": "hello@thamesphysio.co.uk",
            "subject": "Quick idea for Thames Physio",
            "body": "Hi team, quick heads-up on a simple booking improvement.",
        },
    )
    assert r_send.status_code == 200
    send_data = r_send.json()
    assert send_data["ok"] is True
    assert send_data["sent_to"] == "hello@thamesphysio.co.uk"
    get_settings.cache_clear()


def test_bulk_suppress_and_delete_checked_mails_and_leads(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "suppress_bulk.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "")
    get_settings.cache_clear()

    app = create_app()
    engine = create_db_engine(f"sqlite:///{db_path}")
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db

    with SessionLocal() as db:
        camp = Campaign(
            name="Berlin Salons",
            country_code="DE",
            city="Berlin",
            timezone="Europe/Berlin",
            niche_key="salon_spa",
            status="active",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            source="overpass",
            source_ref="node/777",
            business_name="Studio Noir",
            normalized_name="studio noir",
            niche_key="salon_spa",
            city="Berlin",
            country_code="DE",
            timezone="Europe/Berlin",
            website_url="https://studionoir.de",
            root_domain="studionoir.de",
            need_score=78,
            need_bucket="hot",
            status="drafted",
        )
        db.add(lead)
        db.flush()
        contact = Contact(
            lead_id=lead.id,
            email="hello@studionoir.de",
            local_part="hello",
            domain="studionoir.de",
            source="website",
            is_primary=True,
            verification_status="valid",
        )
        lead2 = Lead(
            campaign_id=camp.id,
            source="overpass",
            source_ref="node/778",
            business_name="Studio Blanc",
            normalized_name="studio blanc",
            niche_key="salon_spa",
            city="Berlin",
            country_code="DE",
            timezone="Europe/Berlin",
            website_url="https://studioblanc.de",
            root_domain="studioblanc.de",
            need_score=80,
            need_bucket="hot",
            status="sent",
        )
        db.add_all([contact, lead2])
        db.flush()
        contact2 = Contact(
            lead_id=lead2.id,
            email="hi@studioblanc.de",
            local_part="hi",
            domain="studioblanc.de",
            source="website",
            is_primary=True,
            verification_status="valid",
        )
        db.add(contact2)
        db.flush()
        seq = Sequence(campaign_id=camp.id, lead_id=lead.id, contact_id=contact.id, state="draft", current_step=1)
        seq_sent = Sequence(campaign_id=camp.id, lead_id=lead2.id, contact_id=contact2.id, state="active", current_step=2)
        db.add_all([seq, seq_sent])
        db.flush()
        out_msg = Message(sequence_id=seq.id, lead_id=lead.id, contact_id=contact.id, step=1, direction="out", subject="Test", body="Body", status="draft")
        sent_msg = Message(sequence_id=seq_sent.id, lead_id=lead2.id, contact_id=contact2.id, step=1, direction="out", subject="Sent", body="Body", status="sent")
        in_msg = Message(sequence_id=seq.id, lead_id=lead.id, contact_id=contact.id, step=1, direction="in", subject="Re: Test", body="Unsubscribe", status="received")
        db.add_all([out_msg, sent_msg, in_msg])
        db.commit()
        seq_id, seq_sent_id, in_id = seq.id, seq_sent.id, in_msg.id

    client = TestClient(app)
    # Deleting an already-sent checked mail must never crash on FK constraints
    r_del_sent = client.post("/sequences/bulk-discard", json={"sequence_ids": [seq_sent_id], "delete_permanently": True})
    assert r_del_sent.status_code == 200
    assert r_del_sent.json()["deleted"] == 1

    r_sup = client.post("/sequences/bulk-suppress", json={"sequence_ids": [seq_id]})
    assert r_sup.status_code == 200
    assert r_sup.json()["suppressed"] >= 1

    r_in = client.post("/inbox/bulk-action", json={"message_ids": [in_id], "action": "delete"})
    assert r_in.status_code == 200
    assert r_in.json()["deleted"] == 1

    sup_list = client.get("/suppression").json()
    assert any(item["value"] == "hello@studionoir.de" for item in sup_list)
    first_sup_id = sup_list[0]["id"]
    r_del_sup = client.delete(f"/suppression/{first_sup_id}")
    assert r_del_sup.status_code == 200
    get_settings.cache_clear()


def test_yep_search_adapter_brand_extraction_and_marketplace_escape() -> None:
    from app.adapters.search_api import (
        SearchAPIAdapter,
        _extract_business_name_from_title,
        _extract_marketplace_profile,
    )

    # Smart brand segment picker prefers segment matching domain over generic SEO prefix
    assert (
        _extract_business_name_from_title(
            "Hair Salon Birmingham | Cocking & Baker Hair",
            url="https://www.cockingbakerhair.com/",
            city="Birmingham",
        )
        == "Cocking & Baker Hair"
    )
    assert (
        _extract_business_name_from_title(
            "Interieurarchitect Amsterdam - Daudi Concepts",
            url="https://daudiconcepts.nl/interieurarchitect-amsterdam/",
            city="Amsterdam",
        )
        == "Daudi Concepts"
    )

    # Individual Treatwell/Fresha profiles are captured; category listing pages are rejected
    mp = _extract_marketplace_profile(
        "https://www.treatwell.co.uk/place/hush-hair-beauty/",
        "Hush Hair & Beauty on Treatwell",
    )
    assert mp == ("Treatwell", "Hush Hair & Beauty")
    assert (
        _extract_marketplace_profile(
            "https://www.fresha.com/lp/en/bt/hair-salons/in/gb-birmingham",
            "Best Hair Salons in Birmingham",
        )
        is None
    )

    def fake_yep(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert "platform.yep.com/api/search" in str(request.url)
        return httpx.Response(
            200,
            json={
                "success": True,
                "results": [
                    {
                        "title": "Hair Salon Birmingham | Urban Roots Hair Studio",
                        "url": "https://www.urbanrootshair.co.uk/",
                        "snippet": "Independent salon in Birmingham · hello@urbanrootshair.co.uk · 4.9 (118 reviews)",
                    },
                    {
                        "title": "Velvet Glow Salon on Treatwell",
                        "url": "https://www.treatwell.co.uk/place/velvet-glow-salon/",
                        "snippet": "Book online in Birmingham.",
                    },
                ],
            },
        )

    adapter = SearchAPIAdapter(
        provider="yep",
        yep_api_key="sk_test_yep_key",
        transport=httpx.MockTransport(fake_yep),
    )
    assert adapter.is_configured is True
    found = asyncio.run(
        adapter.discover(
            city="Birmingham",
            country_code="GB",
            timezone="Europe/London",
            niche_key="salon_spa",
            limit=5,
        )
    )
    assert len(found) == 2
    assert found[0].business_name == "Urban Roots Hair Studio"
    assert found[0].email == "hello@urbanrootshair.co.uk"
    assert found[0].metadata.get("google_rating") == 4.9
    assert found[1].business_name == "Velvet Glow Salon"
    assert found[1].website_url is None
    assert found[1].metadata.get("marketplace_platform") == "Treatwell"
    assert found[1].metadata.get("marketplace_commission_trap") is True


def test_overview_exposes_warm_prospect_signals(tmp_path, monkeypatch) -> None:
    from app.models import SendLog

    db_path = tmp_path / "warm_sig.db"
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "")
    get_settings.cache_clear()

    app = create_app()
    engine = create_db_engine(f"sqlite:///{db_path}")
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    Base.metadata.create_all(bind=engine)

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    with SessionLocal() as db:
        camp = Campaign(
            name="KL Dentists",
            country_code="MY",
            city="Kuala Lumpur",
            timezone="Asia/Kuala_Lumpur",
            niche_key="dentist",
            status="active",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            source="overpass",
            source_ref="node/999",
            business_name="One2Teeth",
            normalized_name="one2teeth",
            niche_key="dentist",
            city="Kuala Lumpur",
            country_code="MY",
            timezone="Asia/Kuala_Lumpur",
            need_score=84,
            need_bucket="hot",
            status="sent",
            metadata_json={"audit_page_views": 2},
        )
        db.add(lead)
        db.flush()
        db.add(
            SendLog(
                log_date="2026-12-28",
                event_type="audit_view",
                lead_id=lead.id,
                detail="One2Teeth (Kuala Lumpur) viewed live Audit Page (#2)",
            )
        )
        db.commit()

    client = TestClient(app)
    ov = client.get("/overview").json()
    assert len(ov["warm_signals"]) == 1
    assert ov["warm_signals"][0]["business_name"] == "One2Teeth"
    assert "Viewed Audit 2x" in ov["warm_signals"][0]["signal_label"]
    get_settings.cache_clear()
