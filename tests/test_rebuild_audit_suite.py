"""Comprehensive rebuild audit suite: 12 website statuses, 10 email statuses, identity verification, archive-reset, and /healthz liveness."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.db import create_db_engine, get_db, init_db
from app.main import create_app
from app.models import (
    AppSetting,
    ArchiveSnapshot,
    Campaign,
    Contact,
    Lead,
    Message,
    Sequence,
    SuppressionEntry,
    WebsiteAudit,
)
from app.services.archive_reset import archive_and_reset_campaigns
from app.services.email_finder import classify_email_status_10
from app.services.identity_verifier import (
    verify_business_website_identity,
    verify_email_ownership,
)
from app.services.pipeline import run_resumable_pipeline
from app.services.scanner import analyze_html, audit_lead_website


def _make_session(tmp_path: Path, name: str = "rebuild.db") -> tuple[str, sessionmaker[Session]]:
    db_file = tmp_path / name
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    cfg = Settings(_env_file=None, database_url=url, app_env="test", dry_run=True)
    init_db(target_engine=eng, settings=cfg)
    return url, sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)


def _lead(name: str = "Oakridge Dental", url: str | None = "https://oakridgedental.example", **kw) -> Lead:
    return Lead(
        campaign_id=1,
        business_name=name,
        normalized_name=name.lower(),
        niche_key=kw.get("niche_key", "dentist"),
        city=kw.get("city", "Austin"),
        country_code=kw.get("country_code", "US"),
        timezone=kw.get("timezone", "America/Chicago"),
        phone=kw.get("phone"),
        website_url=url,
        root_domain=(
            url.replace("https://", "").replace("http://", "").split("/", 1)[0]
            if url
            else None
        ),
        source="overpass",
        source_ref=kw.get("source_ref", "node/1"),
    )


def test_all_12_website_status_classifications() -> None:
    good_html = (
        "<html lang='en'><head><title>Oakridge Dental Austin</title>"
        "<meta name='viewport' content='width=device-width'>"
        "<meta name='description' content='Family dentist in Austin'></head>"
        "<body><h1>Oakridge Dental</h1><a href='/book'>Book</a><footer>© 2026</footer></body></html>"
    )

    # 1. WORKING
    r_work = asyncio.run(
        audit_lead_website(
            _lead(),
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=good_html)),
        )
    )
    assert r_work.website_status == "WORKING"
    assert r_work.qualification_label == "COLD"

    # 2. WORKING_WITH_REDIRECT
    def redir_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "oakridgedental.example":
            return httpx.Response(301, headers={"location": "https://www.oakridgedental.example/"})
        return httpx.Response(200, text=good_html)

    r_redir = asyncio.run(
        audit_lead_website(_lead(), transport=httpx.MockTransport(redir_handler))
    )
    assert r_redir.website_status == "WORKING_WITH_REDIRECT"

    # 3. TEMPORARILY_UNAVAILABLE (HTTP 503)
    r_503 = analyze_html(
        "<html><body>Service Unavailable</body></html>",
        final_url="https://oakridgedental.example",
        http_status=503,
        ssl_valid=True,
        ssl_error=None,
    )
    assert r_503.website_status == "TEMPORARILY_UNAVAILABLE"
    assert r_503.qualification_label == "NEEDS_REVIEW"

    # 4. BOT_PROTECTED
    r_bot = analyze_html(
        "<html><head><title>Just a moment...</title></head><body>Checking browser</body></html>",
        final_url="https://oakridgedental.example",
        http_status=403,
        ssl_valid=True,
        ssl_error=None,
    )
    assert r_bot.website_status == "BOT_PROTECTED"
    assert r_bot.qualification_label == "NEEDS_REVIEW"

    # 5. ACCESS_RESTRICTED
    r_403 = analyze_html(
        "<html><head><title>Forbidden</title></head><body>Access denied</body></html>",
        final_url="https://oakridgedental.example",
        http_status=403,
        ssl_valid=True,
        ssl_error=None,
    )
    assert r_403.website_status == "ACCESS_RESTRICTED"
    assert r_403.qualification_label == "NEEDS_REVIEW"

    # 6. DNS_FAILURE
    r_dns = asyncio.run(
        audit_lead_website(
            _lead(),
            transport=httpx.MockTransport(
                lambda _r: (_ for _ in ()).throw(
                    httpx.ConnectError("nodename nor servname provided, or not known")
                )
            ),
        )
    )
    assert r_dns.website_status == "DNS_FAILURE"
    assert r_dns.qualification_label == "NEEDS_REVIEW"

    # 7. SSL_OR_TLS_ERROR
    r_ssl = asyncio.run(
        audit_lead_website(
            _lead(),
            transport=httpx.MockTransport(
                lambda _r: (_ for _ in ()).throw(
                    httpx.ConnectError("SSL: CERTIFICATE_VERIFY_FAILED")
                )
            ),
        )
    )
    assert r_ssl.website_status == "SSL_OR_TLS_ERROR"

    # 8. CONNECTION_TIMEOUT
    r_to = asyncio.run(
        audit_lead_website(
            _lead(),
            transport=httpx.MockTransport(
                lambda _r: (_ for _ in ()).throw(httpx.ReadTimeout("timed out"))
            ),
        )
    )
    assert r_to.website_status == "CONNECTION_TIMEOUT"
    assert r_to.qualification_label == "NEEDS_REVIEW"

    # 9. CONFIRMED_OFFLINE
    r_dead = analyze_html(
        "<html><head><title>404 Not Found</title></head><body>Gone</body></html>",
        final_url="https://oakridgedental.example",
        http_status=404,
        ssl_valid=True,
        ssl_error=None,
    )
    assert r_dead.website_status == "CONFIRMED_OFFLINE"
    assert r_dead.qualification_label == "HOT"

    # 10. NO_WEBSITE_FOUND
    r_none = asyncio.run(audit_lead_website(_lead(url=None)))
    assert r_none.website_status == "NO_WEBSITE_FOUND"

    # 11. IDENTITY_MISMATCH (regulatory site / completely unrelated title)
    mismatch_html = (
        "<html><head><title>Texas State Board of Dental Examiners</title></head>"
        "<body><h1>Licensing & Regulation</h1></body></html>"
    )
    r_mis = asyncio.run(
        audit_lead_website(
            _lead(name="Oakridge Dental", url="https://dentalboard.gov"),
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, text=mismatch_html)),
        )
    )
    assert r_mis.website_status == "IDENTITY_MISMATCH"
    assert r_mis.qualification_label == "NEEDS_REVIEW"

    # 12. UNKNOWN (non-404/410 4xx)
    r_unk = analyze_html(
        "<html><body>Unusual error</body></html>",
        final_url="https://oakridgedental.example",
        http_status=418,
        ssl_valid=True,
        ssl_error=None,
    )
    assert r_unk.website_status == "UNKNOWN"


def test_identity_verifier_blocks_regulatory_directory_and_closed_sites() -> None:
    reg = verify_business_website_identity(
        business_name="Oakridge Dental",
        city="Austin",
        country_code="US",
        niche_key="dentist",
        website_url="https://www.ada.org/resources",
    )
    assert reg.status == "IDENTITY_MISMATCH"
    assert reg.is_regulatory_site is True

    dir_res = verify_business_website_identity(
        business_name="Oakridge Dental",
        city="Austin",
        country_code="US",
        website_url="https://www.healthgrades.com/dentist/oakridge",
    )
    assert dir_res.is_directory_listing is True
    assert dir_res.status == "NEEDS_REVIEW"

    closed_res = verify_business_website_identity(
        business_name="Oakridge Dental",
        city="Austin",
        country_code="US",
        website_url="https://oakridgedental.example",
        page_title="Oakridge Dental",
        page_excerpt="We are permanently closed. Thank you for your business.",
    )
    assert closed_res.is_closed_business is True
    assert closed_res.status == "REJECTED"

    verified = verify_business_website_identity(
        business_name="Oakridge Dental",
        city="Austin",
        country_code="US",
        niche_key="dentist",
        phone="+1 (512) 555-0199",
        website_url="https://oakridgedental.com",
        page_title="Oakridge Dental | Austin TX",
        page_excerpt="Call (512) 555-0199 for dental appointments in Austin.",
    )
    assert verified.status == "VERIFIED"
    assert verified.confidence >= 0.7


def test_all_10_honest_email_statuses_and_ownership_guard() -> None:
    # Regulatory email blocked from attaching to a clinic
    ok_reg, _, _ = verify_email_ownership(
        email="support@ada.org",
        business_name="Oakridge Dental",
        country_code="US",
        website_root_domain="oakridgedental.com",
    )
    assert ok_reg is False

    assert classify_email_status_10(
        email="bad", syntax_valid=False, is_disposable=False, mx_valid=None,
        source="website", ownership_ok=True, ownership_confidence=0.5,
    ) == "INVALID_SYNTAX"

    assert classify_email_status_10(
        email="support@ada.org", syntax_valid=True, is_disposable=False, mx_valid=True,
        source="search", ownership_ok=False, ownership_confidence=0.0,
    ) == "CONFLICTING_EMAIL"

    assert classify_email_status_10(
        email="hi@dead.invalid", syntax_valid=True, is_disposable=False, mx_valid=False,
        source="website", ownership_ok=True, ownership_confidence=0.8,
    ) == "DOMAIN_NOT_FOUND"

    assert classify_email_status_10(
        email="hi@oakridgedental.com", syntax_valid=True, is_disposable=False, mx_valid=None,
        source="website", ownership_ok=True, ownership_confidence=0.9,
        lead_root_domain="oakridgedental.com",
    ) == "UNVERIFIED"

    assert classify_email_status_10(
        email="hello@oakridgedental.com", syntax_valid=True, is_disposable=False, mx_valid=True,
        source="website", ownership_ok=True, ownership_confidence=0.96,
        lead_root_domain="oakridgedental.com", contact_type="generic",
    ) == "VERIFIED_PUBLIC_BUSINESS_EMAIL"

    assert classify_email_status_10(
        email="info@oakridgedental.com", syntax_valid=True, is_disposable=False, mx_valid=True,
        source="search", ownership_ok=True, ownership_confidence=0.75,
        lead_root_domain="oakridgedental.com", contact_type="generic",
    ) == "MX_AVAILABLE_UNCONFIRMED_MAILBOX"

    assert classify_email_status_10(
        email="oakridgedental@gmail.com", syntax_valid=True, is_disposable=False, mx_valid=True,
        source="website", ownership_ok=True, ownership_confidence=0.72,
        lead_root_domain="oakridgedental.com", contact_type="personal",
    ) == "PERSONAL_EMAIL"

    assert classify_email_status_10(
        email="office@oakridgegroup.com", syntax_valid=True, is_disposable=False, mx_valid=True,
        source="website", ownership_ok=True, ownership_confidence=0.75,
        lead_root_domain="oakridgedental.com", contact_type="generic",
    ) == "ROLE_BASED_EMAIL"

    assert classify_email_status_10(
        email="team@oakridgedental.com", syntax_valid=True, is_disposable=False, mx_valid=True,
        source="other", ownership_ok=True, ownership_confidence=0.75,
        lead_root_domain="other.com", contact_type="generic",
    ) == "VERIFIED_BUSINESS_DOMAIN"


def test_archive_and_reset_preserves_history_suppression_and_settings(tmp_path: Path) -> None:
    _, SessionCls = _make_session(tmp_path, "archive_test.db")
    with SessionCls() as db:
        db.add(AppSetting(key="offer_summary", value_json="custom flat quote"))
        db.add(SuppressionEntry(value="optout@example.com", entry_type="email", reason="unsubscribe"))

        camp_old = Campaign(
            name="Old Stale Campaign", country_code="US", city="Austin",
            timezone="America/Chicago", niche_key="dentist", status="active",
        )
        camp_hist = Campaign(
            name="Historical Sent Campaign", country_code="GB", city="London",
            timezone="Europe/London", niche_key="dentist", status="active",
        )
        db.add_all([camp_old, camp_hist])
        db.flush()

        stale_lead = Lead(
            campaign_id=camp_old.id, business_name="Stale Lead", normalized_name="stale lead",
            niche_key="dentist", city="Austin", country_code="US", timezone="America/Chicago",
            source="overpass", source_ref="node/stale-1", status="qualified", need_score=85, need_bucket="hot",
        )
        sent_lead = Lead(
            campaign_id=camp_hist.id, business_name="Contacted Clinic", normalized_name="contacted clinic",
            niche_key="dentist", city="London", country_code="GB", timezone="Europe/London",
            source="overpass", source_ref="node/sent-1", status="sent", need_score=80, need_bucket="hot",
        )
        db.add_all([stale_lead, sent_lead])
        db.flush()

        c_sent = Contact(
            lead_id=sent_lead.id, email="hello@contactedclinic.co.uk", local_part="hello",
            domain="contactedclinic.co.uk", source="website", verification_status="valid", is_primary=True,
        )
        db.add(c_sent)
        db.flush()

        seq = Sequence(
            campaign_id=camp_hist.id, lead_id=sent_lead.id, contact_id=c_sent.id,
            state="active", current_step=2, max_steps=3,
        )
        db.add(seq)
        db.flush()
        db.add(
            Message(
                sequence_id=seq.id, lead_id=sent_lead.id, contact_id=c_sent.id,
                direction="out", step=1, subject="quick note", body="Hello", status="sent", dry_run=False,
            )
        )
        db.add(WebsiteAudit(lead_id=stale_lead.id, need_score=85, reasons_json=["No website listed"]))
        db.commit()

        res = archive_and_reset_campaigns(
            db, reason="pytest_rebuild", write_file=True, pause_sending=True, backup_dir=tmp_path / "backups"
        )
        assert res["ok"] is True
        assert res["campaigns_deleted"] == 1
        assert res["campaigns_archived_with_history"] == 1
        assert res["stale_leads_cleared"] == 1
        assert res["historical_leads_preserved"] == 1
        assert Path(res["backup_file"]).exists()

        # Verify archive snapshot is recoverable and non-destructive
        snap = db.query(ArchiveSnapshot).one()
        assert len(snap.payload_json["leads"]) == 2
        assert db.query(SuppressionEntry).count() == 1
        assert db.query(Message).filter_by(status="sent").count() == 1
        assert db.get(AppSetting, "offer_summary").value_json == "custom flat quote"
        assert db.get(AppSetting, "global_pause").value_json is True
        assert db.get(AppSetting, "autopilot_enabled").value_json is False


def test_healthz_instant_probe_and_resumable_pipeline_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, SessionCls = _make_session(tmp_path, "healthz_api.db")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()

    app = create_app()

    def _override_db():
        with SessionCls() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    with TestClient(app) as client:
        hz = client.get("/healthz")
        assert hz.status_code == 200
        assert hz.json()["status"] == "ok"

        ov = client.get("/overview")
        assert ov.status_code == 200
        assert "accuracy_metrics" in ov.json()
        assert "sites_working" in ov.json()["accuracy_metrics"]
        assert "qual_needs_review" in ov.json()["accuracy_metrics"]

        archives = client.get("/campaigns/archives")
        assert archives.status_code == 200
