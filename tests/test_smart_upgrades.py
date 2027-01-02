"""Tests for expanded international presets, smart filtering, situation classification, and send-now."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.config import Settings, get_settings
from app.db import create_db_engine, get_db, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.presets import INTERNATIONAL_CITIES
from app.services.scanner import (
    classify_lead_situation,
    get_lead_quality_flags,
    is_domain_country_compatible,
    is_generic_facility_name,
)


def test_expanded_international_presets_are_valid() -> None:
    countries = {c.country_code for c in INTERNATIONAL_CITIES.values()}
    assert len(INTERNATIONAL_CITIES) >= 90
    assert len(countries) >= 40
    for key, preset in INTERNATIONAL_CITIES.items():
        assert preset.key == key
        # Ensure every timezone is a valid IANA zone
        ZoneInfo(preset.timezone)
        south, west, north, east = preset.bbox
        assert south < north
        assert west < east


def test_generic_names_and_domain_country_compatibility() -> None:
    assert is_generic_facility_name("Office/Gym") is True
    assert is_generic_facility_name("Gym") is True
    assert is_generic_facility_name("Resident Gym") is True
    assert is_generic_facility_name("Pure Pilates Austin") is False

    # Strict foreign ccTLD mismatch rejected
    assert is_domain_country_compatible("officegym.lt", "US") is False
    assert is_domain_country_compatible("clinic.de", "US") is False
    assert is_domain_country_compatible("clinic.co.uk", "GB") is True
    assert is_domain_country_compatible("clinic.de", "DE") is True
    # Generic TLDs allowed globally
    assert is_domain_country_compatible("purepilatesaustin.com", "US") is True
    assert is_domain_country_compatible("studio.io", "NG") is True


def test_situation_classification_and_quality_flags() -> None:
    lead_no_site = Lead(
        campaign_id=1,
        business_name="Austin Artistic Dental",
        normalized_name="austin artistic dental",
        niche_key="dentist",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        source="overpass",
        source_ref="node/1",
    )
    assert classify_lead_situation(lead_no_site) == ("no_website", "No Website")

    lead_bad = Lead(
        campaign_id=1,
        business_name="Office/Gym",
        normalized_name="office gym",
        niche_key="gym_fitness",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        website_url="https://officegym.lt",
        root_domain="officegym.lt",
        source="overpass",
        source_ref="node/2",
    )
    flags = get_lead_quality_flags(lead_bad, recipient_email="deividas@officegym.lt")
    labels = [f["label"] for f in flags]
    assert "Generic OSM Name" in labels
    assert any(".lt" in lb for lb in labels)


def test_draft_counts_and_auto_approve_send_now(tmp_path: Path, monkeypatch) -> None:
    db_file = tmp_path / "smart.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    get_settings.cache_clear()

    eng = create_db_engine(db_url)
    cfg = Settings(_env_file=None, database_url=db_url, app_env="test", dry_run=True)
    init_db(target_engine=eng, settings=cfg)

    from sqlalchemy.orm import Session, sessionmaker

    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    with SessionLocal() as db:
        camp = Campaign(
            name="Cape Town — Dentists",
            country_code="ZA",
            city="Cape Town",
            city_preset_key="za_cape_town",
            timezone="Africa/Johannesburg",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()

        lead = Lead(
            campaign_id=camp.id,
            business_name="Sea Point Dental Studio",
            normalized_name="sea point dental studio",
            niche_key="dentist",
            city="Cape Town",
            country_code="ZA",
            timezone="Africa/Johannesburg",
            source="overpass",
            source_ref="node/99",
            status="qualified",
            need_score=85,
            need_bucket="hot",
        )
        db.add(lead)
        db.flush()

        db.add(WebsiteAudit(lead_id=lead.id, need_score=85, reasons_json=["No website listed"]))
        contact = Contact(
            lead_id=lead.id,
            email="hello@seapointdental.com",
            local_part="hello",
            domain="seapointdental.com",
            source="website",
            verification_status="valid",
            is_primary=True,
        )
        db.add(contact)
        db.flush()

        seq = Sequence(
            campaign_id=camp.id,
            lead_id=lead.id,
            contact_id=contact.id,
            state="draft",
            current_step=1,
            max_steps=3,
        )
        db.add(seq)
        db.flush()

        db.add(
            Message(
                sequence_id=seq.id,
                lead_id=lead.id,
                contact_id=contact.id,
                direction="out",
                step=1,
                subject="Sea Point Dental Studio website",
                body=(
                    "Hi Sea Point Dental Studio team,\n\n"
                    "I'm a freelance web developer working with independent clinics. "
                    "Your Cape Town map listing doesn't have a website attached, so new patients "
                    "don't have one place to check treatments and book.\n\n"
                    "Would you be open to looking at a simple homepage layout for the practice?\n\n"
                    "Best,\nMhide\nWeb Developer\n\n"
                    "If this isn't relevant, just reply 'no' and I won't reach out again."
                ),
                status="draft",
            )
        )
        db.commit()
        seq_id = seq.id

    app = create_app()

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    counts = client.get("/drafts/counts").json()
    assert counts["draft"] == 1
    assert counts["all_open"] == 1

    items = client.get("/drafts?state=all_open").json()
    assert len(items) == 1
    assert items[0]["situation_code"] == "no_website"
    assert items[0]["situation_label"] == "No Website"

    # Send Now directly from Draft using auto_approve=true
    resp = client.post(f"/sequences/{seq_id}/send-now?auto_approve=true")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["success"] is True
    assert payload["dry_run"] is True
    assert payload["to"] == "hello@seapointdental.com"

    counts_after = client.get("/drafts/counts").json()
    assert counts_after["draft"] == 0
    assert counts_after["active"] == 1


def test_google_places_review_boost_and_snippet_parser(tmp_path: Path) -> None:
    import asyncio
    import json
    import httpx
    from sqlalchemy.orm import Session, sessionmaker
    from app.services.places_enricher import (
        compute_review_boost,
        enrich_lead_reviews,
        extract_rating_from_text,
    )

    assert extract_rating_from_text("Rated 4.8 ★ (142 reviews) in Austin") == (4.8, 142)
    assert extract_rating_from_text("4.9 out of 5 based on 85 Google reviews") == (4.9, 85)
    assert compute_review_boost(4.8, 142)[0] == 15
    assert compute_review_boost(4.5, 40)[0] == 10
    assert compute_review_boost(3.2, 200)[0] == 0

    db_file = tmp_path / "places.db"
    db_url = f"sqlite:///{db_file}"
    eng = create_db_engine(db_url)
    cfg = Settings(
        _env_file=None,
        database_url=db_url,
        app_env="test",
        google_places_api_key="fake-places-key",
    )
    init_db(target_engine=eng, settings=cfg)

    def _mock_places(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "places": [
                    {
                        "id": "ChIJ123",
                        "displayName": {"text": "Austin Artistic Dental"},
                        "rating": 4.9,
                        "userRatingCount": 168,
                        "googleMapsUri": "https://maps.google.com/?cid=123",
                        "nationalPhoneNumber": "(512) 555-0199",
                    }
                ]
            },
        )

    transport = httpx.MockTransport(_mock_places)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    with SessionLocal() as db:
        camp = Campaign(
            name="Austin — Dentists",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Austin Artistic Dental",
            normalized_name="austin artistic dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            source="overpass",
            source_ref="node/101",
            status="warm",
            need_score=65,
            need_bucket="warm",
        )
        db.add(lead)
        db.flush()
        db.add(WebsiteAudit(lead_id=lead.id, need_score=65, reasons_json=["Footer copyright 2019"]))
        db.commit()

        enriched, boosted, _site = asyncio.run(
            enrich_lead_reviews(db, lead, settings=cfg, transport=transport)
        )
        db.commit()
        assert enriched is True
        assert boosted is True
        assert lead.need_score == 80
        assert lead.need_bucket == "hot"
        assert lead.status == "qualified"
        assert lead.metadata_json["google_rating"] == 4.9
        assert lead.metadata_json["google_review_count"] == 168


def test_gemini_key_verifier_helper() -> None:
    import asyncio
    import httpx
    from app.adapters.llm import test_gemini_api_key

    def _mock_gemini(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "OK"}]}}]},
        )

    res = asyncio.run(
        test_gemini_api_key(
            "AIza-fake",
            "gemini-2.5-flash",
            transport=httpx.MockTransport(_mock_gemini),
        )
    )
    assert res["ok"] is True
    assert res["reply"] == "OK"


def test_inbox_one_click_reply(tmp_path: Path, monkeypatch) -> None:
    from sqlalchemy import select
    from sqlalchemy.orm import Session, sessionmaker
    from app.models import SuppressionEntry

    db_file = tmp_path / "inbox_reply.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    get_settings.cache_clear()

    eng = create_db_engine(db_url)
    cfg = Settings(_env_file=None, database_url=db_url, app_env="test", dry_run=True)
    init_db(target_engine=eng, settings=cfg)

    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    with SessionLocal() as db:
        camp = Campaign(
            name="London — Dentists",
            country_code="GB",
            city="London",
            city_preset_key="gb_london",
            timezone="Europe/London",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Mayfair Dental Studio",
            normalized_name="mayfair dental studio",
            niche_key="dentist",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            source="overpass",
            source_ref="node/77",
            status="replied",
            need_score=85,
            need_bucket="hot",
        )
        db.add(lead)
        db.flush()
        contact = Contact(
            lead_id=lead.id,
            email="owner@mayfairdental.co.uk",
            local_part="owner",
            domain="mayfairdental.co.uk",
            source="website",
            verification_status="valid",
            is_primary=True,
        )
        db.add(contact)
        db.flush()
        seq = Sequence(
            campaign_id=camp.id,
            lead_id=lead.id,
            contact_id=contact.id,
            state="replied",
            current_step=1,
            max_steps=3,
        )
        db.add(seq)
        db.flush()
        inbound = Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="in",
            step=0,
            subject="Re: Mayfair Dental Studio website",
            body="Sure, happy to see a concept!",
            status="received",
            sentiment="positive",
            rfc_message_id="<inbound-123@mayfairdental.co.uk>",
            in_reply_to="<orig-001@gmail.com>",
        )
        db.add(inbound)
        unknown_reply = Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="in",
            step=0,
            subject="Re: Mayfair Dental Studio website",
            body="Could you clarify the scope?",
            status="received",
        )
        db.add(unknown_reply)
        bounced = Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="in",
            step=0,
            subject="Delivery Status Notification",
            body="Delivery failed.",
            status="bounced",
        )
        db.add(bounced)
        db.commit()
        inbound_id = inbound.id
        unknown_reply_id = unknown_reply.id
        bounced_id = bounced.id

    app = create_app()

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    unknown_inbox = client.get("/inbox?sentiment=unknown")
    assert unknown_inbox.status_code == 200
    assert [item["id"] for item in unknown_inbox.json()] == [unknown_reply_id]
    all_inbox = client.get("/inbox").json()
    bounced_item = next(item for item in all_inbox if item["id"] == bounced_id)
    assert bounced_item["reply_suggestion"] is None
    assert client.get(
        f"/assistant/messages/{bounced_id}/reply-suggestion"
    ).status_code == 409
    assert client.post(
        f"/inbox/{bounced_id}/reply",
        json={"subject": "Re: Delivery Status Notification", "body": "Hello."},
    ).status_code == 409

    # 1. Successful threaded reply in dry_run mode
    resp = client.post(
        f"/inbox/{inbound_id}/reply",
        json={
            "subject": "Re: Mayfair Dental Studio website",
            "body": "Thanks! Here is my portfolio and a quick note.",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    assert data["dry_run"] is True
    assert data["to"] == "owner@mayfairdental.co.uk"

    with SessionLocal() as db:
        out_msg = db.execute(
            select(Message).where(Message.id == data["message_id"])
        ).scalar_one()
        assert out_msg.direction == "out"
        assert out_msg.in_reply_to == "<inbound-123@mayfairdental.co.uk>"
        assert out_msg.status == "sent"
        assert out_msg.dry_run is True

        # 2. Suppress the recipient and confirm reply is blocked with 409
        db.add(
            SuppressionEntry(
                value="owner@mayfairdental.co.uk",
                entry_type="email",
                reason="manual",
            )
        )
        db.commit()

    resp_blocked = client.post(
        f"/inbox/{inbound_id}/reply",
        json={
            "subject": "Re: Mayfair Dental Studio website",
            "body": "Following up again.",
        },
    )
    assert resp_blocked.status_code == 409


def test_human_intelligent_linter_and_brief_parser() -> None:
    import json
    from app.adapters.llm import _parse_llm_response, _parse_llm_sequence
    from app.services.assistant import build_dm_script
    from app.services.copywriter import lint_draft

    # 1. Newly banned corporate/AI phrases are caught by lint_draft
    bad_body = (
        "Hi team,\n\n"
        "I recently looked into your online visibility and noticed a gap in your digital presence. "
        "I specialise in creating high-converting websites with first-page Google rankings.\n\n"
        "Best,\nMhide\nWeb Developer\n\n"
        "If this isn't relevant, just reply 'no' and I won't reach out again."
    )
    lint_res = lint_draft(1, "Quick thought", bad_body)
    assert lint_res.passed is False
    assert any("online visibility" in i.lower() or "spam-trigger" in i.lower() for i in lint_res.issues)

    # 2. Structured Rule 10 JSON object parses brief + 3 emails
    structured = {
        "business_understanding": "Independent dental clinic serving local families.",
        "research_findings": "Listed site loads over HTTP with no booking link.",
        "opportunity": "Add HTTPS and a clear appointment request path.",
        "recommendation": "CONTACT",
        "recommendation_reason": "Clear verified usability and security issues.",
        "emails": [
            {"step": 1, "subject": "Clinic site check", "body": "Hi team, body 1."},
            {"step": 2, "subject": "Re: Clinic site check", "body": "Hi team, body 2."},
            {"step": 3, "subject": "Re: Clinic site check", "body": "Hi team, body 3."},
        ],
    }
    drafts, brief = _parse_llm_response(json.dumps(structured))
    assert len(drafts) == 3
    assert brief is not None
    assert brief["recommendation"] == "CONTACT"
    assert "dental" in brief["business_understanding"].lower()

    # 3. Legacy 3-item JSON list still works cleanly
    legacy = json.dumps(structured["emails"])
    legacy_drafts = _parse_llm_sequence(legacy)
    assert len(legacy_drafts) == 3

    # 4. DM script is conversational without formal email sign-offs
    lead = Lead(
        id=42,
        campaign_id=1,
        business_name="Studio North",
        normalized_name="studio north",
        niche_key="interior_design",
        city="Amsterdam",
        country_code="NL",
        timezone="Europe/Amsterdam",
        source="overpass",
        source_ref="node/42",
    )
    dm = build_dm_script(lead)
    assert "Best," not in dm
    assert "Sincerely" not in dm
    assert "Studio North" in dm
    assert "Amsterdam" in dm


def test_email_domain_website_inference_and_bulk_delete(tmp_path: Path, monkeypatch) -> None:
    from sqlalchemy.orm import Session, sessionmaker
    from app.services.web_enricher import infer_website_from_email

    # Custom domain inferred cleanly with country compatibility
    assert infer_website_from_email("info@progressivedentistry.co.uk", country_code="GB") == (
        "https://progressivedentistry.co.uk",
        "progressivedentistry.co.uk",
    )
    # Free & ISP webmail ignored
    assert infer_website_from_email("owner@gmail.com", country_code="US") == (None, None)
    assert infer_website_from_email("bolneyct_dental@btconnect.com", country_code="GB") == (None, None)
    # Country TLD mismatch rejected
    assert infer_website_from_email("info@officegym.lt", country_code="US") == (None, None)

    # Bulk delete permanently removes sequences and skips their leads
    db_file = tmp_path / "bulk.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()

    eng = create_db_engine(db_url)
    cfg = Settings(_env_file=None, database_url=db_url, app_env="test")
    init_db(target_engine=eng, settings=cfg)

    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    with SessionLocal() as db:
        camp = Campaign(
            name="Test Bulk",
            country_code="GB",
            city="London",
            city_preset_key="gb_london",
            timezone="Europe/London",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()
        lead_ids = []
        seq_ids = []
        for idx in (1, 2):
            lead = Lead(
                campaign_id=camp.id,
                business_name=f"Irrelevant Brand {idx}",
                normalized_name=f"irrelevant brand {idx}",
                niche_key="dentist",
                city="London",
                country_code="GB",
                timezone="Europe/London",
                source="overpass",
                source_ref=f"node/bulk-{idx}",
                status="qualified",
                need_score=80,
                need_bucket="hot",
            )
            db.add(lead)
            db.flush()
            contact = Contact(
                lead_id=lead.id,
                email=f"hi@brand{idx}.co.uk",
                local_part="hi",
                domain=f"brand{idx}.co.uk",
                source="website",
                verification_status="valid",
                is_primary=True,
            )
            db.add(contact)
            db.flush()
            seq = Sequence(
                campaign_id=camp.id,
                lead_id=lead.id,
                contact_id=contact.id,
                state="draft",
                current_step=1,
                max_steps=3,
            )
            db.add(seq)
            db.flush()
            db.add(
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=contact.id,
                    direction="out",
                    step=1,
                    subject="Hello",
                    body="Test body for bulk delete.",
                    status="draft",
                )
            )
            lead_ids.append(lead.id)
            seq_ids.append(seq.id)
        db.commit()

    app = create_app()

    def _override_db():
        with SessionLocal() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    client = TestClient(app)

    resp = client.post(
        "/sequences/bulk-discard",
        json={"sequence_ids": seq_ids, "delete_permanently": True},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["deleted"] == 2
    assert body["processed"] == 2

    with SessionLocal() as db:
        for sid in seq_ids:
            assert db.get(Sequence, sid) is None
        for lid in lead_ids:
            assert db.get(Lead, lid).status == "skipped"


def test_dashboard_password_gate(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "supersecret123")
    get_settings.cache_clear()

    app = create_app()
    client = TestClient(app)

    # /health stays open for cloud health checks
    assert client.get("/health").status_code == 200
    # Dashboard & API require login
    assert client.get("/").status_code == 401
    assert client.get("/campaigns").status_code == 401
    # Wrong password rejected
    assert client.post("/auth/login", json={"password": "wrong"}).status_code == 401
    # Correct password sets cookie and unlocks
    assert client.post("/auth/login", json={"password": "supersecret123"}).status_code == 200
    assert client.get("/").status_code == 200
    get_settings.cache_clear()


def test_whatsapp_verifier_and_business_specialty() -> None:
    from app.services.copywriter import infer_business_specialty, lint_draft
    from app.services.whatsapp_verifier import (
        classify_phone_for_whatsapp,
        evaluate_lead_free_channels,
        extract_whatsapp_number_from_html,
    )

    # 1. Explicit WhatsApp link in HTML
    assert (
        extract_whatsapp_number_from_html('<a href="https://wa.me/971501234567">Chat</a>')
        == "971501234567"
    )

    # 2. UK mobile (+44 7...) is WhatsApp-capable; UK London landline (020...) is dropped
    uk_mob = classify_phone_for_whatsapp("07700 900123", "GB")
    assert uk_mob.whatsapp_capable is True
    assert uk_mob.e164_digits == "447700900123"

    uk_landline = classify_phone_for_whatsapp("020 7946 0958", "GB")
    assert uk_landline.whatsapp_capable is False
    assert uk_landline.status == "landline_no_whatsapp"

    # 3. UAE mobile (050...) vs Dubai landline (04...)
    ae_mob = classify_phone_for_whatsapp("050 456 7890", "AE")
    assert ae_mob.whatsapp_capable is True
    assert ae_mob.e164_digits == "971504567890"

    ae_landline = classify_phone_for_whatsapp("+971 4 333 1122", "AE")
    assert ae_landline.whatsapp_capable is False

    # 4. US toll-free rejected; unverified US +1 office line is NOT falsely marked WhatsApp-capable
    assert classify_phone_for_whatsapp("1-800-555-1212", "US").whatsapp_capable is False
    us_unverified = classify_phone_for_whatsapp("(512) 480-9911", "US")
    assert us_unverified.whatsapp_capable is False
    assert us_unverified.status == "us_ca_office_unverified"
    # Explicit verified wa.me link for a US number IS confirmed WhatsApp-capable
    us_verified = classify_phone_for_whatsapp("(512) 480-9911", "US", explicit_wa_digits="15124809911")
    assert us_verified.whatsapp_capable is True
    assert us_verified.status == "verified_link"

    # 5. Non-WhatsApp landline number is dropped from lead.phone automatically
    lead_landline = Lead(
        campaign_id=1,
        business_name="Soho Clinic",
        normalized_name="soho clinic",
        niche_key="dentist",
        city="London",
        country_code="GB",
        timezone="Europe/London",
        phone="020 7946 0958",
        normalized_phone="02079460958",
        source="overpass",
        source_ref="node/88",
    )
    ch = evaluate_lead_free_channels(lead_landline)
    assert ch["whatsapp_capable"] is False
    assert lead_landline.phone is None
    assert lead_landline.metadata_json["dropped_non_whatsapp_phone"] == "020 7946 0958"

    # 6. True business specialty inferred from name rather than wrong campaign niche
    barber = Lead(
        campaign_id=1,
        business_name="Kutting Edge Barber & Beauty Salon",
        normalized_name="kutting edge barber and beauty salon",
        niche_key="med_spa",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        source="overpass",
        source_ref="node/89",
    )
    assert "barber" in infer_business_specialty(barber, "Med-Spas & Aesthetics Clinics").lower()

    # 7. Marketing-guru preaching phrases fail lint_draft
    guru_body = (
        "Hi team,\n\n"
        "I build websites that help you start owning the digital experience rather than renting space on a platform.\n\n"
        "Best,\nMhide\nWeb Developer\n\n"
        "If this isn't relevant, just reply 'no' and I won't reach out again."
    )
    assert lint_draft(1, "Quick note", guru_body).passed is False


def test_stale_claim_recovery_and_auto_approve_clean_drafts(tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from sqlalchemy.orm import Session, sessionmaker
    from app.services.autopilot import _auto_approve_clean_drafts
    from app.services.scheduler import recover_stale_sending_claims

    db_file = tmp_path / "auto_send.db"
    db_url = f"sqlite:///{db_file}"
    eng = create_db_engine(db_url)
    cfg = Settings(_env_file=None, database_url=db_url, app_env="test", dry_run=True)
    init_db(target_engine=eng, settings=cfg)

    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    now = datetime.now(timezone.utc)
    clean_body = (
        "Hi Harbor Dental team,\n\n"
        "I'm an independent web developer and tried opening your clinic site, but it returned an error page on my end. "
        "I wanted to flag it in case you weren't aware.\n\n"
        "Would you be open to discussing a simple replacement?\n\n"
        "Best,\nMhide\nWeb Developer\n\n"
        "If this isn't relevant, just reply 'no' and I won't reach out again."
    )

    with SessionLocal() as db:
        camp = Campaign(
            name="London — Dentists",
            country_code="GB",
            city="London",
            city_preset_key="gb_london",
            timezone="Europe/London",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()

        def _make_seq(idx: int, name: str, email: str, ver_status: str, rec: str, bucket: str = "hot", msg_status: str = "draft", sent_at=None):
            lead = Lead(
                campaign_id=camp.id,
                business_name=name,
                normalized_name=name.lower(),
                niche_key="dentist",
                city="London",
                country_code="GB",
                timezone="Europe/London",
                source="overpass",
                source_ref=f"node/auto-{idx}",
                status="qualified",
                need_score=85 if bucket == "hot" else 10,
                need_bucket=bucket,
                metadata_json={"outreach_brief": {"recommendation": rec}},
            )
            db.add(lead)
            db.flush()
            contact = Contact(
                lead_id=lead.id,
                email=email,
                local_part=email.split("@")[0],
                domain=email.split("@")[1],
                source="website",
                verification_status=ver_status,
                is_primary=True,
            )
            db.add(contact)
            db.flush()
            seq = Sequence(
                campaign_id=camp.id,
                lead_id=lead.id,
                contact_id=contact.id,
                state="draft" if msg_status == "draft" else "approved",
                current_step=1,
                max_steps=3,
            )
            db.add(seq)
            db.flush()
            msg = Message(
                sequence_id=seq.id,
                lead_id=lead.id,
                contact_id=contact.id,
                direction="out",
                step=1,
                subject="Quick heads-up about your site",
                body=clean_body,
                status=msg_status,
                sent_at=sent_at,
            )
            db.add(msg)
            return seq, msg

        seq_clean, _ = _make_seq(1, "Harbor Dental Clinic", "info@harbordental.co.uk", "valid", "CONTACT")
        seq_skip, _ = _make_seq(2, "Good Site Dental", "info@goodsitedental.co.uk", "valid", "SKIP")
        seq_unver, _ = _make_seq(3, "Unverified Clinic", "info@unverclinic.co.uk", "unverified", "CONTACT")
        seq_flag, _ = _make_seq(4, "Foreign TLD Clinic", "info@clinic.de", "valid", "CONTACT")
        _seq_stuck, msg_stuck = _make_seq(
            5, "Stuck Send Clinic", "info@stuckclinic.co.uk", "valid", "CONTACT",
            msg_status="sending", sent_at=now - timedelta(minutes=25),
        )
        db.commit()

        # Stale sending claim resets cleanly to approved
        assert recover_stale_sending_claims(db, now_utc=now, stale_after_minutes=10) == 1
        db.refresh(msg_stuck)
        assert msg_stuck.status == "approved"
        assert msg_stuck.sent_at is None

        # Only the clean, valid, CONTACT, zero-danger-flag draft is auto-approved
        assert _auto_approve_clean_drafts(db) == 1
        db.refresh(seq_clean)
        db.refresh(seq_skip)
        db.refresh(seq_unver)
        db.refresh(seq_flag)
        assert seq_clean.state == "approved"
        assert seq_skip.state == "draft"
        assert seq_unver.state == "draft"
        assert seq_flag.state == "draft"


def test_two_way_cloud_sync_snapshot_merge(tmp_path: Path) -> None:
    import copy
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import select
    from sqlalchemy.orm import Session, sessionmaker
    from app.services.sync_store import export_full_snapshot, import_full_snapshot

    src_url = f"sqlite:///{tmp_path / 'src.db'}"
    dst_url = f"sqlite:///{tmp_path / 'dst.db'}"
    src_eng = create_db_engine(src_url)
    dst_eng = create_db_engine(dst_url)
    init_db(target_engine=src_eng, settings=Settings(_env_file=None, database_url=src_url, app_env="test"))
    init_db(target_engine=dst_eng, settings=Settings(_env_file=None, database_url=dst_url, app_env="test"))

    SrcSession = sessionmaker(bind=src_eng, autoflush=False, autocommit=False, class_=Session)
    DstSession = sessionmaker(bind=dst_eng, autoflush=False, autocommit=False, class_=Session)

    with SrcSession() as sdb:
        camp = Campaign(
            name="Austin — Dentists",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
            sources_json=["overpass", "search_api"],
            daily_cap=15,
            review_mode=True,
        )
        sdb.add(camp)
        sdb.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Austin Smile Studio",
            normalized_name="austin smile studio",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            source="overpass",
            source_ref="node/sync-1",
            status="sent",
            need_score=85,
            need_bucket="hot",
        )
        sdb.add(lead)
        sdb.flush()
        sdb.add(WebsiteAudit(lead_id=lead.id, need_score=85, reasons_json=["No website listed"]))
        contact = Contact(
            lead_id=lead.id,
            email="hello@austinsmile.com",
            local_part="hello",
            domain="austinsmile.com",
            source="website",
            verification_status="valid",
            is_primary=True,
        )
        sdb.add(contact)
        sdb.flush()
        seq = Sequence(
            campaign_id=camp.id,
            lead_id=lead.id,
            contact_id=contact.id,
            state="active",
            current_step=2,
            max_steps=3,
        )
        sdb.add(seq)
        sdb.flush()
        sdb.add(
            Message(
                sequence_id=seq.id,
                lead_id=lead.id,
                contact_id=contact.id,
                direction="out",
                step=1,
                subject="Austin Smile Studio",
                body="Sent body.",
                status="sent",
                rfc_message_id="<sent-001@gmail.com>",
            )
        )
        sdb.commit()
        snap = export_full_snapshot(sdb)

    assert len(snap["campaigns"]) == 1
    assert len(snap["leads"]) == 1

    with DstSession() as ddb:
        r1 = import_full_snapshot(ddb, snap, sync_settings=True)
        assert r1["campaigns_added"] == 1
        assert r1["leads_added"] == 1
        assert r1["contacts_added"] == 1
        assert r1["sequences_synced"] == 1
        assert r1["messages_synced"] == 1

        # Re-importing the exact same snapshot creates ZERO duplicates
        r2 = import_full_snapshot(ddb, snap, sync_settings=True)
        assert r2["campaigns_added"] == 0
        assert r2["leads_added"] == 0
        assert r2["contacts_added"] == 0
        assert r2["messages_synced"] == 0
        assert r2["messages_updated"] == 0

        stale_seq = ddb.get(Sequence, seq.id)
        stale_msg = ddb.execute(
            select(Message).where(
                Message.sequence_id == seq.id,
                Message.step == 1,
                Message.direction == "out",
            )
        ).scalar_one()
        stale_seq.current_step = 2
        stale_seq.next_send_at = None
        stale_msg.status = "approved"
        stale_msg.sent_at = None
        ddb.add(
            Message(
                sequence_id=seq.id,
                lead_id=lead.id,
                contact_id=contact.id,
                direction="out",
                step=2,
                subject="Follow-up",
                body="Stale local follow-up.",
                status="approved",
            )
        )
        ddb.commit()

        with SrcSession() as sdb:
            cloud_seq = sdb.get(Sequence, seq.id)
            cloud_seq.current_step = 3
            cloud_seq.next_send_at = datetime.now(timezone.utc) + timedelta(days=4)
            cloud_campaign = sdb.execute(select(Campaign)).scalar_one()
            cloud_campaign.status = "archived"
            cloud_campaign.last_scan_at = datetime.now(timezone.utc)
            cloud_contact = sdb.execute(select(Contact)).scalar_one()
            cloud_contact.verification_status = "bounced"
            cloud_contact.email_status = "BOUNCED"
            cloud_msg = sdb.execute(
                select(Message).where(
                    Message.sequence_id == seq.id,
                    Message.step == 1,
                    Message.direction == "out",
                )
            ).scalar_one()
            cloud_msg.status = "sent"
            cloud_msg.sent_at = datetime.now(timezone.utc)
            sdb.add(
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=contact.id,
                    direction="out",
                    step=2,
                    subject="Follow-up",
                    body="Cloud sent follow-up.",
                    status="sent",
                    rfc_message_id="<sent-002@gmail.com>",
                    sent_at=datetime.now(timezone.utc),
                )
            )
            sdb.add(
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=contact.id,
                    direction="out",
                    step=3,
                    subject="Final follow-up",
                    body="Cloud approved final follow-up.",
                    status="approved",
                )
            )
            sdb.commit()
            progressed_snapshot = export_full_snapshot(sdb)

        progress = import_full_snapshot(ddb, progressed_snapshot)
        assert progress["sequences_synced"] == 1
        assert progress["messages_updated"] == 2
        assert progress["messages_synced"] == 1
        assert progress["campaigns_updated"] == 1
        assert progress["contacts_updated"] == 1

        synced_seq = ddb.get(Sequence, seq.id)
        synced_campaign = ddb.execute(select(Campaign)).scalar_one()
        synced_contact = ddb.execute(select(Contact)).scalar_one()
        assert synced_seq.current_step == 3
        assert synced_seq.next_send_at is not None
        assert synced_campaign.status == "archived"
        assert synced_campaign.last_scan_at is not None
        assert synced_contact.verification_status == "bounced"
        assert synced_contact.email_status == "BOUNCED"
        synced_messages = {
            message.step: message
            for message in ddb.execute(
                select(Message).where(Message.sequence_id == seq.id)
            ).scalars()
        }
        assert synced_messages[1].status == "sent"
        assert synced_messages[1].sent_at is not None
        assert synced_messages[2].status == "sent"
        assert synced_messages[2].body == "Cloud sent follow-up."
        assert synced_messages[3].status == "approved"

        stale_snapshot = copy.deepcopy(snap)
        stale_snapshot["leads"][0]["sequence"]["current_step"] = 2
        stale_snapshot["leads"][0]["sequence"]["messages"][0]["status"] = "approved"
        import_full_snapshot(ddb, stale_snapshot)
        ddb.refresh(synced_seq)
        ddb.refresh(synced_campaign)
        ddb.refresh(synced_contact)
        ddb.refresh(synced_messages[1])
        assert synced_seq.current_step == 3
        assert synced_campaign.status == "archived"
        assert synced_contact.verification_status == "bounced"
        assert synced_messages[1].status == "sent"

        replay = import_full_snapshot(ddb, progressed_snapshot)
        assert replay["sequences_synced"] == 0
        assert replay["messages_synced"] == 0
        assert replay["messages_updated"] == 0


def test_email_open_tracking_pixel_and_telegram_alerts(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import datetime, timedelta, timezone
    import httpx
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session, sessionmaker

    import app.db as app_db
    import app.main as app_main
    from app.adapters.base import OutgoingEmail
    from app.adapters.gmail_smtp import GmailSMTPAdapter
    from app.config import Settings, get_settings
    from app.db import create_db_engine, init_db
    from app.models import Campaign, Contact, Lead, Message
    from app.services.open_tracker import (
        build_open_pixel_token,
        build_open_pixel_url,
        build_tracked_html_body,
        verify_open_pixel_token,
    )
    from app.services.telegram_notifier import detect_and_save_chat_id, send_telegram_alert

    db_url = f"sqlite:///{tmp_path / 'open_track_tg.db'}"
    eng = create_db_engine(db_url)
    init_db(target_engine=eng, settings=Settings(_env_file=None, database_url=db_url, app_env="test"))
    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("DASHBOARD_PASSWORD", "supersecret123")
    get_settings.cache_clear()

    def _override_db():
        with SessionCls() as s:
            yield s

    now = datetime.now(timezone.utc)
    with SessionCls() as db:
        camp = Campaign(
            name="Austin — Fitness",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="gym_fitness",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Fire Athlete Boot Camp",
            normalized_name="fire athlete boot camp",
            niche_key="gym_fitness",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            social_url="https://instagram.com/fireathlete",
            source="overpass",
            source_ref="node/open-1",
            status="sent",
            need_score=85,
            need_bucket="hot",
        )
        db.add(lead)
        db.flush()
        contact = Contact(
            lead_id=lead.id,
            email="fireathletefitness@gmail.com",
            local_part="fireathletefitness",
            domain="gmail.com",
            source="search",
            verification_status="valid",
            is_primary=True,
        )
        db.add(contact)
        db.flush()
        msg_just_sent = Message(
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject="Fire Athlete Boot Camp",
            body="Hi there,\n\nQuick note.",
            status="sent",
            sent_at=now - timedelta(seconds=5),
        )
        msg_ready = Message(
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject="Fire Athlete Boot Camp",
            body="Hi there,\n\nQuick note.",
            status="sent",
            sent_at=now - timedelta(minutes=3),
        )
        db.add_all([msg_just_sent, msg_ready])
        db.commit()
        lead_id = lead.id
        just_sent_id = msg_just_sent.id
        ready_msg_id = msg_ready.id

    # Verify HMAC token signing + multipart HTML pixel wrapper
    cfg = get_settings()
    tok_just = build_open_pixel_token(just_sent_id, settings=cfg)
    tok_ready = build_open_pixel_token(ready_msg_id, settings=cfg)
    assert verify_open_pixel_token(f"{tok_ready}.gif", settings=cfg) == ready_msg_id
    assert verify_open_pixel_token("999-000000000000.gif", settings=cfg) is None

    pixel_url = build_open_pixel_url(ready_msg_id, settings=cfg)
    html_wrapped = build_tracked_html_body("Hi team,\n\nLine two.", pixel_url)
    mime_msg, _ = GmailSMTPAdapter(settings=cfg)._build_message(
        OutgoingEmail(
            to_email="fireathletefitness@gmail.com",
            subject="Fire Athlete Boot Camp",
            body="Hi team,\n\nLine two.",
            from_email="mhide.dev@gmail.com",
            from_name="Mhide",
            html_body=html_wrapped,
        )
    )
    assert mime_msg.is_multipart() is True
    assert f"/t/o/{tok_ready}.gif" in mime_msg.as_string()

    test_app = app_main.create_app()
    test_app.dependency_overrides[app_db.get_db] = _override_db

    with TestClient(test_app) as client:
        # Dashboard is protected, while /t/o/*.gif tracking pixel is public
        assert client.get("/overview").status_code == 401

        # Immediate gateway prefetch (<35s after send) returns GIF 200 OK but is NOT counted as a human open
        r_prefetch = client.get(
            f"/t/o/{tok_just}.gif",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 5.1; rv:11.0) Gecko Firefox/11.0 (via ggpht.com GoogleImageProxy)"},
        )
        assert r_prefetch.status_code == 200
        assert r_prefetch.headers["content-type"] == "image/gif"
        with SessionCls() as db:
            assert int((db.get(Lead, lead_id).metadata_json or {}).get("email_opens") or 0) == 0

        # Gmail proxy fetch (>120s after send) logs honestly as Gmail (Proxy) with human_opens=0 so Sent-folder previews never fake-alert
        r_open = client.get(
            f"/t/o/{tok_ready}.gif",
            headers={"User-Agent": "Mozilla/5.0 (via ggpht.com GoogleImageProxy)"},
        )
        assert r_open.status_code == 200
        with SessionCls() as db:
            meta = db.get(Lead, lead_id).metadata_json or {}
            assert meta["email_opens"] == 1
            assert meta["human_opens"] == 0
            assert meta["last_open_client"] == "Gmail (Proxy)"

        # Authenticate and verify /assistant/hit-list surfaces opened leads honestly
        assert client.post("/auth/login", json={"password": "supersecret123"}).status_code == 200
        hl_resp = client.get("/assistant/hit-list?limit=5")
        assert hl_resp.status_code == 200
        hl_items = hl_resp.json()
        assert len(hl_items) == 1
        assert hl_items[0]["email_opens"] == 1
        assert hl_items[0]["last_open_client"] == "Gmail (Proxy)"

    # Mocked Telegram detect_and_save_chat_id + send_telegram_alert
    sent_payloads: list[dict] = []

    def _mock_tg(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "client_finder101_bot"}})
        if request.url.path.endswith("/getUpdates"):
            return httpx.Response(
                200,
                json={"ok": True, "result": [{"message": {"chat": {"id": 987654321, "first_name": "Mhide"}}}]},
            )
        if request.url.path.endswith("/sendMessage"):
            import json as _json

            sent_payloads.append(_json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})
        return httpx.Response(404)

    transport = httpx.MockTransport(_mock_tg)
    tg_cfg = Settings(_env_file=None, app_env="test", telegram_bot_token="12345:FAKE_TOKEN")
    with SessionCls() as db:
        det = detect_and_save_chat_id(db, settings=tg_cfg, transport=transport)
        assert det["ok"] is True
        assert det["chat_id"] == "987654321"
        assert det["bot_username"] == "client_finder101_bot"

        ok = send_telegram_alert("<b>Test Alert</b>", db=db, settings=tg_cfg, transport=transport)
        assert ok is True
        assert len(sent_payloads) == 1
        assert sent_payloads[0]["chat_id"] == "987654321"


def test_email_ownership_bot_challenge_and_location_lint() -> None:
    import asyncio
    from app.adapters.base import CopyContext
    from app.adapters.llm import TemplateCopywriter
    from app.models import Lead
    from app.services.copywriter import lint_draft
    from app.services.scanner import (
        analyze_html,
        audit_lead_website,
        get_lead_quality_flags,
        is_email_plausibly_owned_by_lead,
    )

    # 1. Competitor domain mismatch blocked; matching brand Gmail allowed
    dental = Lead(
        id=77,
        campaign_id=1,
        business_name="Family and Cosmetic Dental Care",
        normalized_name="family and cosmetic dental care",
        niche_key="dentist",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        website_url="https://theaustindentist.com/",
        root_domain="theaustindentist.com",
        source="overpass",
        source_ref="node/77",
    )
    assert is_email_plausibly_owned_by_lead(dental, "info@koladentistry.com", source="search") is False
    assert is_email_plausibly_owned_by_lead(dental, "info@theaustindentist.com", source="website") is True
    flags = get_lead_quality_flags(dental, recipient_email="info@koladentistry.com")
    assert any(f["level"] == "danger" and "Mismatch" in f["label"] for f in flags)

    barber = Lead(
        id=78,
        campaign_id=1,
        business_name="Kutting Edge Barber & Beauty Salon",
        normalized_name="kutting edge barber and beauty salon",
        niche_key="salon_spa",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        source="overpass",
        source_ref="node/78",
    )
    assert is_email_plausibly_owned_by_lead(barber, "kuttingedgebbs@gmail.com", source="search") is True
    assert is_email_plausibly_owned_by_lead(barber, "randomplumber99@gmail.com", source="search") is False

    # 2. Cloudflare challenge screen skipped cleanly (never flagged dead); .business.site scored hot 90
    cf_res = analyze_html(
        "<html><head><title>Just a moment...</title></head><body>Verify you are human</body></html>",
        final_url="https://familyallergyatx.com/",
        http_status=200,
        ssl_valid=True,
        ssl_error=None,
    )
    assert cf_res.need_bucket == "skip"
    assert cf_res.is_parked_or_dead is False

    dead_gmb = Lead(
        id=79,
        campaign_id=1,
        business_name="La Piccola Casa",
        normalized_name="la piccola casa",
        niche_key="med_spa",
        city="Dubai",
        country_code="AE",
        timezone="Asia/Dubai",
        website_url="https://lapiccolacasasalon.business.site/",
        root_domain="business.site",
        source="overpass",
        source_ref="node/79",
    )
    gmb_res = asyncio.run(audit_lead_website(dead_gmb))
    assert gmb_res.need_score == 90
    assert gmb_res.need_bucket == "hot"

    # 3. Fake location claim ("based in Toronto") fails lint; all 3 steps stay 0-link clean
    assert (
        lint_draft(
            1,
            "Quick note",
            "Hi there,\n\nI am a web developer based in Toronto looking at local roofers.\n\nBest,\nMhide\n\nIf this isn't relevant, just reply 'no' and I won't reach out again.",
        ).passed
        is False
    )

    ctx = CopyContext(
        business_name="La Piccola Casa",
        niche_label="Hair Salons & Day Spas",
        city="Dubai",
        country_code="AE",
        need_score=90,
        audit_reasons=["Listed website uses Google's discontinued .business.site domain"],
        website_url="https://lapiccolacasasalon.business.site/",
        mobile_pagespeed_score=None,
        brand_summary=None,
        sender_name="Mhide",
        sender_title="Web Developer",
        sender_portfolio_url="https://mhidedev.netlify.app/",
    )
    drafts = asyncio.run(TemplateCopywriter().generate_sequence(ctx))
    for d in drafts:
        res = lint_draft(d.step, d.subject, d.body)
        assert res.link_count == 0
        assert res.passed is True


def test_owner_finder_consistency_verifier_hot_open_escalation_and_analytics(
    tmp_path: Path, monkeypatch
) -> None:
    from datetime import datetime, timedelta, timezone
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session, sessionmaker

    import app.db as app_db
    import app.main as app_main
    from app.adapters.base import CopyContext, DraftEmail
    from app.adapters.llm import _check_drafts_consistency
    from app.config import Settings, get_settings
    from app.db import create_db_engine, init_db
    from app.models import Campaign, Contact, Lead, Message, Sequence
    from app.services.copywriter import infer_business_specialty, lint_draft, match_relevant_project_proof
    from app.services.open_tracker import build_open_pixel_token, classify_open_user_agent_detailed
    from app.services.owner_finder import extract_decision_maker_name

    # 1. Owner / Doctor name extraction (high precision, zero false role names)
    assert extract_decision_maker_name("Right Choice Roofing", emails=["frank@rightchoice.ca"]) == "Frank"
    assert extract_decision_maker_name("Oak Dental", emails=["checkin@oakdental.com"], text_blobs=["Meet Dr. Sarah Jenkins, DDS"]) == "Dr. Jenkins"
    assert extract_decision_maker_name("Smilepod", emails=["reception@smilepod.co.uk", "concierge@perfectdrs.com"]) is None

    # 2. La Piccola Casa URL specialty fix + consistency verifier + "missing out on" lint ban
    lpc = Lead(
        id=99,
        campaign_id=1,
        business_name="La Piccola Casa",
        normalized_name="la piccola casa",
        niche_key="med_spa",
        city="Dubai",
        country_code="AE",
        timezone="Asia/Dubai",
        website_url="https://lapiccolacasasalon.business.site/",
        social_url="https://instagram.com/lpc_salon",
        source="overpass",
        source_ref="node/99",
    )
    spec = infer_business_specialty(lpc, "Med-Spas & Aesthetics Clinics")
    assert "salon" in spec.lower()
    assert "Noa Spa" in (match_relevant_project_proof(spec) or "")

    assert (
        lint_draft(
            2,
            "Re: Radia Beauty",
            "Since the site is down, your clients are likely missing out on seeing your menu and hours. Want a quick outline?",
        ).passed
        is False
    )

    bad_cross_draft = [
        DraftEmail(
            step=1,
            subject="La Piccola Casa website",
            body="Hi there,\n\nI was looking at your clinic in Dubai and noticed your broken link. Want a quick outline?\n\nBest,\nMhide\nWeb Developer\n\nIf this isn't relevant, just reply 'no' and I won't reach out again.",
        )
    ]
    ctx = CopyContext(
        business_name="La Piccola Casa",
        niche_label="Med-Spas & Aesthetics Clinics",
        city="Dubai",
        country_code="AE",
        need_score=90,
        audit_reasons=["Broken .business.site link"],
        website_url="https://lapiccolacasasalon.business.site/",
        mobile_pagespeed_score=None,
        brand_summary=None,
        sender_name="Mhide",
        sender_title="Web Developer",
        sender_portfolio_url="",
        inferred_specialty=spec,
    )
    probs = _check_drafts_consistency(bad_cross_draft, ctx)
    assert any("clinic" in p.lower() for p in probs)

    # 3. Apple Mail Privacy Auto-Proxy & Gmail ImageProxy detection vs non-proxy Hot-Open Escalation
    assert classify_open_user_agent_detailed("Mozilla/5.0") == ("Apple Mail (Auto-Proxy)", True)
    assert classify_open_user_agent_detailed("Mozilla/5.0 (via ggpht.com GoogleImageProxy)") == ("Gmail (Proxy)", True)
    assert classify_open_user_agent_detailed("Microsoft Outlook 16.0") == ("Outlook", False)

    db_url = f"sqlite:///{tmp_path / 'hot_open.db'}"
    eng = create_db_engine(db_url)
    init_db(target_engine=eng, settings=Settings(_env_file=None, database_url=db_url, app_env="test"))
    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    def _override_db():
        with SessionCls() as s:
            yield s

    now = datetime.now(timezone.utc)
    far_future = now + timedelta(days=4)
    with SessionCls() as db:
        camp = Campaign(
            name="Dubai — Salons",
            country_code="AE",
            city="Dubai",
            timezone="Asia/Dubai",
            niche_key="salon_spa",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="La Piccola Casa",
            normalized_name="la piccola casa",
            niche_key="salon_spa",
            city="Dubai",
            country_code="AE",
            timezone="Asia/Dubai",
            source="overpass",
            source_ref="node/lpc-1",
            status="sent",
            need_score=90,
            need_bucket="hot",
        )
        db.add(lead)
        db.flush()
        ct = Contact(
            lead_id=lead.id,
            email="lapiccolacasadxb@gmail.com",
            local_part="lapiccolacasadxb",
            domain="gmail.com",
            source="search",
            verification_status="valid",
            is_primary=True,
        )
        db.add(ct)
        db.flush()
        seq = Sequence(
            campaign_id=camp.id,
            lead_id=lead.id,
            contact_id=ct.id,
            state="active",
            current_step=2,
            max_steps=3,
            next_send_at=far_future,
        )
        db.add(seq)
        db.flush()
        m1 = Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=ct.id,
            direction="out",
            step=1,
            subject="La Piccola Casa website",
            body="Sent body.",
            status="sent",
            sent_at=now - timedelta(hours=2),
        )
        db.add(m1)
        db.commit()
        msg_id = m1.id
        seq_id = seq.id
        lead_id = lead.id

    tok = build_open_pixel_token(msg_id, settings=get_settings())
    test_app = app_main.create_app()
    test_app.dependency_overrides[app_db.get_db] = _override_db

    with TestClient(test_app) as client:
        # 2 confirmed non-proxy Outlook opens escalate next_send_at forward (<48h instead of 4 days!)
        client.get(f"/t/o/{tok}.gif", headers={"User-Agent": "Microsoft Outlook 16.0"})
        client.get(f"/t/o/{tok}.gif", headers={"User-Agent": "Microsoft Outlook 16.0"})
        with SessionCls() as db:
            updated_seq = db.get(Sequence, seq_id)
            updated_lead = db.get(Lead, lead_id)
            assert updated_lead.metadata_json["hot_opener"] is True
            nxt = updated_seq.next_send_at
            if nxt.tzinfo is None:
                nxt = nxt.replace(tzinfo=timezone.utc)
            assert nxt < far_future

        perf = client.get("/analytics/performance")
        assert perf.status_code == 200
        assert perf.json()["campaigns"][0]["leads_opened"] == 1

        seed = client.post(
            "/mail/deliverability-check",
            json={"seed_email": "seedtest@example.com", "include_open_pixel": True},
        )
        assert seed.status_code == 200
        assert seed.json()["success"] is True


def test_portfolio_matcher_typo_guard_multichannel_and_safe_deletes(tmp_path) -> None:
    """Verify 9-site smart portfolio matcher, email typo guard, 4-channel scripts, delivered/bounced filters, language override & FK-safe deletes."""
    from fastapi.testclient import TestClient

    from app.config import Settings
    from app.db import create_db_engine, init_db
    from app.main import create_app
    from app.models import Campaign, Contact, Lead, Message, SendLog, Sequence
    from app.services.copywriter import approve_sequence
    from app.services.normalization import detect_email_typo_reason, normalize_email
    from app.services.portfolio_matcher import match_portfolio_project

    # 1. Smart 9-site portfolio matcher — attaches ONLY when genuinely relevant, else None
    assert match_portfolio_project(niche_key="salon_spa", business_name="Glow Spa").key == "noa_spa"
    assert match_portfolio_project(niche_key="clinic", business_name="Apex Eye Clinic").key == "spanish_eye_clinic"
    assert match_portfolio_project(niche_key="med_spa", business_name="Aura Cosmetic Surgery").key == "dubai_cosmetic_surgery"
    assert match_portfolio_project(niche_key="boutique_hotel", business_name="Villa Azul").key == "olaverve"
    assert match_portfolio_project(niche_key="roofer_contractor", business_name="Prime Renovations").key == "house_of_limo"
    assert match_portfolio_project(niche_key="restaurant", business_name="Sweet Cupcake Bakery").key == "lolas"
    assert match_portfolio_project(niche_key="restaurant", business_name="City Kitchen", is_mobile_app_pitch=True).key == "foodcourt"
    assert match_portfolio_project(niche_key="accountant", business_name="Carter Tax Partners") is None
    assert match_portfolio_project(niche_key="law_firm", business_name="Bennett Legal LLP") is None

    # 2. Email typo & internal-space rejection
    assert normalize_email("cordova@gmail. com") is None
    assert detect_email_typo_reason("cordova@gmail. com") is not None
    assert detect_email_typo_reason("info@gmial.com") is not None
    assert detect_email_typo_reason("owner@realclinic.com") is None

    # 3. API tests: multichannel scripts, language override, delivered/bounced filter, conversion memory, typo block, FK-safe delete
    from app import db as app_db
    from app.config import get_settings

    db_file = tmp_path / "mhide_upgrades.db"
    cfg = Settings(
        database_url=f"sqlite:///{db_file}",
        app_env="test",
        dry_run=True,
        autopilot_enabled=False,
    )
    engine = create_db_engine(cfg.database_url)
    init_db(engine)

    from sqlalchemy.orm import sessionmaker
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _override_db():
        with SessionCls() as session:
            yield session

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _override_db
    client = TestClient(app)

    with SessionCls() as db:
        camp = Campaign(name="Paris Hair", niche_key="salon_spa", city="Paris", country_code="FR", timezone="Europe/Paris")
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Atelier Lumiere",
            normalized_name="atelier lumiere",
            niche_key="salon_spa",
            city="Paris",
            country_code="FR",
            timezone="Europe/Paris",
            phone="+33612345678",
            source="overpass",
            source_ref="node/777",
        )
        db.add(lead)
        db.flush()
        bad_contact = Contact(
            lead_id=lead.id,
            email="owner@gmial.com",
            local_part="owner",
            domain="gmial.com",
            source="test",
            verification_status="unverified",
            is_primary=True,
        )
        db.add(bad_contact)
        db.flush()
        seq = Sequence(campaign_id=camp.id, lead_id=lead.id, contact_id=bad_contact.id, state="draft")
        db.add(seq)
        db.flush()
        m1 = Message(
            sequence_id=seq.id, lead_id=lead.id, contact_id=bad_contact.id,
            direction="out", step=1, subject="Idée site Atelier",
            body="Bonjour Atelier,\n\nPetite question.\n\nIf this isn't relevant, just reply 'no' and I won't reach out again.",
            status="draft", dry_run=False,
        )
        m2 = Message(
            sequence_id=seq.id, lead_id=lead.id, contact_id=bad_contact.id,
            direction="out", step=2, subject="Bounce test",
            body="Test body", status="bounced", error_message="550 5.1.1 Address not found", dry_run=False,
        )
        db.add_all([m1, m2])
        db.flush()
        db.add(SendLog(log_date="2026-12-30", event_type="bounce", campaign_id=camp.id, lead_id=lead.id, message_id=m2.id, detail="bounce"))
        db.commit()
        camp_id, lead_id, seq_id, m2_id = camp.id, lead.id, seq.id, m2.id

        # Approval must reject typo email
        try:
            approve_sequence(db, seq_id)
            raise AssertionError("Expected typo email approval to raise ValueError")
        except ValueError as exc:
            assert "typo" in str(exc).lower()

    # Multichannel localized endpoint (automatic detection: Paris FR + NO portfolio link unless requested)
    mc = client.get(f"/assistant/leads/{lead_id}/multichannel")
    assert mc.status_code == 200
    data = mc.json()
    assert data["language_code"] == "fr"
    assert data["detected_language"] == "French"
    assert 0 <= data["confidence_score"] <= 100
    assert data["detection_reason"]
    assert data["matched_portfolio"] is None
    mc_with_port = client.get(f"/assistant/leads/{lead_id}/multichannel?include_portfolio=true")
    assert mc_with_port.status_code == 200
    assert mc_with_port.json()["matched_portfolio"]["key"] == "noa_spa"
    assert "Bonjour" in data["whatsapp_message"]
    assert "instagram_dm" in data and "facebook_message" in data and "email_body" in data

    # Automatic 5-tier language detection checks (no blind country-only lock)
    from app.services.research_intelligence import detect_communication_language
    # Doha with Arabic website copy -> Arabic (website beats country default!)
    qa_ar = detect_communication_language(country_code="QA", city="Doha", page_text="مرحباً بكم في عيادتنا في الدوحة لخدمات التجميل والعناية بالبشرة والحجز المباشر")
    assert qa_ar["code"] == "ar" and qa_ar["confidence_score"] >= 85
    # Doha with no website copy -> safe English fallback
    qa_fb = detect_communication_language(country_code="QA", city="Doha")
    assert qa_fb["code"] == "en" and "Doha" in qa_fb["detection_reason"]
    # Kuala Lumpur with Malay website copy -> Malay
    my_ms = detect_communication_language(country_code="MY", city="Kuala Lumpur", page_text="Selamat datang. Perkhidmatan kami di Kuala Lumpur. Hubungi kami untuk tempahan.")
    assert my_ms["code"] == "ms"
    # Social profile signal overrides country fallback when website is absent
    soc_de = detect_communication_language(country_code="US", city="New York", social_text="Willkommen in unserer Praxis. Termine und Leistungen online buchen.")
    assert soc_de["code"] == "de" and soc_de["source"] == "social_profile"

    # Delivered / bounced filters & bounce_error exposure
    bounced_resp = client.get("/drafts?state=bounced")
    assert bounced_resp.status_code == 200
    bounced_rows = bounced_resp.json()
    assert len(bounced_rows) == 1
    assert bounced_rows[0]["bounce_error"] == "550 5.1.1 Address not found"
    assert client.get("/drafts/counts").json()["bounced"] == 1

    # Conversion memory uses actual DB rows
    cm = client.get("/analytics/conversion-memory")
    assert cm.status_code == 200
    assert cm.json()["totals"]["bounced"] == 1

    # FK-safe inbox delete (with SendLog pointing to m2_id)
    del_msg = client.delete(f"/inbox/{m2_id}")
    assert del_msg.status_code == 200 and del_msg.json()["deleted"] is True

    # FK-safe bulk discard delete_permanently
    bd = client.post("/sequences/bulk-discard", json={"sequence_ids": [seq_id], "delete_permanently": True})
    assert bd.status_code == 200 and bd.json()["deleted"] == 1

    # FK-safe campaign delete
    dc = client.delete(f"/campaigns/{camp_id}")
    assert dc.status_code == 200 and dc.json()["deleted"] is True












