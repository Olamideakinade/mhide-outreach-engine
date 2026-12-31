"""Tests for multi-mailbox failover rotation, warm-up caps, and radar stream campaigns."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.base import OutgoingEmail, SendResult
from app.config import Settings
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message, Sequence
from app.services.mailboxes import (
    MailboxRouter,
    add_or_update_mailbox,
    mailbox_status,
    warmup_cap,
)
from app.services.scheduler import run_scheduler_tick, set_runtime_setting


def test_multi_mailbox_warmup_and_api_crud(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'mb.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    # Add a backup mailbox via API (skip live SMTP login in unit test)
    r_add = client.post(
        "/settings/mailboxes",
        json={
            "email": "backup@gmail.com",
            "app_password": "abcd efgh ijkl mnop",
            "label": "Backup Gmail",
            "daily_cap": 15,
            "test_connection": False,
        },
    )
    assert r_add.status_code == 200
    body = r_add.json()
    assert body["saved"] is True
    assert body["email"] == "backup@gmail.com"
    # Password must NEVER appear in API responses
    assert "abcdefghijklmnop" not in str(body)

    # List returns primary + backup with day-0 warm-up cap (5/day)
    r_list = client.get("/settings/mailboxes")
    assert r_list.status_code == 200
    mbs = {m["email"]: m for m in r_list.json()["mailboxes"]}
    assert "backup@gmail.com" in mbs
    assert mbs["backup@gmail.com"]["effective_cap"] == 5
    assert mbs["backup@gmail.com"]["warming_up"] is True

    # Warm-up ramp grows +2/day up to configured cap
    cfg = Settings(app_env="test", sender_email="primary@gmail.com", smtp_password="pass")
    old_rec = {
        "email": "backup@gmail.com",
        "daily_cap": 15,
        "added_at": (datetime.now(timezone.utc) - timedelta(days=5)).isoformat(),
    }
    assert warmup_cap(old_rec, cfg) == 15

    # Toggle off & delete
    r_tog = client.patch("/settings/mailboxes/backup%40gmail.com/toggle", json={"enabled": False})
    assert r_tog.status_code == 200
    assert client.delete("/settings/mailboxes/backup%40gmail.com").status_code == 200


def test_mailbox_router_fails_over_on_cap_and_limit(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'failover.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    cfg = Settings(app_env="test", sender_email="primary@gmail.com", smtp_password="primarypassword")

    with SessionCls() as db:
        add_or_update_mailbox(
            db,
            cfg,
            email="backup@gmail.com",
            app_password="backuppassword16",
            label="Backup",
            daily_cap=10,
        )
        # Seed primary already at its daily cap (15/15)
        set_runtime_setting(db, "daily_cap", 15)
        camp = Campaign(name="Test", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(camp)
        db.flush()
        ld = Lead(campaign_id=camp.id, business_name="A", normalized_name="a", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="osm", source_ref="1")
        db.add(ld)
        db.flush()
        for i in range(15):
            db.add(Message(
                lead_id=ld.id, direction="out", channel="email", step=1,
                subject=f"S{i}", body="B", status="sent", dry_run=False, sent_at=now,
                quality_report_json={"sender_mailbox": "primary@gmail.com"},
            ))
        db.commit()

        router = MailboxRouter(db, cfg, now=now)
        sent_via: list[str] = []

        class _FakeAdapter:
            def __init__(self, addr: str, limit_hit: bool = False):
                self.addr = addr
                self.limit_hit = limit_hit

            def send(self, payload: OutgoingEmail, *, dry_run: bool = True, **kw):
                if self.limit_hit:
                    return SendResult(success=False, error="mailbox_limit: 5.4.5 daily sending limit", dry_run=dry_run)
                sent_via.append(payload.from_email)
                return SendResult(success=True, rfc_message_id="<ok@x>", dry_run=dry_run)

        for slot in router.slots:
            slot.adapter = _FakeAdapter(slot.email)  # type: ignore[assignment]

        res = router.send(
            OutgoingEmail(to_email="owner@biz.com", subject="Hi", body="Hello", from_email="primary@gmail.com", from_name="Mhide"),
            dry_run=False,
        )
        assert res.success is True
        assert res.sender_mailbox == "backup@gmail.com"
        assert sent_via == ["backup@gmail.com"]

        # Test failover when primary isn't at DB cap yet, but Google returns 5.4.5 sending limit!
        set_runtime_setting(db, "daily_cap", 25)
        router2 = MailboxRouter(db, cfg, now=now)
        router2.slots[0].adapter = _FakeAdapter("primary@gmail.com", limit_hit=True)  # type: ignore[assignment]
        router2.slots[1].adapter = _FakeAdapter("backup@gmail.com", limit_hit=False)  # type: ignore[assignment]
        res2 = router2.send(
            OutgoingEmail(to_email="owner2@biz.com", subject="Hi", body="Hello", from_email="primary@gmail.com", from_name="Mhide"),
            dry_run=False,
        )
        assert res2.success is True
        assert res2.sender_mailbox == "backup@gmail.com"

        st_map = {m["email"]: m for m in mailbox_status(db, cfg)}
        assert st_map["primary@gmail.com"]["status"] == "paused"


def test_scheduler_uses_backup_remaining_when_primary_exceeded_lowered_cap(tmp_path) -> None:
    """When primary sent 27 earlier and cap was lowered to 15 (while backup has 0/5),
    scheduler MUST still send through the clean backup mailbox instead of computing 20-27=-7.
    """
    engine = create_db_engine(f"sqlite:///{tmp_path / 'overcap.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    now = datetime.now(timezone.utc)
    cfg = Settings(app_env="test", sender_email="primary@gmail.com", smtp_password="primarypassword")

    with SessionCls() as db:
        add_or_update_mailbox(
            db,
            cfg,
            email="backup@gmail.com",
            app_password="backuppassword16",
            label="Backup",
            daily_cap=15,
        )
        set_runtime_setting(db, "daily_cap", 15)
        set_runtime_setting(db, "circuit_breaker_tripped", True)
        camp = Campaign(name="Test", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", status="active")
        db.add(camp)
        db.flush()

        # Primary already sent 27 today (exceeds 15 + 5 = 20!) and bounced 5 (resting)
        ld0 = Lead(campaign_id=camp.id, business_name="Old", normalized_name="old", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="osm", source_ref="0")
        db.add(ld0)
        db.flush()
        for i in range(27):
            db.add(Message(
                lead_id=ld0.id, direction="out", channel="email", step=1,
                subject=f"S{i}", body="B",
                status="bounced" if i < 5 else "sent",
                dry_run=False, sent_at=now,
                quality_report_json={"sender_mailbox": "primary@gmail.com"},
            ))

        # Queue 1 clean lead ready to go
        ld1 = Lead(campaign_id=camp.id, business_name="Velvet Studio", normalized_name="velvet studio", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="osm", source_ref="1", status="queued")
        db.add(ld1)
        db.flush()
        ct1 = Contact(lead_id=ld1.id, email="hello@velvet.co.uk", local_part="hello", domain="velvet.co.uk", source="website", verification_status="valid", email_status="VERIFIED_PUBLIC_BUSINESS_EMAIL", mx_valid=True, is_primary=True)
        db.add(ct1)
        db.flush()
        sq1 = Sequence(campaign_id=camp.id, lead_id=ld1.id, contact_id=ct1.id, state="approved", current_step=1, next_send_at=now)
        db.add(sq1)
        db.flush()
        db.add(Message(sequence_id=sq1.id, lead_id=ld1.id, contact_id=ct1.id, direction="out", channel="email", step=1, subject="Velvet Studio booking idea", body="Hi Velvet Studio team,\n\nI noticed a simple improvement for booking on mobile.\n\nI'm Mhide, an independent web developer. Would you be open to two ideas?\n\nBest,\nMhide\n\nIf this isn't relevant, just reply 'no' and I won't reach out again.", status="approved"))
        db.commit()

        router = MailboxRouter(db, cfg, now=now)
        assert router.remaining_capacity() == 5

        sent_via: list[str] = []

        class _FakeOk:
            def send(self, payload: OutgoingEmail, *, dry_run: bool = True, **kw):
                sent_via.append(payload.from_email)
                return SendResult(success=True, rfc_message_id="<bkp@x>", dry_run=dry_run)

        for slot in router.slots:
            slot.adapter = _FakeOk()  # type: ignore[assignment]

        tick = run_scheduler_tick(db, mailer=router, now_utc=now, dry_run_override=False, ignore_time_window=True, settings=cfg)
        assert tick.sent == 1
        assert sent_via == ["backup@gmail.com"]


def test_stream_campaigns_presets_and_creation(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'streams.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    rp = client.get("/presets")
    assert rp.status_code == 200
    keys = {s["key"] for s in rp.json()["stream_presets"]}
    assert keys == {"new_company_registry", "web3_builder", "linktree_brand", "indie_mvp"}

    for stream_key, expected_niche in (
        ("new_company_registry", "new_companies"),
        ("web3_builder", "web3_builders"),
        ("linktree_brand", "linktree_brands"),
        ("indie_mvp", "indie_mvps"),
    ):
        rc = client.post(
            "/campaigns",
            json={"niche_key": expected_niche, "sources": [stream_key], "daily_cap": 10},
        )
        assert rc.status_code == 201
        created = rc.json()
        assert created["niche_key"] == expected_niche
        assert (created.get("sources") or created.get("sources_json")) == [stream_key]
