"""Phase 1 foundation tests: config safety, DB schema/WAL/constraints, presets, and API."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import Base, create_db_engine, get_db_diagnostics, init_db
from app.models import (
    AppSetting,
    Campaign,
    Contact,
    Lead,
    Message,
    SendLog,
    Sequence,
    SuppressionEntry,
    WebsiteAudit,
)
from app.presets import (
    INTERNATIONAL_CITIES,
    NICHES,
    get_city_preset,
    get_niche_preset,
    get_timezone_for_city,
    list_presets,
)


def test_config_safe_defaults_for_gmail() -> None:
    cfg = Settings(_env_file=None)
    assert cfg.dry_run is True
    assert cfg.review_mode is True
    assert cfg.is_gmail_address is True
    assert cfg.default_daily_cap == 15
    assert cfg.hard_daily_ceiling == 30
    assert cfg.effective_daily_cap(100) == 30
    assert cfg.effective_daily_cap(10) == 10
    assert cfg.effective_daily_cap(0) == 1
    assert cfg.bounce_rate_pause_threshold == 0.10
    assert cfg.bounce_min_sent_sample == 20


def test_config_custom_domain_higher_ceiling() -> None:
    cfg = Settings(
        _env_file=None,
        sender_email="hello@mhide.dev",
        max_custom_domain_daily_cap=50,
    )
    assert cfg.is_gmail_address is False
    assert cfg.hard_daily_ceiling == 50
    assert cfg.effective_daily_cap(80) == 50


def test_config_rejects_invalid_windows() -> None:
    with pytest.raises(ValueError, match="Send window"):
        Settings(
            _env_file=None,
            send_window_start_hour=14,
            send_window_start_minute=0,
            send_window_end_hour=10,
            send_window_end_minute=0,
        )
    with pytest.raises(ValueError, match="MIN_SEND_DELAY_SECONDS"):
        Settings(
            _env_file=None,
            min_send_delay_seconds=500,
            max_send_delay_seconds=100,
        )


def test_sqlite_wal_tables_and_seeded_settings(tmp_path: Path) -> None:
    db_file = tmp_path / "test_outreach.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    cfg = Settings(_env_file=None, database_url=url)
    init_db(target_engine=eng, settings=cfg)

    diag = get_db_diagnostics(eng)
    assert diag["dialect"] == "sqlite"
    assert diag["journal_mode"].lower() == "wal"
    assert diag["foreign_keys"] is True

    expected_tables = {
        "campaigns",
        "leads",
        "website_audits",
        "contacts",
        "sequences",
        "messages",
        "suppression_list",
        "send_logs",
        "settings",
    }
    assert expected_tables.issubset(set(inspect(eng).get_table_names()))
    assert diag["table_counts"]["settings"] >= 10

    # Calling init_db twice must be idempotent
    init_db(target_engine=eng, settings=cfg)
    assert get_db_diagnostics(eng)["table_counts"]["settings"] == diag["table_counts"]["settings"]


def test_orm_relationships_constraints_and_cascades(tmp_path: Path) -> None:
    db_file = tmp_path / "rel.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    cfg = Settings(_env_file=None, database_url=url)
    init_db(target_engine=eng, settings=cfg)

    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)
    with SessionCls() as db:
        campaign = Campaign(
            name="Austin Dentists",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        db.add(campaign)
        db.flush()

        lead = Lead(
            campaign_id=campaign.id,
            business_name="Bright Smile Dental",
            normalized_name="bright smile dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            website_url="http://brightsmile.example",
            root_domain="brightsmile.example",
            source="overpass",
            source_ref="node/123456",
            status="qualified",
            need_score=82,
            need_bucket="hot",
        )
        db.add(lead)
        db.flush()

        audit = WebsiteAudit(
            lead_id=lead.id,
            reachable=True,
            has_https=False,
            need_score=82,
            reasons_json=["No HTTPS", "Slow mobile load"],
        )
        contact = Contact(
            lead_id=lead.id,
            email="hello@brightsmile.example",
            local_part="hello",
            domain="brightsmile.example",
            source="website",
            contact_type="generic",
            syntax_valid=True,
            mx_valid=True,
            verification_status="valid",
            is_primary=True,
        )
        db.add_all([audit, contact])
        db.flush()

        seq = Sequence(
            lead_id=lead.id,
            campaign_id=campaign.id,
            contact_id=contact.id,
            state="draft",
        )
        db.add(seq)
        db.flush()

        msg = Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject="Quick note on Bright Smile's site",
            body="Hi team, noticed a couple quick fixes...",
            status="draft",
            dry_run=True,
        )
        sup = SuppressionEntry(
            value="blocked@example.com",
            entry_type="email",
            reason="unsubscribe",
        )
        log = SendLog(
            log_date="2026-12-20",
            event_type="dry_run_sent",
            campaign_id=campaign.id,
            lead_id=lead.id,
            message_id=msg.id,
            detail="Simulated send",
        )
        db.add_all([msg, sup, log])
        db.commit()

        # Duplicate (source, source_ref) must be rejected
        dup_lead = Lead(
            campaign_id=campaign.id,
            business_name="Duplicate Smile",
            normalized_name="duplicate smile",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            source="overpass",
            source_ref="node/123456",
        )
        db.add(dup_lead)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Duplicate suppression entry must be rejected
        db.add(
            SuppressionEntry(
                value="blocked@example.com",
                entry_type="email",
                reason="manual",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Deleting campaign cascades to leads, audits, contacts, sequences, messages
        camp_to_delete = db.get(Campaign, campaign.id)
        assert camp_to_delete is not None
        db.delete(camp_to_delete)
        db.commit()

        assert db.query(Lead).count() == 0
        assert db.query(WebsiteAudit).count() == 0
        assert db.query(Contact).count() == 0
        assert db.query(Sequence).count() == 0
        assert db.query(Message).count() == 0
        assert db.query(AppSetting).count() >= 10


def test_presets_have_valid_timezones_and_bboxes() -> None:
    assert len(INTERNATIONAL_CITIES) >= 20
    assert len(NICHES) >= 10

    for city in INTERNATIONAL_CITIES.values():
        # Validates IANA timezone string
        ZoneInfo(city.timezone)
        south, west, north, east = city.bbox
        assert south < north
        assert west < east
        assert city.country_code != "NG"

    for niche in NICHES.values():
        assert len(niche.osm_tags) >= 1
        for k, v in niche.osm_tags:
            assert k and v

    assert get_city_preset("gb_london") is not None
    assert get_niche_preset("dentist") is not None
    assert get_timezone_for_city("US", "Austin") == "America/Chicago"
    assert get_timezone_for_city("ZZ", "Nowhere") is None

    serialized = list_presets()
    assert len(serialized["cities"]) == len(INTERNATIONAL_CITIES)
    assert len(serialized["niches"]) == len(NICHES)


def test_health_and_presets_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "api.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("SENDER_EMAIL", "mhide.dev@gmail.com")
    monkeypatch.setenv("DEFAULT_DAILY_CAP", "15")
    get_settings.cache_clear()

    import app.db as app_db
    import app.main as app_main

    test_engine = create_db_engine(f"sqlite:///{db_file}")
    monkeypatch.setattr(app_db, "engine", test_engine)
    monkeypatch.setattr(app_main, "init_db", lambda: init_db(target_engine=test_engine))
    monkeypatch.setattr(
        app_main, "get_db_diagnostics", lambda: get_db_diagnostics(target_engine=test_engine)
    )

    client = TestClient(app_main.create_app())
    with client:
        res = client.get("/health")
        assert res.status_code == 200
        data = res.json()
        assert data["status"] == "ok"
        assert data["dry_run"] is True
        assert data["review_mode"] is True
        assert data["is_gmail_address"] is True
        assert data["effective_daily_cap"] == 15
        assert data["database"]["journal_mode"].lower() == "wal"

        presets_res = client.get("/presets")
        assert presets_res.status_code == 200
        presets_data = presets_res.json()
        assert any(c["key"] == "us_austin" for c in presets_data["cities"])
        assert any(n["key"] == "law_firm" for n in presets_data["niches"])

    get_settings.cache_clear()
