"""Verify GET /inbox returns both original outbound sent_at and inbound received_at."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message


def test_inbox_returns_original_sent_and_received_timestamps(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'inbox_ts.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov

    sent_ts = datetime(2026, 12, 28, 14, 15, tzinfo=timezone.utc)
    older_sent_ts = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
    recv_ts = datetime(2026, 12, 29, 10, 33, tzinfo=timezone.utc)

    with SessionCls() as db:
        camp = Campaign(name="Test Camp", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()

        lead = Lead(
            campaign_id=camp.id,
            business_name="Velvet Studio",
            normalized_name="velvet studio",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            source="overpass",
            source_ref="ts/1",
            status="replied",
        )
        db.add(lead)
        db.flush()

        contact = Contact(
            lead_id=lead.id,
            email="owner@velvetstudio.co.uk",
            local_part="owner",
            domain="velvetstudio.co.uk",
            source="website",
            is_primary=True,
        )
        db.add(contact)
        db.flush()

        # Exact thread match outbound
        db.add(Message(
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject="Direct bookings idea",
            body="Hello",
            rfc_message_id="<orig-1@mhide.dev>",
            status="sent",
            sent_at=sent_ts,
        ))
        # Older unrelated outbound
        db.add(Message(
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject="Old test",
            body="Hi",
            rfc_message_id="<older@mhide.dev>",
            status="sent",
            sent_at=older_sent_ts,
        ))
        # Inbound reply
        db.add(Message(
            lead_id=lead.id,
            contact_id=contact.id,
            direction="in",
            step=1,
            subject="Re: Direct bookings idea",
            body="Thanks, send two ideas.",
            in_reply_to="<orig-1@mhide.dev>",
            status="received",
            sentiment="positive",
            received_at=recv_ts,
        ))
        db.commit()

    client = TestClient(app)
    res = client.get("/inbox")
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 1
    assert items[0]["sent_at"].startswith("2026-12-28T14:15:00")
    assert items[0]["original_sent_at"].startswith("2026-12-28T14:15:00")
    assert items[0]["received_at"].startswith("2026-12-29T10:33:00")
