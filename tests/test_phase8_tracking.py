"""Phase 8 tests: unified follow-up tracking, manual WhatsApp sent confirmation,
duplicate prevention, timezone scheduling, validated status transitions, and timeline pagination.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message, Sequence, SuppressionEntry
from app.services.outreach_tracking import suggest_next_followup_utc


def _make_client(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path / 'p8.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    return TestClient(app), SessionCls


def _seed_leads(SessionCls):
    with SessionCls() as db:
        camp = Campaign(name="Global", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()

        l_wa = Lead(
            campaign_id=camp.id, business_name="Aurora Salon", normalized_name="aurora salon",
            niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
            phone="+447911123456", status="qualified", need_bucket="hot", need_score=82,
            qualification_label="HOT", source="overpass", source_ref="n/p8-1",
            metadata_json={"whatsapp_capable": True, "whatsapp_status": "verified_active", "whatsapp_e164": "447911123456"},
        )
        l_bounce = Lead(
            campaign_id=camp.id, business_name="Dead Mail Studio", normalized_name="dead mail studio",
            niche_key="salon_spa", city="Tokyo", country_code="JP", timezone="Asia/Tokyo",
            status="bounced", need_bucket="warm", need_score=55,
            qualification_label="WARM", source="overpass", source_ref="n/p8-2",
        )
        db.add_all([l_wa, l_bounce])
        db.flush()

        c1 = Contact(
            lead_id=l_wa.id, email="owner@aurorasalon.co.uk", local_part="owner",
            domain="aurorasalon.co.uk", source="website", verification_status="valid", is_primary=True,
        )
        db.add(c1)
        db.flush()

        seq = Sequence(
            lead_id=l_wa.id, campaign_id=camp.id, contact_id=c1.id,
            current_step=1, max_steps=3, state="active",
        )
        db.add(seq)
        db.flush()

        # Existing historical outbound email (must be preserved!)
        db.add(Message(
            sequence_id=seq.id, lead_id=l_wa.id, contact_id=c1.id,
            direction="out", channel="email", step=1,
            subject="Quick note on Aurora Salon", body="Hello team, historical email.",
            status="sent", dry_run=False, sent_at=datetime.now(timezone.utc) - timedelta(days=2),
        ))
        # Existing bounced email on second lead
        db.add(Message(
            sequence_id=None, lead_id=l_bounce.id, contact_id=None,
            direction="out", channel="email", step=1,
            subject="Hi Dead Mail", body="Body", status="bounced",
            error_message="550 5.1.1 Address not found",
            dry_run=False, sent_at=datetime.now(timezone.utc) - timedelta(days=1),
        ))
        db.commit()
        return l_wa.id, l_bounce.id


def test_whatsapp_manual_confirmation_and_duplicate_guard(tmp_path) -> None:
    client, SessionCls = _make_client(tmp_path)
    lead_id, _ = _seed_leads(SessionCls)

    # 1. Generating / fetching WhatsApp DM script MUST NOT mark as sent
    dm_res = client.get(f"/assistant/leads/{lead_id}/dm-script")
    assert dm_res.status_code == 200
    with SessionCls() as db:
        wa_msgs = db.execute(select(Message).where(Message.lead_id == lead_id, Message.channel == "whatsapp")).scalars().all()
        assert len(wa_msgs) == 0

    # 2. Explicit manual confirmation logs message honestly (delivery_confirmed=False)
    body = "Hello, noticed Aurora Salon handles bookings via Instagram."
    c1 = client.post(f"/leads/{lead_id}/outreach/confirm-sent", json={"channel": "whatsapp", "body": body})
    assert c1.status_code == 200
    d1 = c1.json()
    assert d1["recorded"] is True
    assert d1["duplicate_prevented"] is False
    assert d1["status"] == "sent"
    assert d1["lead_status"] == "sent"
    assert "due_at" in d1["suggested_followup"]

    # 3. Repeated confirmation within same hour is deduplicated
    c2 = client.post(f"/leads/{lead_id}/outreach/confirm-sent", json={"channel": "whatsapp", "body": body})
    assert c2.status_code == 200
    d2 = c2.json()
    assert d2["recorded"] is False
    assert d2["duplicate_prevented"] is True
    assert d2["message_id"] == d1["message_id"]

    with SessionCls() as db:
        wa_msgs = db.execute(select(Message).where(Message.lead_id == lead_id, Message.channel == "whatsapp")).scalars().all()
        assert len(wa_msgs) == 1
        assert (wa_msgs[0].quality_report_json or {}).get("delivery_confirmed") is False
        assert (wa_msgs[0].quality_report_json or {}).get("confirmation_source") == "manual_user_confirmed"


def test_followup_scheduling_timezone_overdue_and_pagination(tmp_path) -> None:
    client, SessionCls = _make_client(tmp_path)
    lead_id, bounce_id = _seed_leads(SessionCls)

    # Timezone math: Friday in Tokyo skips Sat/Sun cleanly to weekday morning
    fri_tokyo = datetime(2026, 12, 25, 1, 0, tzinfo=timezone.utc)  # Fri 10:00 JST
    sug_jp = suggest_next_followup_utc(fri_tokyo, "Asia/Tokyo", business_days_ahead=3, local_hour=10)
    assert "JST" in sug_jp["due_local_label"]
    dt_jp = datetime.fromisoformat(sug_jp["due_at"])
    assert dt_jp.weekday() < 5

    # Schedule overdue follow-up on lead 1
    past_iso = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    r1 = client.post(f"/leads/{lead_id}/followups", json={"channel": "whatsapp", "due_at": past_iso, "note": "Check WA reply"})
    assert r1.status_code == 200
    assert r1.json()["created"] is True
    fu_id_1 = r1.json()["followup"]["id"]
    assert r1.json()["followup"]["is_overdue"] is True

    # Duplicate within 12h prevented
    r_dup = client.post(f"/leads/{lead_id}/followups", json={"channel": "whatsapp", "due_at": past_iso, "note": "Duplicate"})
    assert r_dup.status_code == 200
    assert r_dup.json()["duplicate_prevented"] is True

    # Schedule upcoming follow-up on lead 2
    fut_iso = (datetime.now(timezone.utc) + timedelta(days=4)).isoformat()
    r2 = client.post(f"/leads/{bounce_id}/followups", json={"channel": "instagram", "due_at": fut_iso, "note": "Try IG instead"})
    assert r2.status_code == 200
    fu_id_2 = r2.json()["followup"]["id"]

    # List & paginate
    p1 = client.get("/followups?scope=active&limit=1&offset=0").json()
    p2 = client.get("/followups?scope=active&limit=1&offset=1").json()
    assert p1["total"] == 2
    assert p1["counts"]["overdue"] == 1
    assert p1["counts"]["upcoming"] == 1
    assert p1["has_more"] is True
    assert p1["items"][0]["id"] == fu_id_1  # overdue ranked first
    assert p2["has_more"] is False
    assert p2["items"][0]["id"] == fu_id_2

    # Reschedule & complete
    new_due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    rs = client.patch(f"/leads/{lead_id}/followups/{fu_id_1}", json={"action": "reschedule", "due_at": new_due})
    assert rs.status_code == 200
    assert rs.json()["followup"]["is_overdue"] is False

    done = client.patch(f"/leads/{lead_id}/followups/{fu_id_1}", json={"action": "complete"})
    assert done.status_code == 200
    assert done.json()["followup"]["status"] == "completed"

    canc = client.patch(f"/leads/{bounce_id}/followups/{fu_id_2}", json={"action": "cancel"})
    assert canc.status_code == 200
    assert canc.json()["followup"]["status"] == "cancelled"


def test_validated_transitions_timeline_and_historical_preservation(tmp_path) -> None:
    client, SessionCls = _make_client(tmp_path)
    lead_id, bounce_id = _seed_leads(SessionCls)

    # Cannot transition bounced -> sent
    bad = client.post(f"/leads/{bounce_id}/outreach/outcome", json={"outcome": "sent"})
    assert bad.status_code == 400

    # Cannot mark delivered without confirmation
    bad_del = client.post(f"/leads/{lead_id}/outreach/outcome", json={"outcome": "delivered", "delivery_confirmed": False})
    assert bad_del.status_code == 400

    # Confirm manual WA + IG sends + schedule follow-up
    client.post(f"/leads/{lead_id}/outreach/confirm-sent", json={"channel": "whatsapp", "body": "WA message text"})
    client.post(f"/leads/{lead_id}/outreach/confirm-sent", json={"channel": "instagram", "body": "IG DM text"})
    client.post(f"/leads/{lead_id}/followups", json={"channel": "whatsapp", "note": "Follow up soon"})

    # Log reply -> stops active sequence cleanly
    rep = client.post(f"/leads/{lead_id}/outreach/outcome", json={"outcome": "replied", "channel": "whatsapp", "reply_text": "Yes, send pricing!"})
    assert rep.status_code == 200
    assert rep.json()["canonical_stage"] == "replied"
    with SessionCls() as db:
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead_id)).scalar_one()
        assert seq.state == "replied"

    # Timeline merges email, WA, IG, reply, follow-up, events chronologically with pagination
    tl1 = client.get(f"/leads/{lead_id}/timeline?limit=3&offset=0").json()
    assert tl1["total"] >= 5
    assert tl1["has_more"] is True
    assert tl1["counts_by_channel"]["email"] == 1  # historical email preserved!
    assert tl1["counts_by_channel"]["whatsapp"] == 2  # outbound + reply
    assert tl1["counts_by_channel"]["instagram"] == 1

    # Mark not_interested cancels open follow-ups and suppresses primary email
    ni = client.post(f"/leads/{lead_id}/outreach/outcome", json={"outcome": "not_interested", "note": "No budget"})
    assert ni.status_code == 200
    assert ni.json()["canonical_stage"] == "not_interested"
    tl_after = client.get(f"/leads/{lead_id}/timeline?limit=20&offset=0").json()
    assert tl_after["open_followups_count"] == 0
    with SessionCls() as db:
        sup = db.execute(select(SuppressionEntry).where(SuppressionEntry.value == "owner@aurorasalon.co.uk")).scalar_one_or_none()
        assert sup is not None

    # Bounce timeline exposes honest error_message
    btl = client.get(f"/leads/{bounce_id}/timeline").json()
    assert btl["canonical_stage"] == "bounced"
    assert any("550 5.1.1" in str(ev.get("error_message") or "") for ev in btl["items"])


def test_reply_pipeline_reminders_and_required_loss_reason(tmp_path) -> None:
    client, SessionCls = _make_client(tmp_path)
    lead_id, _ = _seed_leads(SessionCls)

    replied = client.post(
        f"/leads/{lead_id}/outreach/outcome",
        json={"outcome": "replied", "reply_text": "Please send the details."},
    )
    assert replied.status_code == 200

    interested = client.post(
        f"/leads/{lead_id}/outreach/outcome",
        json={
            "outcome": "interested",
            "next_action": "Send the audit overview",
            "next_action_channel": "email",
        },
    )
    assert interested.status_code == 200
    assert interested.json()["canonical_stage"] == "interested"
    first_reminder = interested.json()["next_action_reminder"]
    assert first_reminder["channel"] == "email"
    assert first_reminder["note"] == "Pipeline next action: Send the audit overview"

    meeting = client.post(
        f"/leads/{lead_id}/outreach/outcome",
        json={"outcome": "meeting", "next_action": "Prepare discovery questions"},
    )
    assert meeting.status_code == 200
    assert meeting.json()["canonical_stage"] == "meeting"
    with SessionCls() as db:
        lead = db.get(Lead, lead_id)
        followups = (lead.metadata_json or {}).get("follow_ups", [])
        first = next(item for item in followups if item["id"] == first_reminder["id"])
        current = next(item for item in followups if item["id"] == meeting.json()["next_action_reminder"]["id"])
        assert first["status"] == "cancelled"
        assert current["status"] == "scheduled"
        assert current["note"] == "Pipeline next action: Prepare discovery questions"

    proposal = client.post(
        f"/leads/{lead_id}/outreach/outcome",
        json={"outcome": "proposal", "next_action": "Check proposal decision"},
    )
    assert proposal.status_code == 200
    missing_reason = client.post(
        f"/leads/{lead_id}/outreach/outcome",
        json={"outcome": "lost"},
    )
    assert missing_reason.status_code == 400

    lost = client.post(
        f"/leads/{lead_id}/outreach/outcome",
        json={"outcome": "lost", "loss_reason": "Budget was paused"},
    )
    assert lost.status_code == 200
    assert lost.json()["loss_reason"] == "Budget was paused"
    timeline = client.get(f"/leads/{lead_id}/timeline?limit=30&offset=0").json()
    assert timeline["canonical_stage"] == "lost"
    assert timeline["loss_reason"] == "Budget was paused"
    assert timeline["open_followups_count"] == 0


def test_unknown_inbox_reply_reclassification_preserves_unsubscribe_safety(tmp_path) -> None:
    client, SessionCls = _make_client(tmp_path)
    lead_id, _ = _seed_leads(SessionCls)
    with SessionCls() as db:
        contact = db.execute(select(Contact).where(Contact.lead_id == lead_id)).scalar_one()
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead_id)).scalar_one()
        positive = Message(
            sequence_id=seq.id,
            lead_id=lead_id,
            contact_id=contact.id,
            direction="in",
            channel="email",
            step=0,
            subject="Re: Website",
            body="Yes, interested. Please send it over.",
            status="received",
            sentiment="unknown",
            dry_run=False,
        )
        unsubscribe = Message(
            sequence_id=seq.id,
            lead_id=lead_id,
            contact_id=contact.id,
            direction="in",
            channel="email",
            step=0,
            subject="Re: Website",
            body="Please unsubscribe me.",
            status="received",
            sentiment="unknown",
            dry_run=False,
        )
        db.add_all([positive, unsubscribe])
        db.commit()
        positive_id = positive.id
        unsubscribe_id = unsubscribe.id

    classified = client.post(f"/inbox/{positive_id}/classify")
    assert classified.status_code == 200
    assert classified.json()["sentiment"] == "positive"
    assert classified.json()["changed"] is True

    opted_out = client.post(f"/inbox/{unsubscribe_id}/classify")
    assert opted_out.status_code == 200
    assert opted_out.json()["sentiment"] == "unsubscribe"
    assert opted_out.json()["lead_status"] == "suppressed"
    with SessionCls() as db:
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead_id)).scalar_one()
        suppression = db.execute(
            select(SuppressionEntry).where(
                SuppressionEntry.value == "owner@aurorasalon.co.uk"
            )
        ).scalar_one_or_none()
        assert seq.state == "stopped"
        assert suppression is not None


def test_unknown_inbox_reply_reclassification_preserves_unsubscribe_safety(tmp_path) -> None:
    client, SessionCls = _make_client(tmp_path)
    lead_id, _ = _seed_leads(SessionCls)
    with SessionCls() as db:
        lead = db.get(Lead, lead_id)
        contact = db.execute(select(Contact).where(Contact.lead_id == lead_id)).scalar_one()
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead_id)).scalar_one()
        positive = Message(
            sequence_id=seq.id,
            lead_id=lead_id,
            contact_id=contact.id,
            direction="in",
            channel="email",
            step=0,
            subject="Re: Website",
            body="Yes, interested. Please send it over.",
            status="received",
            sentiment="unknown",
            dry_run=False,
        )
        unsubscribe = Message(
            sequence_id=seq.id,
            lead_id=lead_id,
            contact_id=contact.id,
            direction="in",
            channel="email",
            step=0,
            subject="Re: Website",
            body="Please unsubscribe me.",
            status="received",
            sentiment="unknown",
            dry_run=False,
        )
        db.add_all([positive, unsubscribe])
        db.commit()
        positive_id = positive.id
        unsubscribe_id = unsubscribe.id
        assert lead.status == "qualified"

    classified = client.post(f"/inbox/{positive_id}/classify")
    assert classified.status_code == 200
    assert classified.json()["sentiment"] == "positive"
    assert classified.json()["changed"] is True

    opted_out = client.post(f"/inbox/{unsubscribe_id}/classify")
    assert opted_out.status_code == 200
    assert opted_out.json()["sentiment"] == "unsubscribe"
    assert opted_out.json()["lead_status"] == "suppressed"
    with SessionCls() as db:
        seq = db.execute(select(Sequence).where(Sequence.lead_id == lead_id)).scalar_one()
        suppression = db.execute(
            select(SuppressionEntry).where(
                SuppressionEntry.value == "owner@aurorasalon.co.uk"
            )
        ).scalar_one_or_none()
        assert seq.state == "stopped"
        assert suppression is not None
