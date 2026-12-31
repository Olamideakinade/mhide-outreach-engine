"""Phase 3 (P0.4) & Part B Outreach Quality tests: SMTP reliability, bounce reasons & 20-profile composer audit."""

from __future__ import annotations

import smtplib
import socket

from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.base import IncomingEmail
from app.adapters.gmail_smtp import classify_smtp_error
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.services.inbox_monitor import extract_bounce_reason, process_inbound_messages
from app.services.outreach_composer import (
    _BANNED_PHRASES,
    audit_channel_message,
    build_business_dossier,
    compose_multichannel_outreach,
)

import re


def test_smtp_error_classification_and_bounce_reason_extraction() -> None:
    cat, retry, _ = classify_smtp_error(OSError(101, "Network is unreachable"))
    assert cat == "transient_network" and retry is True

    cat_to, retry_to, _ = classify_smtp_error(socket.timeout("timed out"))
    assert cat_to == "transient_network" and retry_to is True

    cat_auth, retry_auth, _ = classify_smtp_error(smtplib.SMTPAuthenticationError(535, b"Bad credentials"))
    assert cat_auth == "auth_error" and retry_auth is False

    cat_rcpt, retry_rcpt, _ = classify_smtp_error(smtplib.SMTPRecipientsRefused({"bad@x.com": (550, b"No such user")}))
    assert cat_rcpt == "permanent_recipient" and retry_rcpt is False

    assert "550 5.1.1" in extract_bounce_reason(
        "Delivery Status Notification (Failure)",
        "The response was: 550 5.1.1 The email account that you tried to reach does not exist.",
    )
    assert "Address not found" in extract_bounce_reason("Address not found", "User unknown")
    assert "Mailbox full" in extract_bounce_reason("Failure", "Recipient mailbox full")


