"""Tests for Review Pain Mining, Live Buyer-Intent Radar, Public Audit Pages, and Zero-Cap Mission."""

from __future__ import annotations

import asyncio

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, get_db
from app.main import create_app
from app.models import Campaign, Lead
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
