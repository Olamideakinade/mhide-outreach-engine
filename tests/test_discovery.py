"""Phase 2 tests: normalization, Overpass adapter/failover/cache, dedup, suppression, and API."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import LeadSourceAdapter, RawLead
from app.adapters.nominatim import NominatimAdapter, parse_nominatim_items
from app.adapters.overpass import (
    OverpassAdapter,
    build_overpass_query,
    parse_overpass_elements,
)
from app.config import Settings, get_settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, DeletedLead, Lead, SendLog, SuppressionEntry
from app.services.discovery import DiscoverySummary, run_discovery
from app.services.normalization import (
    extract_root_domain,
    is_suppressed,
    normalize_business_name,
    normalize_email,
    normalize_phone,
    split_website_and_social,
)


def _make_session(tmp_path: Path) -> Session:
    db_file = tmp_path / "disc.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    cfg = Settings(_env_file=None, database_url=url)
    init_db(target_engine=eng, settings=cfg)
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)()


def test_normalization_helpers() -> None:
    assert normalize_business_name("Smith & Sons Dental, LLC.") == "smith and sons dental"
    assert normalize_business_name("Mayfair Law Pty Ltd") == "mayfair law"

    assert normalize_phone("+1 (512) 555-0199") == "15125550199"
    assert normalize_phone("512-555-0199; 512-555-0100") == "5125550199"
    assert normalize_phone("12345") is None

    assert extract_root_domain("www.brightsmile.co.uk") == "brightsmile.co.uk"
    assert extract_root_domain("book.clinic.com.au") == "clinic.com.au"
    assert extract_root_domain("sub.example.com") == "example.com"

    # Regular domain
    site, root, social = split_website_and_social("example-clinic.com")
    assert site == "https://example-clinic.com"
    assert root == "example-clinic.com"
    assert social is None

    # Social link stored in website field gets reclassified to social_url
    site, root, social = split_website_and_social("https://www.instagram.com/glowmedspa")
    assert site is None
    assert root is None
    assert social == "https://www.instagram.com/glowmedspa"

    # Linktree counts as social/link-in-bio, not a real brand website
    site, root, social = split_website_and_social("https://linktr.ee/austinsmile")
    assert site is None
    assert social == "https://linktr.ee/austinsmile"

    assert normalize_email("mailto:Hello@Brand.com?subject=Hi") == "hello@brand.com"
    assert normalize_email("bad-email-value") is None


def test_overpass_query_builder_and_element_parser() -> None:
    q_broad = build_overpass_query(
        bbox=(30.13, -97.94, 30.52, -97.56),
        osm_tags=(("amenity", "dentist"), ("healthcare", "dentist")),
        limit=25,
        prefer_contactable=False,
    )
    assert "[out:json]" in q_broad
    assert 'nwr["amenity"="dentist"]["name"](30.13,-97.94,30.52,-97.56);' in q_broad
    assert 'nwr["healthcare"="dentist"]["name"](30.13,-97.94,30.52,-97.56);' in q_broad
    assert "out center tags 50;" in q_broad

    q_contact = build_overpass_query(
        bbox=(30.13, -97.94, 30.52, -97.56),
        osm_tags=(("amenity", "dentist"),),
        limit=25,
        prefer_contactable=True,
    )
    assert 'nwr["amenity"="dentist"]["name"]["website"](30.13,-97.94,30.52,-97.56);' in q_contact

    elements = [
        {"type": "node", "id": 1, "tags": {"amenity": "dentist"}},  # no name -> skipped
        {
            "type": "node",
            "id": 2,
            "lat": 51.5,
            "lon": -0.1,
            "tags": {
                "name": "Soho Dental Care",
                "contact:website": "http://www.sohodental.co.uk",
                "contact:email": "Info@SohoDental.co.uk",
                "contact:phone": "+44 20 7946 0958",
                "addr:housenumber": "12",
                "addr:street": "Wardour Street",
                "addr:city": "London",
                "addr:postcode": "W1D 6QE",
            },
        },
        {
            "type": "way",
            "id": 3,
            "center": {"lat": 51.51, "lon": -0.12},
            "tags": {
                "name": "Glow IG Studio",
                "website": "https://instagram.com/glowigstudio",
            },
        },
    ]

    parsed = parse_overpass_elements(
        elements,
        niche_key="dentist",
        city="London",
        country_code="GB",
        timezone="Europe/London",
        limit=10,
    )
    assert len(parsed) == 2
    first = parsed[0]
    assert first.source_ref == "node/2"
    assert first.business_name == "Soho Dental Care"
    assert first.website_url == "http://www.sohodental.co.uk"
    assert first.email == "info@sohodental.co.uk"
    assert first.address == "12 Wardour Street, London, W1D 6QE"
    assert first.metadata["lat"] == 51.5

    second = parsed[1]
    assert second.website_url is None
    assert second.social_url == "https://instagram.com/glowigstudio"


def test_overpass_mirror_failover_and_caching(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if "mirror1" in str(request.url):
            return httpx.Response(429, text="rate limited")
        payload = {
            "elements": [
                {
                    "type": "node",
                    "id": 99,
                    "tags": {"name": "Mayfair Smile", "email": "hello@mayfairsmile.co.uk"},
                }
            ]
        }
        return httpx.Response(200, json=payload)

    adapter = OverpassAdapter(
        mirrors=("https://mirror1.example/api", "https://mirror2.example/api"),
        cache_dir=tmp_path / "cache",
        transport=httpx.MockTransport(handler),
    )

    first = asyncio.run(
        adapter.discover(
            city="London",
            country_code="GB",
            timezone="Europe/London",
            niche_key="dentist",
            bbox=(51.4, -0.2, 51.6, 0.05),
            limit=10,
            use_cache=True,
        )
    )
    assert len(first) == 1
    assert first[0].business_name == "Mayfair Smile"
    initial_calls = len(calls)
    assert initial_calls in (2, 4)  # contactable query (+ broad fallback since < 5 hits)

    # Second call with same query hits disk cache (no extra HTTP requests)
    second = asyncio.run(
        adapter.discover(
            city="London",
            country_code="GB",
            timezone="Europe/London",
            niche_key="dentist",
            bbox=(51.4, -0.2, 51.6, 0.05),
            limit=10,
            use_cache=True,
        )
    )
    assert len(second) == 1
    assert len(calls) == initial_calls


class _FakeAdapter(LeadSourceAdapter):
    name = "fake"

    def __init__(self, items: list[RawLead]) -> None:
        self.items = items

    async def discover(self, **kwargs) -> list[RawLead]:
        return list(self.items)


def test_discovery_dedup_suppression_and_contact_creation(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="Austin Dentists",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        db.add(camp)
        db.add(
            SuppressionEntry(
                value="blocked-clinic.com", entry_type="domain", reason="unsubscribe"
            )
        )
        db.commit()

        assert is_suppressed(db, domain="www.blocked-clinic.com") is True
        assert is_suppressed(db, email="owner@blocked-clinic.com") is True
        assert is_suppressed(db, email="hello@clean.com") is False

        batch = [
            RawLead(
                source="overpass",
                source_ref="node/1",
                business_name="Austin Bright Dental LLC",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                phone="+1 (512) 555-0101",
                website_url="https://www.austinbright.com",
                email="hello@austinbright.com",
            ),
            # Duplicate by root domain
            RawLead(
                source="overpass",
                source_ref="node/2",
                business_name="Bright Dental South",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                website_url="http://austinbright.com/south",
            ),
            # Duplicate by phone
            RawLead(
                source="overpass",
                source_ref="node/3",
                business_name="Downtown Tooth Studio",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                phone="1-512-555-0101",
            ),
            # Duplicate by normalized name + city
            RawLead(
                source="overpass",
                source_ref="node/4",
                business_name="Austin Bright Dental",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
            ),
            # Suppressed domain
            RawLead(
                source="overpass",
                source_ref="node/5",
                business_name="Blocked Clinic",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                website_url="https://blocked-clinic.com",
            ),
            # Social-only no-website lead (valid hot prospect!)
            RawLead(
                source="overpass",
                source_ref="node/6",
                business_name="Congress Smile Bar",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                website_url="https://instagram.com/congresssmilebar",
                phone="+1 512 555 0202",
            ),
        ]

        summary = asyncio.run(
            run_discovery(db, camp.id, adapters=[_FakeAdapter(batch)])
        )
        assert summary.fetched == 6
        assert summary.inserted == 2
        assert summary.duplicates_skipped == 3
        assert summary.suppressed_skipped == 1
        assert summary.with_website == 1
        assert summary.no_website == 1
        assert summary.social_only == 1
        assert summary.with_email == 1

        # Running again with same batch skips everything already stored
        summary2 = asyncio.run(
            run_discovery(db, camp.id, adapters=[_FakeAdapter(batch)])
        )
        assert summary2.inserted == 0
        assert summary2.duplicates_skipped == 5
        assert summary2.suppressed_skipped == 1

        assert db.query(Lead).count() == 2
        assert db.query(Contact).count() == 1
        assert db.query(SendLog).filter_by(event_type="scan").count() == 2
        db.refresh(camp)
        assert camp.last_scan_at is not None
    finally:
        db.close()


def test_discovery_skips_leads_explicitly_deleted_by_source_ref(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="Austin Dentists",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        db.add(camp)
        db.add(DeletedLead(source="overpass", source_ref="node/deleted-1"))
        db.commit()

        raw_lead = RawLead(
            source="overpass",
            source_ref="node/deleted-1",
            business_name="Deleted Dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
        )
        summary = asyncio.run(
            run_discovery(db, camp.id, adapters=[_FakeAdapter([raw_lead])])
        )

        assert summary.inserted == 0
        assert summary.duplicates_skipped == 1
        assert db.query(Lead).count() == 0
    finally:
        db.close()


def test_campaign_and_discovery_api_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "api_disc.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    monkeypatch.setenv("DATABASE_URL", url)
    get_settings.cache_clear()

    import app.db as app_db
    import app.main as app_main

    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)

    def _override_db():
        db = SessionCls()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(app_db, "engine", eng)
    monkeypatch.setattr(app_main, "init_db", lambda: init_db(target_engine=eng))
    monkeypatch.setattr(app_main, "get_db_diagnostics", lambda: {"dialect": "sqlite"})

    async def _fake_run_discovery(db, campaign_id, *, limit=50, use_cache=True):
        camp = db.get(Campaign, campaign_id)
        if camp is None:
            raise ValueError(f"Campaign {campaign_id} not found.")
        lead = Lead(
            campaign_id=campaign_id,
            business_name="Thames Law Partners",
            normalized_name="thames law partners",
            niche_key=camp.niche_key,
            city=camp.city,
            country_code=camp.country_code,
            timezone=camp.timezone,
            website_url="https://thameslaw.co.uk",
            root_domain="thameslaw.co.uk",
            source="overpass",
            source_ref="node/777",
        )
        db.add(lead)
        db.commit()
        return DiscoverySummary(
            campaign_id=campaign_id,
            sources_used=["overpass"],
            fetched=1,
            inserted=1,
            with_website=1,
        )

    monkeypatch.setattr(app_main, "run_discovery", _fake_run_discovery)

    app = app_main.create_app()
    app.dependency_overrides[app_db.get_db] = _override_db

    with TestClient(app) as client:
        create_res = client.post(
            "/campaigns",
            json={
                "city_preset_key": "gb_london",
                "niche_key": "law_firm",
                "daily_cap": 99,  # must clamp to Gmail safe ceiling (30)
            },
        )
        assert create_res.status_code == 201
        camp = create_res.json()
        assert camp["city"] == "London"
        assert camp["timezone"] == "Europe/London"
        assert camp["daily_cap"] == 30

        disc_res = client.post(f"/campaigns/{camp['id']}/discover", json={"limit": 20})
        assert disc_res.status_code == 200
        assert disc_res.json()["inserted"] == 1

        leads_res = client.get(f"/campaigns/{camp['id']}/leads?has_website=true")
        assert leads_res.status_code == 200
        leads = leads_res.json()
        assert len(leads) == 1
        assert leads[0]["root_domain"] == "thameslaw.co.uk"

        empty_res = client.get(f"/campaigns/{camp['id']}/leads?has_website=false")
        assert empty_res.status_code == 200
        assert empty_res.json() == []

        list_res = client.get("/campaigns")
        assert list_res.status_code == 200
        assert list_res.json()[0]["lead_count"] == 1

    get_settings.cache_clear()


def test_nominatim_parser_adapter_and_cache(tmp_path: Path) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json=[
                {"osm_type": "node", "osm_id": 10, "name": "Dentist", "extratags": {}},
                {
                    "osm_type": "way",
                    "osm_id": 20,
                    "name": "East Austin Hotel",
                    "lat": "30.26",
                    "lon": "-97.72",
                    "address": {
                        "house_number": "1108",
                        "road": "East 6th Street",
                        "city": "Austin",
                        "state": "Texas",
                        "postcode": "78702",
                    },
                    "extratags": {
                        "website": "https://eastaustinhotel.com/",
                        "email": "Hello@EastAustinHotel.com",
                        "phone": "+1-737-205-8888",
                    },
                },
                {
                    "osm_type": "node",
                    "osm_id": 30,
                    "name": "South Congress Suites",
                    "extratags": {"website": "https://instagram.com/socosuites"},
                },
            ],
        )

    adapter = NominatimAdapter(
        cache_dir=tmp_path / "nom_cache",
        min_request_interval_seconds=0.0,
        transport=httpx.MockTransport(handler),
    )

    first = asyncio.run(
        adapter.discover(
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            niche_key="boutique_hotel",
            bbox=(30.13, -97.94, 30.52, -97.56),
            limit=10,
            use_cache=True,
        )
    )
    assert len(first) == 2  # generic "Dentist" skipped
    assert first[0].business_name == "East Austin Hotel"
    assert first[0].email == "hello@eastaustinhotel.com"
    assert first[0].address == "1108 East 6th Street, Austin, Texas, 78702"
    assert first[1].website_url is None
    assert first[1].social_url == "https://instagram.com/socosuites"
    assert len(calls) == 2  # "hotel", "boutique hotel"

    second = asyncio.run(
        adapter.discover(
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            niche_key="boutique_hotel",
            bbox=(30.13, -97.94, 30.52, -97.56),
            limit=10,
            use_cache=True,
        )
    )
    assert len(second) == 2
    assert len(calls) == 2  # served cleanly from disk cache
