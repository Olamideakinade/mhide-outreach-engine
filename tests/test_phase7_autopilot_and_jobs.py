"""Phase 7 tests: background jobs + progress %, global search, Search API, DM/reply assistant, manual contacts, lead edit, and Autopilot."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import VerificationResult
from app.adapters.search_api import SearchAPIAdapter
from app.config import Settings, get_settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.services.assistant import (
    build_dm_script,
    build_google_search_url,
    build_reply_suggestion,
    get_warmup_recommendation,
)
from app.services.autopilot import get_autopilot_status, run_autopilot_cycle
from app.services.discovery import DiscoverySummary
from app.services.email_finder import EmailFinderSummary, MXOnlyVerifier
from app.services.jobs import JobManager
from app.services.scanner import AuditResult, ScanSummary


def _make_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "phase7.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("REVIEW_MODE", "true")
    get_settings.cache_clear()

    import app.db as app_db
    import app.main as app_main

    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)

    def _override_db():
        db = SessionCls()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(app_db, "engine", eng)
    monkeypatch.setattr(app_main, "init_db", lambda: init_db(target_engine=eng))
    monkeypatch.setattr(app_main, "get_db_diagnostics", lambda: {"dialect": "sqlite"})
    init_db(target_engine=eng)
    return eng, SessionCls, app_main, app_db, _override_db


def test_job_manager_tracks_monotonic_progress_and_completion() -> None:
    mgr = JobManager()
    job = mgr.create(
        kind="pipeline",
        title="Test Pipeline",
        stages=["Discover", "Audit", "Emails", "Drafts"],
        campaign_id=1,
    )
    assert job.percent == 2

    async def _run():
        async def _work(progress):
            progress(percent=35, stage_index=1, stage_label="Audit", detail="1/2")
            progress(percent=20)  # must NOT regress backwards
            assert mgr.get(job.id).percent == 35
            return {"ok": True}

        mgr.launch(job, _work)
        for _ in range(40):
            if mgr.get(job.id).status in ("done", "failed"):
                break
            await asyncio.sleep(0.02)

    asyncio.run(_run())
    done = mgr.get(job.id)
    assert done.status == "done"
    assert done.percent == 100
    assert done.result == {"ok": True}


def test_search_api_adapter_brave_and_google_cse() -> None:
    def brave_handler(req: httpx.Request) -> httpx.Response:
        assert req.headers.get("X-Subscription-Token") == "brave-key"
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "Yelp - Top Dentists",
                            "url": "https://www.yelp.com/biz/foo",
                            "description": "ignore directory",
                        },
                        {
                            "title": "Mayfair Smile Clinic | London Dentist",
                            "url": "https://mayfairsmile.co.uk",
                            "description": "Book online or email hello@mayfairsmile.co.uk today.",
                        },
                    ]
                }
            },
        )

    brave = SearchAPIAdapter(
        provider="brave",
        api_key="brave-key",
        transport=httpx.MockTransport(brave_handler),
    )
    assert brave.is_configured is True
    leads = asyncio.run(
        brave.discover(
            city="London",
            country_code="GB",
            timezone="Europe/London",
            niche_key="dentist",
            limit=10,
        )
    )
    assert len(leads) == 1
    assert leads[0].business_name == "Mayfair Smile Clinic"
    assert leads[0].email == "hello@mayfairsmile.co.uk"

    emails, site = asyncio.run(brave.find_public_emails_for_business("Mayfair Smile", "London"))
    assert "hello@mayfairsmile.co.uk" in emails
    assert site == "https://mayfairsmile.co.uk"


def test_assistant_dm_reply_and_warmup_helpers() -> None:
    lead = Lead(
        campaign_id=1,
        business_name="Soho Physio",
        normalized_name="soho physio",
        niche_key="clinic",
        city="London",
        country_code="GB",
        timezone="Europe/London",
        source="nominatim",
        source_ref="node/1",
    )
    script = build_dm_script(lead)
    assert "Soho Physio" in script
    assert "London" in script
    assert "google.com/search" in build_google_search_url(lead)

    pos_msg = Message(
        lead_id=1, direction="in", step=1, subject="Re: quick idea", body="Yes, send it over!", sentiment="positive"
    )
    sug = build_reply_suggestion(lead, pos_msg)
    assert sug["subject"].startswith("Re:")
    assert "written outline" in sug["body"]

    question_msg = Message(
        lead_id=1,
        direction="in",
        step=1,
        subject="Re: quick idea",
        body="How long would this take?",
        sentiment="question",
    )
    question_suggestion = build_reply_suggestion(lead, question_msg)
    assert "1–3 weeks" not in question_suggestion["body"]
    assert "Scope and timing depend" in question_suggestion["body"]

    question_msg = Message(
        lead_id=1,
        direction="in",
        step=1,
        subject="Re: quick idea",
        body="How long would this take?",
        sentiment="question",
    )
    question_suggestion = build_reply_suggestion(lead, question_msg)
    assert "1–3 weeks" not in question_suggestion["body"]
    assert "Scope and timing depend" in question_suggestion["body"]

    w1 = get_warmup_recommendation(20, is_gmail=True)
    assert w1["recommended_cap"] == 15
    w2 = get_warmup_recommendation(200, is_gmail=True)
    assert w2["recommended_cap"] == 22
    w_custom = get_warmup_recommendation(20, is_gmail=False)
    assert w_custom["recommended_cap"] == 40


def test_phase7_search_lead_edit_manual_email_jobs_and_autopilot_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _eng, SessionCls, app_main, app_db, _override_db = _make_env(tmp_path, monkeypatch)

    # Mock external MX & website audit calls so test is fast and offline-safe
    async def _fake_verify(self, email: str) -> VerificationResult:
        return VerificationResult(
            email=email,
            syntax_valid=True,
            is_disposable=False,
            mx_valid=True,
            mx_hosts=["mx.example"],
            status="valid",
        )

    async def _fake_audit(lead: Lead, **kwargs) -> AuditResult:
        return AuditResult(
            final_url=lead.website_url,
            http_status=200,
            reachable=True,
            has_https=False,
            need_score=80,
            need_bucket="hot",
            reasons=["Site loads over HTTP — shows 'Not Secure' in Chrome"],
        )

    async def _fake_disc(db, campaign_id, *, limit=25, use_cache=True):
        camp = db.get(Campaign, campaign_id)
        l = Lead(
            campaign_id=campaign_id,
            business_name="Beacon Dental Group",
            normalized_name="beacon dental group",
            niche_key=camp.niche_key,
            city=camp.city,
            country_code=camp.country_code,
            timezone=camp.timezone,
            website_url="http://beacondental.example",
            root_domain="beacondental.example",
            phone="+1 512 555 0144",
            source="nominatim",
            source_ref="node/7771",
            status="new",
        )
        db.add(l)
        db.commit()
        return DiscoverySummary(campaign_id=campaign_id, sources_used=["nominatim"], fetched=1, inserted=1, with_website=1)

    async def _fake_scan(db, campaign_id, *, limit=25, use_pagespeed=False, rescan=False, progress_cb=None):
        l = db.query(Lead).filter_by(campaign_id=campaign_id).first()
        if progress_cb:
            progress_cb(1, 1, l.business_name)
        db.add(
            WebsiteAudit(
                lead_id=l.id,
                final_url=l.website_url,
                http_status=200,
                reachable=True,
                has_https=False,
                need_score=80,
                reasons_json=["Site loads over HTTP — shows 'Not Secure' in Chrome"],
            )
        )
        l.need_score = 80
        l.need_bucket = "hot"
        l.status = "qualified"
        db.commit()
        return ScanSummary(campaign_id=campaign_id, scanned=1, hot=1)

    async def _fake_emails(db, campaign_id, *, limit=25, progress_cb=None):
        l = db.query(Lead).filter_by(campaign_id=campaign_id).first()
        if progress_cb:
            progress_cb(1, 1, l.business_name)
        db.add(
            Contact(
                lead_id=l.id,
                email="hello@beacondental.example",
                local_part="hello",
                domain="beacondental.example",
                source="website",
                syntax_valid=True,
                mx_valid=True,
                verification_status="valid",
                is_primary=True,
            )
        )
        db.commit()
        return EmailFinderSummary(campaign_id=campaign_id, processed=1, leads_with_valid_email=1, contacts_saved=1)

    monkeypatch.setattr(MXOnlyVerifier, "verify", _fake_verify)
    monkeypatch.setattr(app_main, "audit_lead_website", _fake_audit)
    monkeypatch.setattr(app_main, "run_discovery", _fake_disc)
    monkeypatch.setattr(app_main, "run_campaign_scan", _fake_scan)
    monkeypatch.setattr(app_main, "run_email_finding", _fake_emails)

    app = app_main.create_app()
    app.dependency_overrides[app_db.get_db] = _override_db

    with TestClient(app) as client:
        # 1. Create campaign & run background pipeline job with % tracking
        camp = client.post(
            "/campaigns",
            json={"city_preset_key": "us_austin", "niche_key": "dentist", "daily_cap": 15},
        ).json()
        cid = camp["id"]

        job_res = client.post(f"/campaigns/{cid}/pipeline-jobs", json={"discover_limit": 10})
        assert job_res.status_code == 202
        job_id = job_res.json()["job_id"]

        job_state = None
        for _ in range(50):
            job_state = client.get(f"/jobs/{job_id}").json()
            if job_state["status"] in ("done", "failed"):
                break
            time.sleep(0.05)
        assert job_state["status"] == "done"
        assert job_state["percent"] == 100
        assert job_state["result"]["drafts"]["sequences_created"] == 1

        # 2. Recent jobs list includes our job
        assert any(j["id"] == job_id for j in client.get("/jobs").json())

        # 3. Global live search finds lead by business name AND email
        s1 = client.get("/search?q=beacon").json()
        assert len(s1["leads"]) == 1
        lid = s1["leads"][0]["id"]
        s2 = client.get("/search?q=hello@beacondental").json()
        assert len(s2["leads"]) == 1

        # 4. Leads explorer ?q= search
        assert len(client.get("/leads?q=austin").json()) == 1
        assert len(client.get("/leads?q=nonexistent-xyz").json()) == 0

        # 5. Edit lead + auto re-audit
        edit_res = client.patch(
            f"/leads/{lid}",
            json={"website_url": "http://new-beacon.example", "phone": "+1 512 555 0999", "reaudit": True},
        )
        assert edit_res.status_code == 200
        assert edit_res.json()["root_domain"] == "new-beacon.example"

        # 6. Add manual email + instant MX verify & promote primary
        mc = client.post(f"/leads/{lid}/contacts", json={"email": "founder@new-beacon.example", "set_primary": True})
        assert mc.status_code == 201
        assert mc.json()["verification_status"] == "valid"
        assert mc.json()["is_primary"] is True

        # 7. DM script assistant endpoint
        dm = client.get(f"/assistant/leads/{lid}/dm-script").json()
        assert "Beacon Dental Group" in dm["script"]

        # 8. Autopilot toggle & manual cycle run
        ap_upd = client.patch("/outreach/autopilot", json={"enabled": True, "interval_minutes": 15}).json()
        assert ap_upd["enabled"] is True
        assert ap_upd["interval_minutes"] == 15

        ap_run = client.post("/outreach/autopilot/run-now").json()
        assert ap_run["dry_run"] is True

        ov = client.get("/overview").json()
        assert ov["autopilot"]["enabled"] is True
        assert ov["warmup"]["stage"]

        lead_row = next(lead for lead in client.get("/leads").json() if lead["id"] == lid)
        assert lead_row["real_email_sent"] is False
        with SessionCls() as db:
            db.add(
                Message(
                    lead_id=lid,
                    direction="out",
                    step=1,
                    subject="Sent email for verification",
                    body="Sent by autopilot",
                    status="sent",
                    dry_run=False,
                )
            )
            db.commit()
        lead_row = next(lead for lead in client.get("/leads").json() if lead["id"] == lid)
        assert lead_row["real_email_sent"] is True
        assert client.get(f"/leads/{lid}").json()["real_email_sent"] is True

        # 9. Sent leads can be deleted from the lead drawer without suppressing the email
        delete_res = client.post(f"/leads/{lid}/delete")
        assert delete_res.status_code == 200
        assert delete_res.json() == {"deleted": True, "id": lid}
        assert all(lead["id"] != lid for lead in client.get("/leads").json())
        assert client.post(f"/leads/{lid}/delete").status_code == 404

        # 10. Delete campaign removes it cleanly
        del_res = client.delete(f"/campaigns/{cid}")
        assert del_res.status_code == 200
        assert client.get("/campaigns").json() == []

    get_settings.cache_clear()
