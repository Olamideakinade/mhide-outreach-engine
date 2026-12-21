"""Phase 6–7 E2E tests: dashboard, staged pipeline jobs, assistants, and reply handling."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import IncomingEmail, RawLead
from app.config import get_settings
from app.db import create_db_engine, init_db
from app.services.discovery import DiscoverySummary
from app.services.email_finder import EmailFinderSummary
from app.services.inbox_monitor import process_inbound_messages
from app.services.scanner import ScanSummary
from app.models import Campaign, Contact, Lead, WebsiteAudit


def test_dashboard_static_and_full_dry_run_e2e(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "e2e.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("REVIEW_MODE", "true")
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

    # Stub only external network stages inside run-pipeline; keep DB, copywriter, linter,
    # approval queue, scheduler, reply stop, overview, and CSV export completely REAL.
    async def _fake_discover(db: Session, campaign_id: int, limit=25, use_cache=True):
        camp = db.get(Campaign, campaign_id)
        lead = Lead(
            campaign_id=campaign_id,
            business_name="Harbour Dental Studio",
            normalized_name="harbour dental studio",
            niche_key=camp.niche_key,
            city=camp.city,
            country_code=camp.country_code,
            timezone=camp.timezone,
            website_url="http://harbourdental.example",
            root_domain="harbourdental.example",
            source="nominatim",
            source_ref=f"node/9001-{campaign_id}",
            status="new",
        )
        db.add(lead)
        db.commit()
        return DiscoverySummary(
            campaign_id=campaign_id,
            sources_used=["nominatim"],
            fetched=1,
            inserted=1,
            with_website=1,
        )

    async def _fake_scan(db: Session, campaign_id: int, limit=25, use_pagespeed=False, rescan=False, progress_cb=None):
        lead = db.query(Lead).filter_by(campaign_id=campaign_id).one()
        if progress_cb:
            progress_cb(1, 1, lead.business_name)
        db.add(
            WebsiteAudit(
                lead_id=lead.id,
                final_url="http://harbourdental.example",
                http_status=200,
                reachable=True,
                has_https=False,
                has_mobile_viewport=False,
                mobile_pagespeed_score=39,
                need_score=75,
                reasons_json=[
                    "Site loads over HTTP — shows 'Not Secure' in Chrome",
                    "Mobile speed score is 39/100 (6.2s load)",
                ],
            )
        )
        lead.need_score = 75
        lead.need_bucket = "hot"
        lead.status = "qualified"
        db.commit()
        return ScanSummary(campaign_id=campaign_id, scanned=1, hot=1)

    async def _fake_find_emails(db: Session, campaign_id: int, limit=25, progress_cb=None):
        lead = db.query(Lead).filter_by(campaign_id=campaign_id).one()
        if progress_cb:
            progress_cb(1, 1, lead.business_name)
        db.add(
            Contact(
                lead_id=lead.id,
                email="hello@harbourdental.example",
                local_part="hello",
                domain="harbourdental.example",
                source="website",
                contact_type="generic",
                rank_score=91,
                syntax_valid=True,
                mx_valid=True,
                verification_status="valid",
                is_primary=True,
            )
        )
        db.commit()
        return EmailFinderSummary(
            campaign_id=campaign_id,
            processed=1,
            leads_with_valid_email=1,
            contacts_saved=1,
        )

    monkeypatch.setattr(app_main, "run_discovery", _fake_discover)
    monkeypatch.setattr(app_main, "run_campaign_scan", _fake_scan)
    monkeypatch.setattr(app_main, "run_email_finding", _fake_find_emails)

    app = app_main.create_app()
    app.dependency_overrides[app_db.get_db] = _override_db

    with TestClient(app) as client:
        # 1. Dashboard assets serve cleanly
        home_html = client.get("/").text
        assert client.get("/").status_code == 200
        assert "Mhide Outreach" in home_html
        assert "loader-overlay" in home_html
        assert "global-search-input" in home_html
        assert "ap-toggle" in home_html
        assert "job-pill" in home_html
        assert client.get("/static/styles.css").status_code == 200
        assert client.get("/static/app.js").status_code == 200

        # 2. Create campaign + run one-click full pipeline
        c_res = client.post(
            "/campaigns",
            json={"city_preset_key": "au_sydney", "niche_key": "dentist", "daily_cap": 15},
        )
        assert c_res.status_code == 201
        camp_id = c_res.json()["id"]

        p_res = client.post(f"/campaigns/{camp_id}/run-pipeline", json={"discover_limit": 10})
        assert p_res.status_code == 200
        p_data = p_res.json()
        assert p_data["discovery"]["inserted"] == 1
        assert p_data["scan"]["hot"] == 1
        assert p_data["emails"]["leads_with_valid_email"] == 1
        assert p_data["drafts"]["sequences_created"] == 1

        # 3. Overview reflects real DB funnel counts
        ov = client.get("/overview").json()
        assert ov["funnel"]["found"] == 1
        assert ov["funnel"]["hot"] == 1
        assert ov["funnel"]["verified_emails"] == 1
        assert ov["funnel"]["drafts_waiting"] == 1

        # 4. Leads list & CSV backup export
        leads = client.get("/leads?has_email=true").json()
        assert len(leads) == 1
        assert leads[0]["primary_email"] == "hello@harbourdental.example"
        assert leads[0]["verification_status"] == "valid"
        assert client.get(f"/assistant/leads/{leads[0]['id']}/dm-script").status_code == 200
        warmup = client.get("/assistant/warmup").json()
        assert warmup["real_sent_total"] == 0
        assert warmup["recommended_cap"] == 15

        csv_res = client.get("/export/leads.csv")
        assert csv_res.status_code == 200
        assert "Harbour Dental Studio" in csv_res.text
        assert "hello@harbourdental.example" in csv_res.text

        # 5. Approve sequence & run DRY_RUN scheduler tick
        drafts = client.get("/drafts?state=draft").json()
        assert len(drafts) == 1
        seq_id = drafts[0]["id"]
        assert client.post(f"/sequences/{seq_id}/approve").status_code == 200

        tick = client.post(
            "/outreach/tick",
            json={"max_to_send": 1, "ignore_time_window": True},
        ).json()
        assert tick["dry_run"] is True
        assert tick["sent"] == 1

        # 6. Simulated positive reply stops follow-ups immediately & shows in Inbox
        with SessionCls() as db:
            in_sum = process_inbound_messages(
                db,
                [
                    IncomingEmail(
                        rfc_message_id="<reply-e2e@harbourdental.example>",
                        from_email="hello@harbourdental.example",
                        subject="Re: quick mobile note",
                        body="Sounds good, send over the quick audit!",
                    )
                ],
            )
            assert in_sum.replies_matched == 1

        inbox = client.get("/inbox?sentiment=positive").json()
        assert len(inbox) == 1
        assert inbox[0]["business_name"] == "Harbour Dental Studio"
        suggestion = client.get(
            f"/assistant/messages/{inbox[0]['id']}/reply-suggestion"
        )
        assert suggestion.status_code == 200
        assert suggestion.json()["label"].startswith("Positive Reply")
        assert client.get("/overview").json()["funnel"]["replied"] == 1

        # 7. Background pipeline reports real stage progress until completion
        second_campaign = client.post(
            "/campaigns",
            json={"city_preset_key": "au_sydney", "niche_key": "dentist", "daily_cap": 15},
        ).json()
        started = client.post(
            f"/campaigns/{second_campaign['id']}/pipeline-jobs",
            json={"discover_limit": 10},
        )
        assert started.status_code == 202
        for _ in range(100):
            job = client.get(f"/jobs/{started.json()['job_id']}").json()
            if job["status"] in {"done", "failed"}:
                break
            time.sleep(0.02)
        assert job["status"] == "done", job.get("error")
        assert job["percent"] == 100
        assert job["result"]["discovery"]["inserted"] == 1

    get_settings.cache_clear()
