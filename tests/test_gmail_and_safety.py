"""Phase 5 tests: Gmail adapter, timezone windows, ramp caps, idempotency, replies, bounces, circuit breaker."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import IncomingEmail, MailerAdapter, OutgoingEmail, SendResult
from app.adapters.gmail_smtp import GmailSMTPAdapter, parse_raw_inbound_email
from app.adapters.llm import OPT_OUT_LINE
from app.config import Settings, get_settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, Message, Sequence, SuppressionEntry
from app.services.inbox_monitor import (
    classify_reply_sentiment,
    evaluate_bounce_circuit_breaker,
    process_inbound_messages,
)
from app.services.scheduler import (
    is_in_local_send_window,
    next_window_start_utc,
    run_scheduler_tick,
    set_runtime_setting,
)


def _make_session(tmp_path: Path) -> Session:
    db_file = tmp_path / "phase5.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    init_db(target_engine=eng, settings=Settings(_env_file=None, database_url=url))
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)()


class _FakeMailer(MailerAdapter):
    name = "fake"

    def __init__(self) -> None:
        self.sent: list[tuple[OutgoingEmail, bool]] = []
        self._counter = 0

    def send(self, email: OutgoingEmail, *, dry_run: bool = True) -> SendResult:
        self._counter += 1
        self.sent.append((email, dry_run))
        return SendResult(
            success=True,
            rfc_message_id=f"<msg-{self._counter}@test.local>",
            thread_ref=email.references or f"<msg-{self._counter}@test.local>",
            dry_run=dry_run,
        )

    def fetch_recent_inbound(self, *, since: datetime | None = None) -> list[IncomingEmail]:
        return []


def _seed_approved_lead(
    db: Session,
    camp: Campaign,
    *,
    name: str,
    email: str,
    tz: str = "Europe/London",
    step: int = 1,
    seq_state: str = "approved",
) -> tuple[Lead, Contact, Sequence]:
    lead = Lead(
        campaign_id=camp.id,
        business_name=name,
        normalized_name=name.lower(),
        niche_key="dentist",
        city=camp.city,
        country_code=camp.country_code,
        timezone=tz,
        website_url=f"http://{email.split('@')[1]}",
        root_domain=email.split("@")[1],
        status="queued",
        need_score=80,
        need_bucket="hot",
        source="nominatim",
        source_ref=f"node/{email}",
    )
    db.add(lead)
    db.flush()
    contact = Contact(
        lead_id=lead.id,
        email=email,
        local_part=email.split("@")[0],
        domain=email.split("@")[1],
        source="website",
        syntax_valid=True,
        mx_valid=True,
        verification_status="valid",
        is_primary=True,
    )
    db.add(contact)
    db.flush()
    seq = Sequence(
        lead_id=lead.id,
        campaign_id=camp.id,
        contact_id=contact.id,
        current_step=step,
        max_steps=3,
        state=seq_state,
        next_send_at=datetime(2026, 12, 21, 9, 0, tzinfo=timezone.utc),
    )
    db.add(seq)
    db.flush()

    body_1 = (
        f"Hi {name} team,\n\nI checked your site in {camp.city} and noticed it loads over HTTP "
        f"without HTTPS security. Fixing that helps convert more local search visitors into "
        f"bookings. Would you be open to a quick 60-second audit?\n\nBest,\nMhide\n\n{OPT_OUT_LINE}"
    )
    body_2 = (
        f"Hi {name} team,\n\nJust floating this back up in case it got buried. Fast mobile "
        f"pages and clear calls to action make a noticeable difference for inquiries.\n\nBest,\nMhide"
    )
    body_3 = (
        f"Hi {name} team,\n\nI won't crowd your inbox. If refreshing the site ever becomes a "
        f"priority, feel free to reply anytime.\n\nBest,\nMhide"
    )
    msgs = [
        Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject=f"quick idea for {name}",
            body=body_1,
            status="sent" if step > 1 else "approved",
            rfc_message_id=f"<orig-{lead.id}@test.local>" if step > 1 else None,
            sent_at=datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc) if step > 1 else None,
        ),
        Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=2,
            subject=f"Re: quick idea for {name}",
            body=body_2,
            status="approved",
        ),
        Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=3,
            subject=f"Re: quick idea for {name}",
            body=body_3,
            status="approved",
        ),
    ]
    db.add_all(msgs)
    db.commit()
    return lead, contact, seq


def test_gmail_adapter_dry_run_and_unconfigured_guard() -> None:
    cfg = Settings(_env_file=None, smtp_password="")
    adapter = GmailSMTPAdapter(settings=cfg)
    assert adapter.is_configured is False

    out = OutgoingEmail(
        to_email="hello@example.com",
        subject="quick idea",
        body="Hi there",
        from_email="mhide.dev@gmail.com",
        from_name="Mhide",
    )
    dry = adapter.send(out, dry_run=True)
    assert dry.success is True
    assert dry.dry_run is True
    assert dry.rfc_message_id is not None

    live = adapter.send(out, dry_run=False)
    assert live.success is False
    assert "SMTP_PASSWORD" in (live.error or "")


def test_parse_raw_inbound_reply_and_bounce() -> None:
    reply_msg = EmailMessage()
    reply_msg["From"] = "Dr. Sarah <sarah@clinic.example>"
    reply_msg["To"] = "mhide.dev@gmail.com"
    reply_msg["Subject"] = "Re: quick idea"
    reply_msg["Message-ID"] = "<reply-1@clinic.example>"
    reply_msg["In-Reply-To"] = "<orig-1@test.local>"
    reply_msg.set_content("Sounds good, send it over!\n\nOn Mon Mhide wrote:\n> reply 'no'")
    parsed_reply = parse_raw_inbound_email(reply_msg.as_bytes())
    assert parsed_reply.is_bounce is False
    assert parsed_reply.from_email == "sarah@clinic.example"
    assert parsed_reply.in_reply_to == "<orig-1@test.local>"

    bounce_msg = EmailMessage()
    bounce_msg["From"] = "Mail Delivery Subsystem <mailer-daemon@googlemail.com>"
    bounce_msg["Subject"] = "Delivery Status Notification (Failure)"
    bounce_msg["Message-ID"] = "<bounce-1@googlemail.com>"
    bounce_msg.set_content("Address not found: your message wasn't delivered to dead@clinic.example.")
    parsed_bounce = parse_raw_inbound_email(bounce_msg.as_bytes())
    assert parsed_bounce.is_bounce is True


def test_timezone_window_and_weekend_skip() -> None:
    cfg = Settings(_env_file=None)
    # Monday 2026-12-21 09:30 UTC -> inside London window (08:30-11:30), outside Austin (03:30 CST)
    mon_930 = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)
    assert is_in_local_send_window(mon_930, "Europe/London", settings=cfg) is True
    assert is_in_local_send_window(mon_930, "America/Chicago", settings=cfg) is False

    # Saturday 2026-12-26 09:30 UTC -> blocked on weekends
    sat_930 = datetime(2026, 12, 26, 9, 30, tzinfo=timezone.utc)
    assert is_in_local_send_window(sat_930, "Europe/London", settings=cfg) is False

    # Next window from Saturday rolls forward to Monday morning
    nxt = next_window_start_utc(sat_930, "Europe/London", min_days_ahead=0, settings=cfg)
    assert nxt.weekday() == 0


def test_scheduler_followup_priority_threading_cap_and_idempotency(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="London Dentists",
            country_code="GB",
            city="London",
            timezone="Europe/London",
            niche_key="dentist",
        )
        db.add(camp)
        db.commit()

        # New lead at Step 1 vs existing lead due for Step 2 follow-up
        _lead1, _c1, seq_new = _seed_approved_lead(
            db, camp, name="New Clinic", email="hello@newclinic.example", step=1, seq_state="approved"
        )
        _lead2, _c2, seq_fu = _seed_approved_lead(
            db, camp, name="Active Clinic", email="hello@activeclinic.example", step=2, seq_state="active"
        )

        mailer = _FakeMailer()
        now = datetime(2026, 12, 21, 9, 30, tzinfo=timezone.utc)  # Monday morning London

        # Send 1 email: follow-up (step 2) MUST go before new step 1 lead!
        t1 = run_scheduler_tick(db, mailer=mailer, now_utc=now, max_to_send_this_tick=1)
        assert t1.sent == 1
        assert mailer.sent[0][0].to_email == "hello@activeclinic.example"
        assert mailer.sent[0][0].in_reply_to == f"<orig-{seq_fu.lead_id}@test.local>"

        # Now lower daily cap to 1 — next tick MUST pause!
        set_runtime_setting(db, "daily_cap", 1)
        t_cap = run_scheduler_tick(db, mailer=mailer, now_utc=now, max_to_send_this_tick=1)
        assert t_cap.paused is True
        assert "daily_cap_reached" in (t_cap.pause_reason or "")
        assert len(mailer.sent) == 1

        # Raise cap and send step 1
        set_runtime_setting(db, "daily_cap", 15)
        t2 = run_scheduler_tick(db, mailer=mailer, now_utc=now, max_to_send_this_tick=1)
        assert t2.sent == 1
        assert mailer.sent[1][0].to_email == "hello@newclinic.example"

        # Running again with nothing due sends 0 (no double-sends!)
        t3 = run_scheduler_tick(db, mailer=mailer, now_utc=now, max_to_send_this_tick=5)
        assert t3.sent == 0
        assert len(mailer.sent) == 2

        db.refresh(seq_new)
        db.refresh(seq_fu)
        assert seq_new.current_step == 2 and seq_new.state == "active"
        assert seq_fu.current_step == 3 and seq_fu.state == "active"
    finally:
        db.close()


def test_sentiment_strips_quoted_opt_out_line() -> None:
    body = "Yes, sounds good! Send it over.\n\n> If this isn't relevant, just reply 'no'."
    assert classify_reply_sentiment(body) == "positive"
    assert classify_reply_sentiment("No") == "unsubscribe"
    assert classify_reply_sentiment("Please remove me from your list.") == "unsubscribe"
    assert classify_reply_sentiment("I am out of office until Monday.") == "ooo"
    assert classify_reply_sentiment("Not interested, we already have a website.") == "not_interested"
    assert classify_reply_sentiment("How much does a redesign usually cost?") == "question"


def test_reply_stop_unsubscribe_bounce_and_circuit_breaker(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="UK Clinics",
            country_code="GB",
            city="London",
            timezone="Europe/London",
            niche_key="clinic",
        )
        db.add(camp)
        db.commit()

        l_pos, _c_pos, s_pos = _seed_approved_lead(db, camp, name="Pos", email="pos@clinic.example", step=2, seq_state="active")
        l_unsub, _c_unsub, s_unsub = _seed_approved_lead(db, camp, name="Uns", email="uns@clinic.example", step=2, seq_state="active")
        l_bnc, c_bnc, s_bnc = _seed_approved_lead(db, camp, name="Bnc", email="bnc@clinic.example", step=2, seq_state="active")

        # Seed 10 real sent emails so bounce circuit breaker sample threshold (>=10) activates
        now = datetime.now(timezone.utc)
        for i in range(9):
            db.add(
                Message(
                    sequence_id=s_pos.id,
                    lead_id=l_pos.id,
                    direction="out",
                    step=1,
                    subject=f"seed {i}",
                    body="seed",
                    status="sent",
                    dry_run=False,
                    sent_at=now - timedelta(hours=1),
                )
            )
        # Mark l_bnc's sent message as real send too (1 bounce / 10 real sends = 10% > 5%!)
        bnc_msg = db.query(Message).filter_by(sequence_id=s_bnc.id, step=1).one()
        bnc_msg.dry_run = False
        bnc_msg.sent_at = now - timedelta(hours=1)
        db.commit()

        inbound = [
            IncomingEmail(
                rfc_message_id="<in-pos@clinic.example>",
                from_email="pos@clinic.example",
                subject="Re: quick idea",
                body="Interested! Please send over a quick audit.",
                in_reply_to=f"<orig-{l_pos.id}@test.local>",
            ),
            IncomingEmail(
                rfc_message_id="<in-unsub@clinic.example>",
                from_email="uns@clinic.example",
                subject="Re: quick idea",
                body="No",
                in_reply_to=f"<orig-{l_unsub.id}@test.local>",
            ),
            IncomingEmail(
                rfc_message_id="<in-bounce@googlemail.com>",
                from_email="mailer-daemon@googlemail.com",
                subject="Delivery Status Notification (Failure)",
                body="Delivery failed permanently to bnc@clinic.example (550 User unknown).",
                is_bounce=True,
            ),
        ]

        cb_cfg = Settings(
            _env_file=None,
            bounce_rate_pause_threshold=0.05,
            bounce_min_sent_sample=10,
        )
        summary = process_inbound_messages(db, inbound, settings=cb_cfg)
        assert summary.replies_matched == 2
        assert summary.unsubscribes_processed == 1
        assert summary.bounces_processed == 1
        assert summary.circuit_breaker_tripped is True
        assert summary.bounce_rate >= 0.05

        db.refresh(s_pos)
        db.refresh(s_unsub)
        db.refresh(s_bnc)
        db.refresh(c_bnc)
        assert s_pos.state == "replied"
        assert s_unsub.state == "stopped" and s_unsub.stop_reason == "unsubscribe"
        assert s_bnc.state == "stopped" and s_bnc.stop_reason == "hard_bounce"
        assert c_bnc.verification_status == "bounced"

        # Both unsubscribe & hard bounce are permanently suppressed
        sup_vals = {r.value for r in db.query(SuppressionEntry).all()}
        assert "uns@clinic.example" in sup_vals
        assert "bnc@clinic.example" in sup_vals

        # Duplicate poll ignores already-ingested RFC message IDs
        dup = process_inbound_messages(db, inbound)
        assert dup.duplicates_ignored == 3

        # Scheduler now refuses to send because circuit breaker is tripped
        tick = run_scheduler_tick(db, mailer=_FakeMailer(), ignore_time_window=True)
        assert tick.paused is True
        assert "Bounce rate" in (tick.pause_reason or "")
    finally:
        db.close()


def test_phase5_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "api5.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DRY_RUN", "true")
    monkeypatch.setenv("SMTP_PASSWORD", "")
    monkeypatch.setenv("DEFAULT_DAILY_CAP", "15")
    get_settings.cache_clear()

    import app.db as app_db
    import app.main as app_main

    SessionCls = sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)

    def _override_db():
        db = SessionCls()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr(app_db, "engine", eng)
    monkeypatch.setattr(app_main, "init_db", lambda: init_db(target_engine=eng))
    monkeypatch.setattr(app_main, "get_db_diagnostics", lambda: {"dialect": "sqlite"})

    app = app_main.create_app()
    app.dependency_overrides[app_db.get_db] = _override_db

    with TestClient(app) as client:
        st = client.get("/outreach/status")
        assert st.status_code == 200
        assert st.json()["daily_cap"] == 15
        assert st.json()["dry_run"] is True

        upd = client.patch("/settings/runtime", json={"daily_cap": 99, "global_pause": True})
        assert upd.status_code == 200
        assert upd.json()["daily_cap"] == 30  # clamped to Gmail ceiling!
        assert upd.json()["global_pause"] is True

        tick = client.post("/outreach/tick", json={"ignore_time_window": True})
        assert tick.status_code == 200
        assert tick.json()["paused"] is True

        sup = client.post("/suppression", json={"value": "DoNotEmail@Brand.com", "entry_type": "email"})
        assert sup.status_code == 201
        assert sup.json()["value"] == "donotemail@brand.com"

        sup_list = client.get("/suppression")
        assert sup_list.status_code == 200
        assert len(sup_list.json()) == 1

        self_test = client.post("/mail/send-test")
        assert self_test.status_code == 200
        assert self_test.json()["success"] is True
        assert self_test.json()["dry_run"] is True

        conn = client.post("/mail/test-connection")
        assert conn.status_code == 200
        assert conn.json()["ok"] is False

    get_settings.cache_clear()
