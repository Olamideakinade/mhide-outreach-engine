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