def test_bounce_sets_error_message_on_both_outbound_and_inbound(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'bounce.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    with SessionCls() as db:
        c = Campaign(name="Test", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London")
        db.add(c)
        db.flush()
        lead = Lead(campaign_id=c.id, business_name="Glow Salon", normalized_name="glow salon", niche_key="salon_spa", city="London", country_code="GB", timezone="Europe/London", source="overpass", source_ref="n/1")
        db.add(lead)
        db.flush()
        ct = Contact(lead_id=lead.id, email="bad@nonexistent-example.co.uk", local_part="bad", domain="nonexistent-example.co.uk", source="website", verification_status="valid", is_primary=True)
        db.add(ct)
        db.flush()
        seq = Sequence(campaign_id=c.id, lead_id=lead.id, contact_id=ct.id, state="active", current_step=2)
        db.add(seq)
        db.flush()
        out_m = Message(sequence_id=seq.id, lead_id=lead.id, contact_id=ct.id, direction="out", step=1, subject="Hi", body="Body", status="sent", dry_run=False)
        db.add(out_m)
        db.commit()

        summary = process_inbound_messages(
            db,
            [
                IncomingEmail(
                    rfc_message_id="<dsn-1@google.com>",
                    from_email="mailer-daemon@googlemail.com",
                    subject="Delivery Status Notification (Failure)",
                    body="Message not delivered to bad@nonexistent-example.co.uk. 550 5.1.1 Address does not exist.",
                    is_bounce=True,
                )
            ],
        )
        assert summary.bounces_processed == 1
        db.refresh(out_m)
        assert out_m.status == "bounced"
        assert out_m.error_message and "550 5.1.1" in out_m.error_message
        in_m = db.query(Message).filter(Message.direction == "in", Message.status == "bounced").one()
        assert in_m.error_message == out_m.error_message


def _make_profile(
    idx: int,
    name: str,
    niche: str,
    city: str,
    cc: str,
    *,
    website_url: str | None = None,
    social_url: str | None = None,
    ws: str = "NO_WEBSITE_FOUND",
    opp: str | None = None,
    has_https: bool = True,
    has_viewport: bool = True,
    has_form: bool = True,
    has_booking: bool = True,
    has_title: bool = True,
    has_meta: bool = True,
    has_h1: bool = True,
    pagespeed: int | None = None,
    double_checked: bool = False,
    services: list[str] | None = None,
    mp: str | None = None,
    excerpt: str = "",
) -> Lead:
    meta: dict = {"website_status": ws}
    if double_checked:
        meta["website_double_checked"] = True
    if services:
        meta["services_found"] = services
    if mp:
        meta["marketplace_platform"] = mp
    if opp:
        meta["opportunity_type"] = opp
    lead = Lead(
        id=idx,
        campaign_id=1,
        business_name=name,
        normalized_name=name.lower(),
        niche_key=niche,
        city=city,
        country_code=cc,
        timezone="UTC",
        website_url=website_url,
        social_url=social_url,
        opportunity_type=opp,
        source="overpass",
        source_ref=f"n/{idx}",
        metadata_json=meta,
    )
    if website_url:
        lead.audit = WebsiteAudit(
            lead_id=idx,
            final_url=website_url,
            reachable=(ws in ("WORKING", "WORKING_WITH_REDIRECT")),
            has_https=has_https,
            ssl_valid=has_https,
            has_mobile_viewport=has_viewport,
            mobile_pagespeed_score=pagespeed,
            has_contact_form=has_form,
            has_booking_cta=has_booking,
            has_title=has_title,
            has_meta_description=has_meta,
            has_h1=has_h1,
            website_status=ws,
            opportunity_type=opp,
            raw_excerpt=excerpt,
        )
    return lead


def test_twenty_diverse_business_profiles_outreach_quality() -> None:
    profiles = [
        _make_profile(1, "Beauty Lounge Ladies Salon", "salon_spa", "Dubai", "AE", website_url="https://beautylounge.ae", ws="BOT_PROTECTED"),
        _make_profile(2, "Velvet Brow Studio", "salon_spa", "London", "GB", social_url="https://www.fresha.com/a/velvet-brow", mp="Fresha", ws="NO_WEBSITE_FOUND", double_checked=True),
        _make_profile(3, "Aura Hair Bar", "salon_spa", "Austin", "US", social_url="https://instagram.com/aurahair", ws="NO_WEBSITE_FOUND", double_checked=True),
        _make_profile(4, "Oakwood Dental Practice", "dentist", "Manchester", "GB", website_url="http://oakwooddental.co.uk", ws="WORKING", has_https=False, services=["family dentistry", "implants"]),
        _make_profile(5, "Clear Smile Clinic", "dentist", "Dubai", "AE", website_url="https://clearsmile.ae", ws="WORKING", has_title=False, has_meta=False, has_h1=False, services=["veneers", "whitening"]),
        _make_profile(6, "Bistro Marais", "restaurant", "Paris", "FR", website_url="https://bistromarais.fr", ws="WORKING", has_viewport=False, excerpt="Bienvenue au Bistro Marais. Notre cuisine, nos services et réservations à Paris."),
        _make_profile(7, "Pizzeria Bella", "restaurant", "Austin", "US", website_url=None, ws="NO_WEBSITE_FOUND", double_checked=False),
        _make_profile(8, "Apex Roofing", "roofer_contractor", "Dallas", "US", website_url="https://apexroofing.business.site", ws="CONFIRMED_OFFLINE"),
        _make_profile(9, "Thames Plumbing", "plumber", "London", "GB", website_url="https://thamesplumb.co.uk", ws="CONNECTION_TIMEOUT"),
        _make_profile(10, "Nordic Air HVAC", "hvac", "Berlin", "DE", website_url="https://nordichvac.de", ws="WORKING", has_form=False, has_booking=False, excerpt="Willkommen bei Nordic Air. Unsere Leistungen, Wartung, Kontakt und Termine in Berlin."),
        _make_profile(11, "Carter & Co Law", "law_firm", "London", "GB", website_url="https://carterlaw.co.uk", ws="WORKING", opp="WELL_BUILT_WEBSITE"),
        _make_profile(12, "Studio Verre Interiors", "interior_design", "Sydney", "AU", website_url="https://studioverre.com.au", ws="WORKING", pagespeed=38),
        _make_profile(13, "Luxe MedSpa", "med_spa", "Miami", "US", website_url="https://luxemedspa.com", ws="WORKING", opp="MOBILE_APP_OPPORTUNITY", services=["skin treatments"]),
        _make_profile(14, "Peak Performance Gym", "gym_fitness", "Toronto", "CA", website_url="https://peakgym.ca", ws="UNKNOWN"),
        _make_profile(15, "Clínica Sol", "clinic", "Madrid", "ES", website_url=None, ws="NO_WEBSITE_FOUND", double_checked=True),
        _make_profile(16, "Herengracht Makelaars", "real_estate", "Amsterdam", "NL", website_url=None, ws="NO_WEBSITE_FOUND", double_checked=True),
        _make_profile(17, "Dar Al Noor Clinic", "clinic", "Doha", "QA", website_url="https://daralnoor.qa", ws="WORKING", has_form=False, has_booking=False, excerpt="مرحباً بكم في عيادة دار النور في الدوحة لخدمات الرعاية الطبية والحجز المباشر"),
        _make_profile(18, "Seri Spa KL", "salon_spa", "Kuala Lumpur", "MY", website_url="https://serispa.my", ws="ACCESS_RESTRICTED", excerpt="Selamat datang. Perkhidmatan kami di Kuala Lumpur. Hubungi kami untuk tempahan."),
        _make_profile(19, "Harbour Boutique Stay", "boutique_hotel", "Cape Town", "ZA", website_url="https://harbourstay.co.za", ws="WORKING", has_meta=False, has_h1=False),
        _make_profile(20, "Corner Kitchen", "restaurant", "Chicago", "US", social_url="https://www.treatwell.co.uk/place/corner", mp="Treatwell", ws="NO_WEBSITE_FOUND", double_checked=True),
    ]

    wa_openings: set[str] = set()
    for p in profiles:
        out = compose_multichannel_outreach(p, include_portfolio=False)
        assert out["angle_reason"]
        assert "recommended_service" in out

        if p.id in (11, 19):
            assert out["skip_recommended"] is True
            assert out["outreach_angle"] == "SKIP_STRONG_WEBSITE"
            continue

        # No banned/spammy phrasing on ANY channel
        for ch_key in ("whatsapp_message", "email_body", "instagram_dm", "facebook_message"):
            txt = out[ch_key]
            for pat, _lbl in _BANNED_PHRASES:
                assert not re.search(pat, txt.lower()), f"Profile {p.id} {ch_key} hit banned phrase {pat}: {txt}"
            assert "http://" not in txt.lower() and "https://" not in txt.lower(), f"Unexpected URL in {p.id} {ch_key}"
            assert "mhide" in txt.lower()

        # Uncertain sites must NEVER claim site is broken/down!
        if p.id in (1, 9, 14, 18):
            assert out["outreach_angle"] == "UNCERTAIN_WEBSITE_CAUTIOUS"
            for word in ("isn't loading", "not loading", "is down", "broken", "what's breaking"):
                assert word not in out["whatsapp_message"].lower()
                assert word not in out["email_body"].lower()

        # Role positioning: only mention mobile app on MOBILE_APP_OPPORTUNITY
        if p.id == 13:
            assert "mobile app" in out["email_body"].lower()
        elif out["language_code"] == "en":
            assert "web & app" not in out["whatsapp_message"].lower()
            assert "independent web developer" in out["whatsapp_message"].lower()

        assert out["quality_score"] >= 75, f"Low quality score on profile {p.id}: {out['quality_report']}"
        wa_openings.add(out["whatsapp_message"][:65])

    # Confirm genuine message variation across 18 contacted profiles
    assert len(wa_openings) >= 14


def test_repair_pass_strips_spammy_output_and_diagnostics_endpoint(tmp_path) -> None:
    lead = _make_profile(99, "Beauty Lounge", "salon_spa", "Dubai", "AE", website_url="https://bl.ae", ws="BOT_PROTECTED")
    dossier = build_business_dossier(lead)
    bad = audit_channel_message(
        channel="whatsapp",
        text="Hey Beauty Lounge — quick heads up, your website isn't loading right now. What's breaking it?",
        dossier=dossier,
    )
    assert bad.passed is False
    assert bad.quality_score < 50
    assert any("Unsupported" in i for i in bad.issues)

    engine = create_db_engine(f"sqlite:///{tmp_path / 'diag.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    diag = client.get("/email/diagnostics")
    assert diag.status_code == 200
    assert "SENT_TO_PROVIDER" in diag.json()["delivery_semantics"]
    assert "https_oauth_alternative" in diag.json()
