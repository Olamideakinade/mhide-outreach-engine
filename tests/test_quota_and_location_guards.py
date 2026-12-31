"""Tests for non-SMB/directory filtering, location mismatch detection,
directory/member email guards, unique-email bounce rate, and /favicon.ico 204.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message
from app.services.data_quality import (
    detect_location_mismatch,
    detect_non_target_entity,
)
from app.services.email_finder import (
    _cap_personal_webmail,
    is_directory_or_member_page,
)
from app.services.inbox_monitor import evaluate_bounce_circuit_breaker


def test_non_target_entity_filter() -> None:
    assert detect_non_target_entity("Die 10 besten im Vergleich 2026", "https://handwerksratgeber.de")[0] is True
    assert detect_non_target_entity("Dachdecker Berlin » die 1052 besten Adressen", "https://die-dachdecker.berlin")[0] is True
    assert detect_non_target_entity("JIA Shanghai_美国室内设计中文网", "https://id-china.com.cn")[0] is True
    assert detect_non_target_entity("Istituto Marangoni", "https://istitutomarangoni.com")[0] is True
    assert detect_non_target_entity("2026 Spring Studio Tour", "https://www.eldoradohillsarts.com")[0] is True

    # Legitimate owner-operated SMBs must NOT be blocked
    assert detect_non_target_entity("Velvet Brow Studio", "https://velvetbrow.co.uk")[0] is False
    assert detect_non_target_entity("Dachbau Janpeter", "https://dachbau-jp.de")[0] is False
    assert detect_non_target_entity("Simon Hamui Studio", "https://simonhamui.com")[0] is False
    assert detect_non_target_entity("Premier Accounting", None)[0] is False


def test_location_mismatch_detection() -> None:
    assert detect_location_mismatch("Fort Worth Roofers", "Mexico City", "MX", website_url="https://lonsmith.com")[0] is True
    assert detect_location_mismatch("Ideal Air of North Texas", "Mexico City", "MX")[0] is True
    assert detect_location_mismatch("Roofing", "Berlin", "DE", email="juan@redbirdroofingtx.com")[0] is True
    assert detect_location_mismatch("Austin Co", "Berlin", "DE", phone="+15125550100")[0] is True
    assert detect_location_mismatch("London Plumbing", "Austin", "US", website_url="https://londonplumbing.co.uk")[0] is True

    # Legitimate global .com / matching ccTLD / local businesses stay allowed
    assert detect_location_mismatch("Tapicería de Salas", "Mexico City", "MX", website_url="https://tapiceria-de-salas.com.mx")[0] is False
    assert detect_location_mismatch("Simon Hamui Studio", "Mexico City", "MX", website_url="https://simonhamui.com")[0] is False
    assert detect_location_mismatch("Dachbau Janpeter", "Berlin", "DE", website_url="https://dachbau-jp.de")[0] is False
    assert detect_location_mismatch("White Rock Realty", "Austin", "US", phone="+15125550199")[0] is False


def test_directory_email_pages_and_personal_cap() -> None:
    assert is_directory_or_member_page("https://unitedrealestatechicago.com/findanagent.htm") is True
    assert is_directory_or_member_page("https://example.org/artists/list") is True
    assert is_directory_or_member_page("https://example.org/2026-spring-studio-tour.html") is True
    assert is_directory_or_member_page("https://velvetbrow.co.uk/contact") is False

    raw = [
        "owner@velvetbrow.co.uk",
        "artist1@gmail.com",
        "artist2@gmail.com",
        "artist3@gmail.com",
        "artist4@yahoo.com",
        "hello@velvetbrow.co.uk",
    ]
    capped = _cap_personal_webmail(raw, max_personal=2)
    assert capped == [
        "owner@velvetbrow.co.uk",
        "artist1@gmail.com",
        "artist2@gmail.com",
        "hello@velvetbrow.co.uk",
    ]


def test_bounce_circuit_breaker_deduplicates_recipient_email(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'cb.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with SessionCls() as db:
        c = Campaign(name="Test", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(c)
        db.flush()
        l1 = Lead(campaign_id=c.id, business_name="A", normalized_name="a", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="osm", source_ref="1")
        l2 = Lead(campaign_id=c.id, business_name="B", normalized_name="b", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="osm", source_ref="2")
        db.add_all([l1, l2])
        db.flush()
        # Same bad email attached to two leads (simulating info@spahomeservices.com double-send)
        ct1 = Contact(lead_id=l1.id, email="bad@same.com", local_part="bad", domain="same.com", source="website")
        ct2 = Contact(lead_id=l2.id, email="bad@same.com", local_part="bad", domain="same.com", source="website")
        db.add_all([ct1, ct2])
        db.flush()
        db.add(Message(lead_id=l1.id, contact_id=ct1.id, direction="out", channel="email", step=1, subject="s", body="b", status="bounced", dry_run=False, sent_at=now))
        db.add(Message(lead_id=l2.id, contact_id=ct2.id, direction="out", channel="email", step=1, subject="s", body="b", status="bounced", dry_run=False, sent_at=now))
        # Plus 19 unique clean sends -> 1/20 = 5.0% (NOT 2/21 = 9.5%!)
        for i in range(19):
            li = Lead(campaign_id=c.id, business_name=f"Ok {i}", normalized_name=f"ok {i}", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="osm", source_ref=f"ok/{i}")
            db.add(li)
            db.flush()
            ci = Contact(lead_id=li.id, email=f"ok{i}@biz{i}.com", local_part=f"ok{i}", domain=f"biz{i}.com", source="website")
            db.add(ci)
            db.flush()
            db.add(Message(lead_id=li.id, contact_id=ci.id, direction="out", channel="email", step=1, subject="s", body="b", status="sent", dry_run=False, sent_at=now))
        db.commit()

        tripped, rate = evaluate_bounce_circuit_breaker(db)
        assert tripped is False
        assert abs(rate - 0.05) < 0.001


def test_favicon_returns_204(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'fav.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)
    r = client.get("/favicon.ico")
    assert r.status_code == 204


def test_hard_bounce_propagates_to_duplicate_email_rows(tmp_path) -> None:
    from app.adapters.base import IncomingEmail
    from app.models import Sequence
    from app.services.inbox_monitor import process_inbound_messages

    engine = create_db_engine(f"sqlite:///{tmp_path / 'bprop.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with SessionCls() as db:
        camp = Campaign(name="Dubai", niche_key="med_spa", city="Dubai", country_code="AE", timezone="Asia/Dubai")
        db.add(camp)
        db.flush()
        l1 = Lead(campaign_id=camp.id, business_name="Branch A", normalized_name="branch a", niche_key="med_spa", city="Dubai", country_code="AE", timezone="Asia/Dubai", status="sent", source="osm", source_ref="ba")
        l2 = Lead(campaign_id=camp.id, business_name="Branch B", normalized_name="branch b", niche_key="med_spa", city="Dubai", country_code="AE", timezone="Asia/Dubai", status="sent", source="osm", source_ref="bb")
        db.add_all([l1, l2])
        db.flush()
        c1 = Contact(lead_id=l1.id, email="info@dup-bounce.com", local_part="info", domain="dup-bounce.com", source="website", verification_status="valid")
        c2 = Contact(lead_id=l2.id, email="info@dup-bounce.com", local_part="info", domain="dup-bounce.com", source="website", verification_status="valid")
        db.add_all([c1, c2])
        db.flush()
        s1 = Sequence(lead_id=l1.id, campaign_id=camp.id, contact_id=c1.id, current_step=1, max_steps=3, state="active")
        s2 = Sequence(lead_id=l2.id, campaign_id=camp.id, contact_id=c2.id, current_step=1, max_steps=3, state="active")
        db.add_all([s1, s2])
        db.flush()
        m1 = Message(sequence_id=s1.id, lead_id=l1.id, contact_id=c1.id, direction="out", step=1, subject="Hi A", body="Body", status="sent", dry_run=False, sent_at=now)
        m2 = Message(sequence_id=s2.id, lead_id=l2.id, contact_id=c2.id, direction="out", step=1, subject="Hi B", body="Body", status="sent", dry_run=False, sent_at=now)
        db.add_all([m1, m2])
        db.commit()

        dsn = IncomingEmail(
            rfc_message_id="<dsn-dup@googlemail.com>",
            from_email="mailer-daemon@googlemail.com",
            subject="Delivery Status Notification (Failure)",
            body="550 5.1.1 Address not found: info@dup-bounce.com",
            is_bounce=True,
        )
        process_inbound_messages(db, [dsn])

        db.refresh(m1)
        db.refresh(m2)
        db.refresh(l1)
        db.refresh(l2)
        db.refresh(c2)
        db.refresh(s2)
        assert m1.status == "bounced"
        assert m2.status == "bounced"
        assert l1.status == "bounced"
        assert l2.status == "bounced"
        assert c2.verification_status == "bounced"
        assert s2.state == "stopped"


def test_autopilot_focuses_owner_operated_niches_only(tmp_path) -> None:
    from app.services.autopilot import _LOW_REPLY_AUTO_EXCLUDED_NICHES, auto_create_next_campaign

    engine = create_db_engine(f"sqlite:///{tmp_path / 'niche.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with SessionCls() as db:
        created = []
        for _ in range(10):
            camp = auto_create_next_campaign(db, now)
            if camp is None:
                break
            created.append(camp.niche_key)
        assert len(created) == 10
        assert all(nk not in _LOW_REPLY_AUTO_EXCLUDED_NICHES for nk in created)


def test_scheduler_deliverability_shield_blocks_risky_contacts(tmp_path) -> None:
    from app.models import Sequence
    from app.services.scheduler import run_scheduler_tick

    engine = create_db_engine(f"sqlite:///{tmp_path / 'shield.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    with SessionCls() as db:
        camp = Campaign(name="Shield", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", status="active")
        db.add(camp)
        db.flush()

        cases = [
            ("Unconfirmed MX", "guess@mxonly.co.uk", "valid", "MX_AVAILABLE_UNCONFIRMED_MAILBOX", True),
            ("Bounced Contact", "dead@salon.co.uk", "bounced", "VERIFIED_PUBLIC_BUSINESS_EMAIL", True),
            ("Dead MX", "hi@nomx.co.uk", "valid", "VERIFIED_PUBLIC_BUSINESS_EMAIL", False),
        ]
        seqs = []
        for idx, (bname, addr, vs, es, mx) in enumerate(cases, start=1):
            ld = Lead(
                campaign_id=camp.id, business_name=bname, normalized_name=bname.lower(),
                niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London",
                source="overpass", source_ref=f"sh/{idx}", status="queued",
            )
            db.add(ld)
            db.flush()
            ct = Contact(
                lead_id=ld.id, email=addr, local_part=addr.split("@")[0], domain=addr.split("@")[1],
                source="website", verification_status=vs, email_status=es, mx_valid=mx, is_primary=True,
            )
            db.add(ct)
            db.flush()
            sq = Sequence(campaign_id=camp.id, lead_id=ld.id, contact_id=ct.id, state="approved", current_step=1, next_send_at=now)
            db.add(sq)
            db.flush()
            db.add(Message(sequence_id=sq.id, lead_id=ld.id, contact_id=ct.id, direction="out", channel="email", step=1, subject="Hi", body="Hello", status="approved"))
            seqs.append(sq)
        db.commit()

        tick = run_scheduler_tick(db, now_utc=now, dry_run_override=True, ignore_time_window=True, max_to_send_this_tick=5)
        assert tick.sent == 0
        assert tick.skipped_suppressed == 3
        for sq in seqs:
            db.refresh(sq)
            assert sq.state == "stopped"
            assert (sq.stop_reason or "").startswith("blocked_")


