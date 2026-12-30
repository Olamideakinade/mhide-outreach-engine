"""Phase 7 tests: Reachable-First Opportunity Queue (ranking, SKIP exclusion, WA verification honesty, pagination)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, WebsiteAudit


def _seed(SessionCls):
    with SessionCls() as db:
        c = Campaign(name="London", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(c)
        db.flush()

        hot = Lead(
            campaign_id=c.id, business_name="Velvet Brow", normalized_name="velvet brow",
            niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
            phone="+447911000001", identity_status="VERIFIED", need_score=84, need_bucket="hot",
            qualification_label="HOT", qualification_reason="Double-checked missing site + verified email & WA",
            status="qualified", source="overpass", source_ref="n/1",
            metadata_json={"whatsapp_capable": True, "whatsapp_status": "verified_active", "whatsapp_e164": "447911000001"},
        )
        warm_unver_wa = Lead(
            campaign_id=c.id, business_name="Soho Hair", normalized_name="soho hair",
            niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
            phone="+447911000002", identity_status="LIKELY_MATCH", need_score=60, need_bucket="warm",
            qualification_label="WARM", qualification_reason="Potential mobile fix; WA unverified",
            status="warm", source="overpass", source_ref="n/2",
            metadata_json={"whatsapp_capable": True, "whatsapp_status": "uk_mobile_unverified"},
        )
        review = Lead(
            campaign_id=c.id, business_name="Protected Spa", normalized_name="protected spa",
            niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
            website_url="https://protected.example", identity_status="VERIFIED", need_score=44,
            need_bucket="needs_review", qualification_label="NEEDS_REVIEW",
            qualification_reason="Bot protection blocked automated audit",
            status="new", source="overpass", source_ref="n/3",
            metadata_json={"website_status": "BOT_PROTECTED"},
        )
        unreach = Lead(
            campaign_id=c.id, business_name="No Contact Salon", normalized_name="no contact salon",
            niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
            identity_status="VERIFIED", need_score=42, need_bucket="unreachable",
            qualification_label="UNREACHABLE", qualification_reason="No usable contact route",
            status="no_email", source="overpass", source_ref="n/4",
        )
        skip = Lead(
            campaign_id=c.id, business_name="Modern Law", normalized_name="modern law",
            niche_key="law_firm", city="London", country_code="GB", timezone="Europe/London",
            website_url="https://modernlaw.co.uk", identity_status="VERIFIED", need_score=20,
            need_bucket="skip", qualification_label="SKIP",
            qualification_reason="Well-built HTTPS site",
            status="skipped", source="overpass", source_ref="n/5",
        )
        db.add_all([hot, warm_unver_wa, review, unreach, skip])
        db.flush()
        db.add(Contact(
            lead_id=hot.id, email="hello@velvetbrow.co.uk", local_part="hello",
            domain="velvetbrow.co.uk", source="website", verification_status="valid", is_primary=True,
        ))
        db.commit()


def test_opportunity_queue_ranking_skip_exclusion_and_wa_honesty(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'p7.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    _seed(SessionCls)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    # Default priority queue returns HOT first, then WARM — strictly excludes SKIP, NEEDS_REVIEW, UNREACHABLE
    r = client.get("/opportunities/queue?bucket=priority")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 2
    assert [i["business_name"] for i in data["items"]] == ["Velvet Brow", "Soho Hair"]
    assert data["bucket_counts"]["HOT"] == 1
    assert data["bucket_counts"]["WARM"] == 1
    assert data["bucket_counts"]["NEEDS_REVIEW"] == 1
    assert data["bucket_counts"]["UNREACHABLE"] == 1
    assert data["bucket_counts"]["SKIP"] == 1

    # Verified email + verified WA on HOT lead
    hot_methods = {m["type"]: m for m in data["items"][0]["contact_methods"]}
    assert hot_methods["email"]["verified"] is True
    assert hot_methods["whatsapp"]["verified"] is True
    assert data["items"][0]["has_verified_contact"] is True

    # Unverified mobile number MUST NEVER be treated as verified WhatsApp!
    warm_item = data["items"][1]
    assert warm_item["has_verified_contact"] is False
    assert not any(m["type"] == "whatsapp" and m["verified"] for m in warm_item["contact_methods"])
    assert any(m["type"] == "phone" and m["verified"] is False for m in warm_item["contact_methods"])

    # Pagination
    p1 = client.get("/opportunities/queue?bucket=priority&limit=1&offset=0").json()
    p2 = client.get("/opportunities/queue?bucket=priority&limit=1&offset=1").json()
    assert p1["has_more"] is True and len(p1["items"]) == 1
    assert p2["has_more"] is False and len(p2["items"]) == 1
    assert p1["items"][0]["id"] != p2["items"][0]["id"]

    # Dedicated bucket filters
    assert client.get("/opportunities/queue?bucket=NEEDS_REVIEW").json()["items"][0]["business_name"] == "Protected Spa"
    assert client.get("/opportunities/queue?bucket=UNREACHABLE").json()["items"][0]["business_name"] == "No Contact Salon"
    # ALL still excludes SKIP
    all_names = [i["business_name"] for i in client.get("/opportunities/queue?bucket=ALL").json()["items"]]
    assert "Modern Law" not in all_names
