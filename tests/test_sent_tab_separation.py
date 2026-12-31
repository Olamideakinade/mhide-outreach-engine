"""Verify contacted/queued leads move out of normal Leads tabs and into the Sent tab."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.config import get_settings
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import AppSetting, Campaign, Contact, Lead


def test_sent_and_queued_leads_move_to_sent_tab(tmp_path, monkeypatch) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'sent_tab.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    with SessionCls() as db:
        camp = Campaign(name="London", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()

        l_wa = Lead(
            campaign_id=camp.id,
            business_name="Glow Salon",
            normalized_name="glow salon",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            phone="+447911000010",
            identity_status="VERIFIED",
            need_score=85,
            need_bucket="hot",
            qualification_label="HOT",
            status="qualified",
            source="overpass",
            source_ref="st/1",
            metadata_json={"whatsapp_capable": True, "whatsapp_status": "verified_active", "whatsapp_e164": "447911000010"},
        )
        l_em = Lead(
            campaign_id=camp.id,
            business_name="Apex Roofs",
            normalized_name="apex roofs",
            niche_key="roofer_contractor",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            identity_status="VERIFIED",
            need_score=82,
            need_bucket="hot",
            qualification_label="HOT",
            status="qualified",
            source="overpass",
            source_ref="st/2",
        )
        db.add_all([l_wa, l_em])
        db.flush()
        db.add(Contact(
            lead_id=l_em.id,
            email="owner@apexroofs.co.uk",
            local_part="owner",
            domain="apexroofs.co.uk",
            source="website",
            verification_status="valid",
            email_status="VERIFIED_PUBLIC_BUSINESS_EMAIL",
            is_primary=True,
        ))
        db.commit()
        wa_id, em_id = l_wa.id, l_em.id

    # Initially both sit in Priority, Sent is 0
    r0 = client.get("/opportunities/queue?bucket=priority").json()
    assert r0["total"] == 2
    assert r0["bucket_counts"]["SENT"] == 0
    assert r0["bucket_counts"]["WHATSAPP_VERIFIED"] == 1

    # Confirm WhatsApp sent -> moves immediately out of Priority & WhatsApp into Sent
    rc = client.post(
        f"/leads/{wa_id}/outreach/confirm-sent",
        json={"channel": "whatsapp", "body": "Hi Glow Salon team, quick question from Mhide."},
    )
    assert rc.status_code == 200
    r1 = client.get("/opportunities/queue?bucket=priority").json()
    assert r1["total"] == 1
    assert [x["id"] for x in r1["items"]] == [em_id]
    assert r1["bucket_counts"]["WHATSAPP_VERIFIED"] == 0
    assert r1["bucket_counts"]["SENT"] == 1

    rs1 = client.get("/opportunities/queue?bucket=SENT").json()
    assert [x["id"] for x in rs1["items"]] == [wa_id]

    # Queue email in production mode -> status='queued', moves immediately out of Priority into Sent
    with SessionCls() as db:
        db.merge(AppSetting(key="dry_run", value_json=False))
        db.commit()
    cfg = get_settings()
    monkeypatch.setattr(cfg, "app_env", "production")
    monkeypatch.setattr(cfg, "dry_run", False)
    monkeypatch.setattr(cfg, "dashboard_password", "test-pw")
    rq = client.post(
        "/email/quick-send",
        headers={"X-Dashboard-Password": "test-pw"},
        json={
            "lead_id": em_id,
            "to_email": "owner@apexroofs.co.uk",
            "subject": "Apex Roofs enquiry flow",
            "body": "Hello team, quick note from Mhide.",
        },
    )
    assert rq.status_code == 200
    assert rq.json()["queued"] is True

    r2 = client.get("/opportunities/queue?bucket=priority", headers={"X-Dashboard-Password": "test-pw"}).json()
    assert r2["total"] == 0
    assert r2["bucket_counts"]["SENT"] == 2

    rs2 = client.get("/opportunities/queue?bucket=SENT", headers={"X-Dashboard-Password": "test-pw"}).json()
    assert {x["id"] for x in rs2["items"]} == {wa_id, em_id}
