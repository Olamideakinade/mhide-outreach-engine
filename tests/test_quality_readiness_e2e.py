"""Quality & Revenue Readiness Pass — full end-to-end lifecycle & verification consistency tests.

Tests the complete journey on an isolated SQLite DB:
Discovery -> Qualification -> Intelligence Card -> Outreach Generation ->
Manual WhatsApp Confirmation -> Follow-Up Scheduling -> Reply Recording -> Won/Not Interested ->
Suppression Guard -> Historical Preservation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message, Sequence, SuppressionEntry, WebsiteAudit
from app.services.email_finder import describe_email_verification_consistency
from app.services.intelligence_card import get_cached_intelligence_card
from app.services.normalization import is_suppressed
from app.services.qualification import apply_unified_qualification


def _make_env(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'e2e_readiness.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    return TestClient(app), SessionCls


def test_email_verification_consistency_never_silently_upgrades(tmp_path) -> None:
    client, SessionCls = _make_env(tmp_path)
    with SessionCls() as db:
        camp = Campaign(name="London", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()

        def _mk_lead(name: str, ref: str, email: str, vs: str, es: str, mx: bool | None):
            l = Lead(
                campaign_id=camp.id, business_name=name, normalized_name=name.lower(),
                niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
                identity_status="VERIFIED", need_score=70, need_bucket="warm",
                qualification_label="WARM", status="warm", source="overpass", source_ref=ref,
            )
            db.add(l)
            db.flush()
            c = Contact(
                lead_id=l.id, email=email, local_part=email.split("@")[0],
                domain=email.split("@")[1], source="website",
                verification_status=vs, email_status=es, mx_valid=mx, is_primary=True,
            )
            db.add(c)
            db.flush()
            return l.id, c

        lid_pub, c_pub = _mk_lead("Verified Salon", "r/1", "hello@verifiedsalon.co.uk", "valid", "VERIFIED_PUBLIC_BUSINESS_EMAIL", True)
        lid_leg, c_leg = _mk_lead("Legacy Unver Salon", "r/2", "info@legacy.co.uk", "valid", "UNVERIFIED", None)
        lid_pers, c_pers = _mk_lead("Personal Gmail Salon", "r/3", "owner@gmail.com", "valid", "PERSONAL_EMAIL", True)
        lid_mx, c_mx = _mk_lead("MX Only Salon", "r/4", "desk@mxonly.co.uk", "valid", "MX_AVAILABLE_UNCONFIRMED_MAILBOX", True)
        db.commit()

        # Verify canonical interpretation
        assert describe_email_verification_consistency(c_pub)["is_verified_business_email"] is True
        assert describe_email_verification_consistency(c_pub)["label"] == "Verified Public"

        assert describe_email_verification_consistency(c_leg)["is_verified_business_email"] is False
        assert describe_email_verification_consistency(c_leg)["label"] == "MX OK (Unverified)"
        assert describe_email_verification_consistency(c_leg)["mx_label"] == "Not checked"

        assert describe_email_verification_consistency(c_pers)["is_verified_business_email"] is False
        assert describe_email_verification_consistency(c_pers)["label"] == "Personal (MX OK)"

        assert describe_email_verification_consistency(c_mx)["is_verified_business_email"] is False
        assert describe_email_verification_consistency(c_mx)["label"] == "MX OK (Unconfirmed)"

    # Verify Opportunity Queue exposes identical honesty (never silently upgrades legacy UNVERIFIED!)
    q = client.get("/opportunities/queue?bucket=ALL").json()
    by_id = {it["id"]: it for it in q["items"]}
    assert by_id[lid_pub]["primary_email_verified"] is True
    assert by_id[lid_pub]["primary_email_label"] == "Verified Public"
    assert by_id[lid_pub]["has_verified_contact"] is True

    assert by_id[lid_leg]["primary_email_verified"] is False
    assert by_id[lid_leg]["primary_email_label"] == "MX OK (Unverified)"
    assert by_id[lid_leg]["has_verified_contact"] is False

    assert by_id[lid_pers]["primary_email_verified"] is False
    assert by_id[lid_pers]["primary_email_label"] == "Personal (MX OK)"

    # Lead detail contact serialization hides null MX cleanly via mx_status_label
    detail = client.get(f"/leads/{lid_leg}").json()
    assert detail["contacts"][0]["mx_status_label"] == "Not checked"
    assert detail["contacts"][0]["is_verified_business_email"] is False
    assert detail["contacts"][0]["email_verification_label"] == "MX OK (Unverified)"


def test_complete_end_to_end_acquisition_lifecycle(tmp_path) -> None:
    client, SessionCls = _make_env(tmp_path)
    with SessionCls() as db:
        camp = Campaign(name="Paris Salons", niche_key="salon_spa", city="Paris", country_code="FR", timezone="Europe/Paris")
        db.add(camp)
        db.flush()

        # Lead 1: Legitimate business with no independent site, verified email & verified WA
        lead = Lead(
            campaign_id=camp.id, business_name="Atelier Lumiere Coiffure", normalized_name="atelier lumiere coiffure",
            niche_key="salon_spa", city="Paris", country_code="FR", timezone="Europe/Paris",
            phone="+33612345678", social_url="https://www.instagram.com/atelierlumiereparis",
            identity_status="VERIFIED", identity_confidence=0.92,
            status="new", source="overpass", source_ref="e2e/1",
            metadata_json={
                "website_double_checked": True,
                "whatsapp_capable": True,
                "whatsapp_status": "whatsapp_link_confirmed",
                "whatsapp_e164": "33612345678",
            },
        )
        # Lead 2: Strong existing site -> SKIP (must not appear in priority queue)
        skip_lead = Lead(
            campaign_id=camp.id, business_name="Elite Paris Legal", normalized_name="elite paris legal",
            niche_key="law_firm", city="Paris", country_code="FR", timezone="Europe/Paris",
            website_url="https://eliteparislegal.fr", identity_status="VERIFIED",
            status="new", source="overpass", source_ref="e2e/2",
        )
        db.add_all([lead, skip_lead])
        db.flush()

        c = Contact(
            lead_id=lead.id, email="bonjour@atelierlumiere.fr", local_part="bonjour",
            domain="atelierlumiere.fr", source="website", verification_status="valid",
            email_status="VERIFIED_PUBLIC_BUSINESS_EMAIL", mx_valid=True, is_primary=True,
        )
        db.add(c)
        db.flush()
        db.add(WebsiteAudit(
            lead_id=lead.id, reachable=False, website_status="NO_WEBSITE_FOUND",
            existence_status="NO_WEBSITE_FOUND", availability_status="UNKNOWN",
            opportunity_type="NO_WEBSITE", detected_language="fr",
            reasons_json=["No standalone website found after double-check"],
        ))
        db.add(WebsiteAudit(
            lead_id=skip_lead.id, reachable=True, has_https=True, ssl_valid=True,
            has_mobile_viewport=True, has_contact_form=True, has_booking_cta=True,
            has_title=True, has_meta_description=True, has_h1=True, has_og_tags=True,
            website_status="WORKING", existence_status="WEBSITE_VERIFIED",
            availability_status="ONLINE", opportunity_type="WELL_BUILT_WEBSITE",
            detected_language="fr", reasons_json=[],
        ))
        db.add(Sequence(
            lead_id=lead.id, campaign_id=camp.id, contact_id=c.id,
            current_step=1, max_steps=3, state="active",
        ))
        db.add(Message(
            lead_id=lead.id, contact_id=c.id, direction="out", channel="email",
            step=1, subject="Site web Atelier Lumiere", body="Bonjour, premier email.",
            status="sent", dry_run=False, sent_at=datetime.now(timezone.utc) - timedelta(days=3),
        ))
        db.flush()

        # 1. Qualification
        apply_unified_qualification(db, lead, contacts=[c])
        apply_unified_qualification(db, skip_lead, contacts=[])
        db.commit()
        assert lead.qualification_label in ("HOT", "WARM")
        assert skip_lead.qualification_label == "SKIP"

        # 2. Cached AI Intelligence Card (no Gemini required)
        card1, hit1 = get_cached_intelligence_card(db, lead)
        card2, hit2 = get_cached_intelligence_card(db, lead)
        assert hit1 is False and hit2 is True
        assert "confirmed_facts" in card1 and "ai_recommendations" in card1
        lead_id = lead.id
        skip_id = skip_lead.id

    # 3. Opportunity queue excludes SKIP
    q = client.get("/opportunities/queue?bucket=priority").json()
    q_ids = [i["id"] for i in q["items"]]
    assert lead_id in q_ids and skip_id not in q_ids

    # 4. Outreach generation NEVER creates a sent message automatically
    mc = client.get(f"/assistant/leads/{lead_id}/multichannel").json()
    assert mc["whatsapp_message"]
    with SessionCls() as db:
        wa_count = db.execute(select(Message).where(Message.lead_id == lead_id, Message.channel == "whatsapp")).scalars().all()
        assert len(wa_count) == 0

    # 5. Manual WhatsApp confirmation + duplicate guard
    cf1 = client.post(f"/leads/{lead_id}/outreach/confirm-sent", json={"channel": "whatsapp", "body": mc["whatsapp_message"]}).json()
    cf2 = client.post(f"/leads/{lead_id}/outreach/confirm-sent", json={"channel": "whatsapp", "body": mc["whatsapp_message"]}).json()
    assert cf1["recorded"] is True and cf2["duplicate_prevented"] is True

    # 6. Follow-up scheduling (overdue) & badge count accuracy
    past = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
    fu = client.post(f"/leads/{lead_id}/followups", json={"channel": "whatsapp", "due_at": past, "note": "Relance WhatsApp"}).json()
    assert fu["created"] is True
    fu_list = client.get("/followups?scope=active&limit=10").json()
    assert fu_list["counts"]["overdue"] == 1
    assert fu_list["counts"]["active"] == 1

    # 7. Reply stops active sequence
    rep = client.post(f"/leads/{lead_id}/outreach/outcome", json={"outcome": "replied", "channel": "whatsapp", "reply_text": "Intéressé, envoyez vos tarifs !"}).json()
    assert rep["canonical_stage"] == "replied"
    with SessionCls() as db:
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead_id)).scalar_one()
        assert seq.state == "replied"

    # 8. Close as not_interested -> cancels open follow-ups, suppresses contact, preserves history!
    ni = client.post(f"/leads/{lead_id}/outreach/outcome", json={"outcome": "not_interested", "note": "Pas cette année"}).json()
    assert ni["canonical_stage"] == "not_interested"
    fu_after = client.get("/followups?scope=active&limit=10").json()
    assert fu_after["counts"]["overdue"] == 0
    assert fu_after["counts"]["active"] == 0

    with SessionCls() as db:
        assert is_suppressed(db, email="bonjour@atelierlumiere.fr") is True
        assert db.execute(select(SuppressionEntry).where(SuppressionEntry.value == "bonjour@atelierlumiere.fr")).first() is not None
        # Historical email, WA sent, and reply all stay intact!
        all_msgs = db.execute(select(Message).where(Message.lead_id == lead_id)).scalars().all()
        assert len(all_msgs) == 3  # 1 email + 1 WA out + 1 WA reply


def test_quick_send_prod_queues_instantly_without_smtp_hang(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace
    import app.main as main_mod
    from app.adapters.gmail_smtp import GmailSMTPAdapter
    from app.models import AppSetting

    client, SessionCls = _make_env(tmp_path)
    with SessionCls() as db:
        camp = Campaign(name="London", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id, business_name="Quick Send Salon", normalized_name="quick send salon",
            niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
            status="warm", need_bucket="warm", need_score=65, qualification_label="WARM",
            source="overpass", source_ref="qs/1",
        )
        db.add(lead)
        db.merge(AppSetting(key="dry_run", value_json=False))
        db.commit()
        lead_id = lead.id

    smtp_called = {"count": 0}

    def _boom(*args, **kwargs):
        smtp_called["count"] += 1
        raise AssertionError("Production quick-send must NOT hang on blocked SMTP sockets!")

    monkeypatch.setattr(GmailSMTPAdapter, "send", _boom)
    monkeypatch.setattr(
        main_mod,
        "get_settings",
        lambda: SimpleNamespace(
            app_env="production",
            dashboard_password="test-pw",
            dry_run=False,
            sender_email="mhide.dev@gmail.com",
            sender_name="Mhide",
            smtp_host="smtp.gmail.com",
            smtp_port=465,
            smtp_password="fake",
            imap_host="imap.gmail.com",
            imap_port=993,
            public_base_url="https://mhide-outreach-engine.onrender.com",
        ),
    )

    payload = {
        "lead_id": lead_id,
        "to_email": "owner@quicksendsalon.co.uk",
        "subject": "Quick idea for Quick Send Salon",
        "body": "Hello team, brief idea.",
    }
    headers = {"X-Dashboard-Password": "test-pw"}
    r1 = client.post("/email/quick-send", json=payload, headers=headers)
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["queued"] is True
    assert d1["duplicate_prevented"] is False
    assert smtp_called["count"] == 0

    # Double-tap duplicate guard
    r2 = client.post("/email/quick-send", json=payload, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["duplicate_prevented"] is True

    with SessionCls() as db:
        queued = db.execute(
            select(Message).where(Message.lead_id == lead_id, Message.sequence_id.is_(None), Message.status == "approved")
        ).scalars().all()
        assert len(queued) == 1
        assert queued[0].error_message == "to:owner@quicksendsalon.co.uk"

