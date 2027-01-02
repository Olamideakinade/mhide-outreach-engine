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
            domain="velvetbrow.co.uk", source="website", verification_status="valid",
            email_status="VERIFIED_PUBLIC_BUSINESS_EMAIL", mx_valid=True, is_primary=True,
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

    # whatsapp_only MUST only include explicitly verified WhatsApp leads (never unverified mobiles!)
    assert data["bucket_counts"]["WHATSAPP_VERIFIED"] == 1
    wa_res = client.get("/opportunities/queue?bucket=ALL&whatsapp_only=true").json()
    assert wa_res["total"] == 1
    assert [i["business_name"] for i in wa_res["items"]] == ["Velvet Brow"]
    assert wa_res["items"][0]["whatsapp_verified"] is True
    assert wa_res["items"][0]["primary_email"] == "hello@velvetbrow.co.uk"
    assert wa_res["items"][0]["primary_email_verified"] is True


def test_opportunity_queue_large_dataset_pagination_and_ranking(tmp_path) -> None:
    import time

    engine = create_db_engine(f"sqlite:///{tmp_path / 'p7_large.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    with SessionCls() as db:
        c1 = Campaign(name="London", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        c2 = Campaign(name="Dubai", niche_key="med_spa", city="Dubai", country_code="AE", timezone="Asia/Dubai")
        db.add_all([c1, c2])
        db.flush()

        leads = []
        # 350 leads across all buckets: 30 HOT, 90 WARM, 70 NEEDS_REVIEW, 80 UNREACHABLE, 80 SKIP
        for i in range(350):
            if i < 30:
                lbl, bkt, score, st = "HOT", "hot", 75 + (i % 25), "qualified"
            elif i < 120:
                lbl, bkt, score, st = "WARM", "warm", 50 + (i % 24), "warm"
            elif i < 190:
                lbl, bkt, score, st = "NEEDS_REVIEW", "needs_review", 35 + (i % 15), "new"
            elif i < 270:
                lbl, bkt, score, st = "UNREACHABLE", "unreachable", 30 + (i % 20), "no_email"
            else:
                lbl, bkt, score, st = "SKIP", "skip", 10 + (i % 20), "skipped"

            wa_status = (
                "verified_active"
                if (i % 35 == 0 and lbl != "SKIP")
                else ("us_ca_office_unverified" if i % 2 == 0 else "uk_mobile_unverified")
            )
            leads.append(
                Lead(
                    campaign_id=c1.id if i % 2 == 0 else c2.id,
                    business_name=f"Biz {i:03d}",
                    normalized_name=f"biz {i:03d}",
                    niche_key="salon_spa" if i % 2 == 0 else "med_spa",
                    city="London" if i % 2 == 0 else "Dubai",
                    country_code="GB" if i % 2 == 0 else "AE",
                    timezone="Europe/London" if i % 2 == 0 else "Asia/Dubai",
                    phone=f"+44791100{i:04d}",
                    identity_status="VERIFIED" if i % 3 == 0 else ("LIKELY_MATCH" if i % 3 == 1 else "UNVERIFIED"),
                    need_score=score,
                    need_bucket=bkt,
                    qualification_label=lbl,
                    qualification_reason=f"Reason {i}",
                    status=st,
                    source="overpass",
                    source_ref=f"n/large-{i}",
                    metadata_json={"whatsapp_capable": True, "whatsapp_status": wa_status},
                )
            )
        db.add_all(leads)
        db.commit()

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    # Walk every single page of priority queue (limit=25)
    t0 = time.monotonic()
    seen_ids: list[int] = []
    seen_labels: list[str] = []
    offset = 0
    pages = 0
    first_counts = None
    while True:
        r = client.get(f"/opportunities/queue?bucket=priority&limit=25&offset={offset}")
        assert r.status_code == 200
        body = r.json()
        if first_counts is None:
            first_counts = body["bucket_counts"]
        assert body["total"] == 120
        items = body["items"]
        pages += 1
        for it in items:
            seen_ids.append(it["id"])
            seen_labels.append(it["qualification_label"])
            # Unverified WhatsApp MUST never show as verified
            if "unverified" in str(it.get("whatsapp_status") or ""):
                assert it["whatsapp_verified"] is False
        if not body["has_more"]:
            break
        offset += len(items)
        assert pages < 20
    elapsed_ms = (time.monotonic() - t0) * 1000.0

    assert pages == 5
    assert len(seen_ids) == 120
    assert len(set(seen_ids)) == 120  # zero duplicates across pages
    assert "SKIP" not in seen_labels
    assert seen_labels[:30] == ["HOT"] * 30
    assert seen_labels[30:] == ["WARM"] * 90
    assert first_counts["PRIORITY"] == 120
    assert first_counts["HOT"] == 30
    assert first_counts["WARM"] == 90
    assert first_counts["NEEDS_REVIEW"] == 70
    assert first_counts["UNREACHABLE"] == 80
    assert first_counts["SKIP"] == 80
    assert elapsed_ms < 2000

    # Campaign filter scopes both counts and items
    c2_res = client.get(f"/opportunities/queue?bucket=priority&campaign_id={c2.id}").json()
    assert c2_res["bucket_counts"]["PRIORITY"] == 60
    assert all(it["campaign_id"] == c2.id for it in c2_res["items"])

    # ALL excludes SKIP across all 270 non-SKIP leads
    all_res = client.get("/opportunities/queue?bucket=ALL&limit=100&offset=0").json()
    assert all_res["total"] == 270
    assert all(it["qualification_label"] != "SKIP" for it in all_res["items"])


def test_client_fit_queue_requires_verified_identity_contact_and_actionable_evidence(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'client_fit.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionCls() as db:
        campaign = Campaign(
            name="London",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
        )
        db.add(campaign)
        db.flush()

        def add_candidate(
            name: str,
            source_ref: str,
            *,
            identity_status: str = "VERIFIED",
            verified_email: bool = True,
            actionable_site: bool = True,
            stored_label: str = "HOT",
        ) -> Lead:
            lead = Lead(
                campaign_id=campaign.id,
                business_name=name,
                normalized_name=name.lower(),
                niche_key="salon_spa",
                city="London",
                country_code="GB",
                timezone="Europe/London",
                website_url=f"https://{source_ref}.example",
                root_domain=f"{source_ref}.example",
                identity_status=identity_status,
                need_score=80,
                qualification_label=stored_label,
                qualification_reason="Stored qualification",
                status="qualified",
                source="official_site",
                source_ref=source_ref,
            )
            db.add(lead)
            db.flush()
            db.add(
                WebsiteAudit(
                    lead_id=lead.id,
                    final_url=lead.website_url,
                    reachable=True,
                    has_https=not actionable_site,
                    has_mobile_viewport=not actionable_site,
                    mobile_pagespeed_score=90 if not actionable_site else 35,
                    has_contact_form=not actionable_site,
                    has_booking_cta=not actionable_site,
                    has_title=True,
                    has_meta_description=True,
                    has_h1=True,
                    website_status="WORKING",
                    existence_status="WEBSITE_VERIFIED",
                    availability_status="ONLINE",
                    opportunity_type=(
                        "WEBSITE_WITH_OPPORTUNITIES" if actionable_site else "WELL_BUILT_WEBSITE"
                    ),
                )
            )
            db.add(
                Contact(
                    lead_id=lead.id,
                    email=f"hello@{source_ref}.example",
                    local_part="hello",
                    domain=f"{source_ref}.example",
                    source="website",
                    verification_status="valid",
                    email_status=(
                        "VERIFIED_PUBLIC_BUSINESS_EMAIL"
                        if verified_email
                        else "MX_AVAILABLE_UNCONFIRMED_MAILBOX"
                    ),
                    mx_valid=True,
                    source_url=f"{lead.website_url}/contact",
                    is_primary=True,
                )
            )
            return lead

        eligible = add_candidate("Evidence Salon", "evidence", stored_label="NEEDS_REVIEW")
        add_candidate("Second Evidence Salon", "evidence-2")
        add_candidate("Unverified Contact", "unverified", verified_email=False)
        add_candidate("Likely Identity", "likely", identity_status="LIKELY_MATCH")
        add_candidate("No Current Need", "no-need", actionable_site=False)
        db.commit()

    def _override():
        with SessionCls() as session:
            yield session

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _override
    client = TestClient(app)
    response = client.get("/opportunities/queue?bucket=CLIENT_FIT&limit=1&offset=0")

    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 2
    assert data["has_more"] is True
    assert data["bucket_counts"]["CLIENT_FIT"] == 2
    assert data["source_counts"]["all"] == 2
    next_page = client.get("/opportunities/queue?bucket=CLIENT_FIT&limit=1&offset=1").json()
    all_items = data["items"] + next_page["items"]
    item = next(candidate for candidate in all_items if candidate["id"] == eligible.id)
    assert item["client_fit_score"] == item["overall_score"]
    assert item["client_fit_score_factors"]["opportunity_evidence"] >= 60
    assert item["source_reference"] == "evidence"
    assert item["website_evidence_url"] == "https://evidence.example"
    assert item["contact_evidence_url"] == "https://evidence.example/contact"
    assert any("Business identity verified" in reason for reason in item["client_fit_reasons"])
    assert any("Verified" in reason for reason in item["client_fit_reasons"])

    assert next_page["total"] == 2
    assert next_page["has_more"] is False
    assert {candidate["id"] for candidate in data["items"]}.isdisjoint(
        candidate["id"] for candidate in next_page["items"]
    )
