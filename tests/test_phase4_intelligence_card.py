"""Phase 4 tests: Cached AI Business Intelligence Card (caching, invalidation, separation, Gemini enrichment)."""

from __future__ import annotations

import asyncio
import json

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Lead, WebsiteAudit
from app.services.intelligence_card import (
    get_cached_intelligence_card,
    invalidate_intelligence_card,
    refresh_intelligence_card,
)


def _setup_db(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'phase4.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    return SessionCls


def test_dossier_cache_hit_and_invalidation_on_change(tmp_path) -> None:
    SessionCls = _setup_db(tmp_path)
    with SessionCls() as db:
        camp = Campaign(name="London Salons", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Velvet Brow Studio",
            normalized_name="velvet brow studio",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            social_url="https://www.fresha.com/a/velvet-brow",
            identity_status="VERIFIED",
            source="overpass",
            source_ref="n/41",
            metadata_json={"marketplace_platform": "Fresha", "google_rating": 4.9, "google_review_count": 88},
        )
        db.add(lead)
        db.commit()

        # First call builds & caches
        card1, hit1 = get_cached_intelligence_card(db, lead)
        assert hit1 is False
        assert card1["source_mode"] == "evidence_only"
        assert "confirmed_facts" in card1 and "ai_recommendations" in card1
        assert "Fresha" in card1["confirmed_facts"]["booking_and_contact_systems"]
        assert card1["ai_recommendations"]["recommended_service"].startswith("Independent branded website")
        # Missing website double-check listed transparently as uncertainty
        assert card1["confirmed_facts"]["uncertainties_and_missing"]

        # Second call hits Postgres/SQLite cache identically
        card2, hit2 = get_cached_intelligence_card(db, lead)
        assert hit2 is True
        assert card2["source_hash"] == card1["source_hash"]

        # Mutating business evidence invalidates hash automatically
        lead.website_url = "https://velvetbrow.co.uk"
        lead.audit = WebsiteAudit(
            lead_id=lead.id,
            final_url="https://velvetbrow.co.uk",
            website_status="WORKING",
            has_https=True,
            has_mobile_viewport=True,
            has_contact_form=True,
            has_booking_cta=True,
            opportunity_type="WELL_BUILT_WEBSITE",
            reachable=True,
        )
        db.commit()
        card3, hit3 = get_cached_intelligence_card(db, lead)
        assert hit3 is False
        assert card3["source_hash"] != card1["source_hash"]
        assert card3["ai_recommendations"]["skip_recommended"] is True

        # Explicit invalidate helper marks stale -> rebuilds on next read
        invalidate_intelligence_card(lead)
        db.commit()
        card4, hit4 = get_cached_intelligence_card(db, lead)
        assert hit4 is False
        assert card4["stale"] is False


def test_optional_gemini_enrichment_and_malformed_json_safety(tmp_path) -> None:
    SessionCls = _setup_db(tmp_path)
    with SessionCls() as db:
        camp = Campaign(name="Paris Bistro", niche_key="restaurant", city="Paris", country_code="FR", timezone="Europe/Paris")
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Bistro Marais",
            normalized_name="bistro marais",
            niche_key="restaurant",
            city="Paris",
            country_code="FR",
            timezone="Europe/Paris",
            source="overpass",
            source_ref="n/42",
        )
        db.add(lead)
        db.commit()

        # Valid Gemini response enriches recommendations while keeping confirmed_facts untouched
        def ok_handler(_req: httpx.Request) -> httpx.Response:
            payload = {
                "candidates": [{
                    "content": {
                        "parts": [{
                            "text": json.dumps({
                                "what_they_do_summary": "Independent neighborhood bistro in Paris.",
                                "target_customers_refined": "Local diners and weekend visitors.",
                                "why_service_is_relevant": "A simple mobile-first site makes menus and table enquiries easy to find.",
                                "additional_uncertainty": None,
                            })
                        }]
                    }
                }]
            }
            return httpx.Response(200, json=payload)

        card_ok = asyncio.run(
            refresh_intelligence_card(db, lead, use_gemini=True, transport=httpx.MockTransport(ok_handler))
        )
        assert card_ok["source_mode"] == "gemini_enriched"
        assert "Local diners" in card_ok["ai_recommendations"]["target_customers_refined"]
        assert card_ok["confirmed_facts"]["business_name"] == "Bistro Marais"

        # Malformed Gemini output gracefully falls back to evidence_only (never crashes!)
        def bad_handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "NOT VALID JSON{{{"}]}}]})

        card_bad = asyncio.run(
            refresh_intelligence_card(db, lead, use_gemini=True, transport=httpx.MockTransport(bad_handler))
        )
        assert card_bad["source_mode"] == "evidence_only"
        assert card_bad["confirmed_facts"]["business_name"] == "Bistro Marais"


def test_intelligence_api_endpoints_and_multichannel_integration(tmp_path) -> None:
    SessionCls = _setup_db(tmp_path)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    with SessionCls() as db:
        camp = Campaign(name="Austin", niche_key="plumber", city="Austin", country_code="US", timezone="America/Chicago")
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Lone Star Plumbing",
            normalized_name="lone star plumbing",
            niche_key="plumber",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            phone="+15125550199",
            source="overpass",
            source_ref="n/43",
        )
        db.add(lead)
        db.commit()
        lead_id = lead.id

    r1 = client.get(f"/leads/{lead_id}/intelligence")
    assert r1.status_code == 200 and r1.json()["cache_hit"] is False
    r2 = client.get(f"/leads/{lead_id}/intelligence")
    assert r2.status_code == 200 and r2.json()["cache_hit"] is True
    mc = client.get(f"/assistant/leads/{lead_id}/multichannel")
    assert mc.status_code == 200
    assert mc.json()["intelligence_cache_hit"] is True
    assert mc.json()["intelligence_card"]["source_hash"] == r1.json()["source_hash"]
    ref = client.post(f"/leads/{lead_id}/intelligence/refresh?use_gemini=false")
    assert ref.status_code == 200 and ref.json()["cache_hit"] is False
