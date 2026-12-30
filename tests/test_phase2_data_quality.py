"""Phase 2 (P0.3) tests: business name/URL quality, duplicate & multi-branch separation, website states."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Lead
from app.services.data_quality import (
    detect_invalid_business_name,
    find_duplicate_groups,
    has_distinct_street_number,
    is_non_business_document_url,
    map_website_discovery_state,
)
from app.services.discovery import _DedupState, _is_name_city_collision_duplicate


def test_invalid_business_names_and_document_urls_preserve_real_short_brands() -> None:
    # Real short brand must NOT be flagged
    assert detect_invalid_business_name("GUHR", city="Berlin", website_url="https://guhr-steuerberatung.de/") is None
    assert detect_invalid_business_name("Noa Spa", city="Abu Dhabi", website_url="https://noaspa.ae/") is None

    # Nav labels, years, ultra-short fragments, keyword-only SEO titles, PDFs
    assert detect_invalid_business_name("Home", city="Mexico City") is not None
    assert detect_invalid_business_name("CONTENTS", city="Berlin") is not None
    assert detect_invalid_business_name("Homepage", city="Berlin") is not None
    assert detect_invalid_business_name("Untitled", city="Mexico City") is not None
    assert detect_invalid_business_name("2025", city="Sydney") is not None
    assert detect_invalid_business_name("Uh", city="Mexico City") is not None
    assert detect_invalid_business_name("Austin Real Estate", city="Austin") is not None
    assert detect_invalid_business_name("Klempner Berlin", city="Berlin") is not None
    assert detect_invalid_business_name("Real Estate Agent Sydney", city="Sydney") is not None

    assert is_non_business_document_url("https://cdn.heyzine.com/files/uploaded/v3/abc.pdf")[0] is True
    assert is_non_business_document_url("https://wetransfer.com/")[0] is True
    assert is_non_business_document_url("https://img1.wsimg.com/blobby/go/x/downloads/Handbook.pdf")[0] is True
    assert is_non_business_document_url("https://noaspa.ae/")[0] is False


def test_website_discovery_state_never_conflates_timeout_or_waf_with_no_website() -> None:
    assert map_website_discovery_state(
        website_url="https://x.com", website_status="BOT_PROTECTED", existence_status="UNKNOWN"
    ) == "WEBSITE_RESTRICTED"
    assert map_website_discovery_state(
        website_url="https://x.com", website_status="CONNECTION_TIMEOUT", existence_status="UNKNOWN"
    ) == "WEBSITE_TIMEOUT"
    assert map_website_discovery_state(
        website_url="https://x.com", website_status="TEMPORARILY_UNAVAILABLE", existence_status="UNKNOWN"
    ) == "WEBSITE_UNAVAILABLE"
    assert map_website_discovery_state(
        website_url=None, website_status="NO_WEBSITE_FOUND", existence_status="NO_WEBSITE_FOUND", adequate_coverage=False
    ) == "WEBSITE_UNCONFIRMED"
    assert map_website_discovery_state(
        website_url=None, website_status="NO_WEBSITE_FOUND", existence_status="NO_WEBSITE_FOUND", adequate_coverage=True
    ) == "NO_WEBSITE_FOUND"


def test_multi_branch_protection_and_osm_nominatim_dedup() -> None:
    assert has_distinct_street_number("12 Main Street, London", "48 Main Street, London") is True
    assert has_distinct_street_number("Karnataka", "11th Main Road, Bengaluru, 560003") is False

    state = _DedupState()
    state.active_name_city[("dental 360", "bengaluru")] = [(None, "karnataka")]
    # Same business with region-only vs full address -> caught as duplicate!
    assert _is_name_city_collision_duplicate(state, ("dental 360", "bengaluru"), None, "11th main road") is True

    state2 = _DedupState()
    state2.active_name_city[("glow salon", "london")] = [(None, "12 high street")]
    # Clearly different street number -> legitimate separate branch!
    assert _is_name_city_collision_duplicate(state2, ("glow salon", "london"), None, "48 high street") is False

    state3 = _DedupState()
    state3.active_name_city[("apex clinic", "dubai")] = [("apex-a.ae", None)]
    # Different official root domains -> keep separate!
    assert _is_name_city_collision_duplicate(state3, ("apex clinic", "dubai"), "apex-b.ae", None) is False


def test_duplicate_and_data_quality_endpoints(tmp_path) -> None:
    db_file = tmp_path / "phase2.db"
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
        c = Campaign(name="Test", niche_key="dentist", city="Mumbai", country_code="IN", timezone="Asia/Kolkata")
        db.add(c)
        db.flush()
        db.add_all([
            Lead(campaign_id=c.id, business_name="Mera Dentist", normalized_name="mera dentist", niche_key="dentist", city="Mumbai", country_code="IN", timezone="Asia/Kolkata", address="Maharashtra", source="overpass", source_ref="n/1"),
            Lead(campaign_id=c.id, business_name="Mera Dentist", normalized_name="mera dentist", niche_key="dentist", city="Mumbai", country_code="IN", timezone="Asia/Kolkata", address="Road No 2, Mumbai", source="nominatim", source_ref="n/2"),
            Lead(campaign_id=c.id, business_name="Home", normalized_name="home", niche_key="dentist", city="Mumbai", country_code="IN", timezone="Asia/Kolkata", website_url="https://cdn.heyzine.com/doc.pdf", source="search_yep", source_ref="s/1"),
            Lead(campaign_id=c.id, business_name="Bright Smile", normalized_name="bright smile", niche_key="dentist", city="Mumbai", country_code="IN", timezone="Asia/Kolkata", address="10 Park Rd", source="overpass", source_ref="n/3"),
            Lead(campaign_id=c.id, business_name="Bright Smile", normalized_name="bright smile", niche_key="dentist", city="Mumbai", country_code="IN", timezone="Asia/Kolkata", address="99 Park Rd", source="overpass", source_ref="n/4"),
        ])
        db.commit()

        rep = find_duplicate_groups(db)
        by_key = {g["match_key"]: g for g in rep["groups"]}
        assert by_key["mera dentist @ mumbai"]["classification"] == "likely_duplicate"
        assert by_key["bright smile @ mumbai"]["classification"] == "possible_branches"

    dq = client.get("/leads/data-quality")
    assert dq.status_code == 200
    assert dq.json()["invalid_or_junk_count"] == 1
    assert dq.json()["invalid_or_junk_leads"][0]["business_name"] == "Home"

    dupes = client.get("/leads/duplicates")
    assert dupes.status_code == 200
    assert dupes.json()["total_groups"] == 2
