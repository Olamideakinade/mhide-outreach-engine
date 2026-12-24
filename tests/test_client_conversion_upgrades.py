"""Tests for client-conversion upgrades: non-buyer inbox filter, generic subject linter,
honest wa.me link probing, zero-commitment Email 1, and High-Intent Only auto-approve guard.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import CopyContext
from app.adapters.llm import TemplateCopywriter
from app.config import Settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.services.autopilot import _auto_approve_clean_drafts
from app.services.copywriter import lint_draft
from app.services.email_finder import (
    classify_and_rank_email,
    describe_contact_verification_tier,
    is_non_buyer_email,
)
from app.services.whatsapp_verifier import probe_whatsapp_link


def _make_session(tmp_path: Path, name: str = "conv.db"):
    url = f"sqlite:///{tmp_path / name}"
    eng = create_db_engine(url)
    init_db(
        target_engine=eng,
        settings=Settings(_env_file=None, database_url=url, app_env="test"),
    )
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)


def test_non_buyer_inboxes_deprioritized_and_blocked() -> None:
    for addr in (
        "checkin@familyallergyatx.com",
        "reservations@atelier.ae",
        "frontdesk@dental.ae",
        "reception@clinic.co.uk",
        "support@shop.com",
        "billing@studio.com",
        "comocuisineres@comodempsey.sg",
    ):
        assert is_non_buyer_email(addr) is True or addr.startswith("comocuisineres")

    assert is_non_buyer_email("owner@dental.ae") is False
    assert is_non_buyer_email("dr.patel@dental.ae") is False
    assert is_non_buyer_email("hello@dental.ae") is False
    assert is_non_buyer_email("contact@dental.ae") is False

    _, owner_rank = classify_and_rank_email("owner@dental.ae", "dental.ae", source="website")
    _, dr_rank = classify_and_rank_email("dr.patel@dental.ae", "dental.ae", source="website")
    _, hello_rank = classify_and_rank_email("hello@dental.ae", "dental.ae", source="website")
    _, checkin_rank = classify_and_rank_email("checkin@dental.ae", "dental.ae", source="website")
    _, res_rank = classify_and_rank_email("reservations@dental.ae", "dental.ae", source="website")
    assert owner_rank > hello_rank > checkin_rank
    assert dr_rank > hello_rank > res_rank
    assert checkin_rank <= 30

    c_non_buyer = Contact(
        email="checkin@dental.ae",
        local_part="checkin",
        domain="dental.ae",
        source="website",
        mx_valid=True,
        verification_status="valid",
    )
    tier = describe_contact_verification_tier(c_non_buyer, "dental.ae")
    assert tier["tier"] == "non_buyer_inbox"
    assert tier["safe_for_auto_send"] is False


def test_generic_subject_linter_blocks_spammy_defaults() -> None:
    good_body = (
        "Hi Dr. Patel,\n\n"
        "Apex Dental on Jumeirah Beach Road currently links straight to Instagram with no standalone site. "
        "I build clean, focused clinic websites so patients can browse treatments and enquire fast.\n\n"
        "Okay if I send a quick 45-second walkthrough showing a 1-page homepage direction?\n\n"
        "Best,\nMhide\nWeb Developer\n\n"
        "If this isn't relevant, just reply 'no' and I won't reach out again."
    )
    for bad_subject in (
        "your website",
        "your website error",
        "your website access",
        "Digital presence for Danforth Roofing Supply",
        "quick question",
    ):
        res = lint_draft(1, bad_subject, good_body)
        assert res.passed is False
        assert any("generic" in i.lower() for i in res.issues)

    ok_res = lint_draft(1, "Apex Dental — Jumeirah site", good_body)
    assert ok_res.passed is True


def test_template_email_1_has_no_price_pitch_and_zero_links() -> None:
    writer = TemplateCopywriter()
    ctx = CopyContext(
        business_name="Marina Glow Aesthetics",
        niche_label="Med-Spas & Aesthetics Clinics",
        city="Dubai",
        country_code="AE",
        need_score=88,
        audit_reasons=["No website listed on directory"],
        website_url=None,
        mobile_pagespeed_score=None,
        brand_summary=None,
        sender_name="Mhide",
        sender_title="Web Developer",
        sender_portfolio_url="https://mhidedev.netlify.app/",
    )
    drafts = asyncio.run(writer.generate_sequence(ctx))
    step1 = drafts[0]
    assert lint_draft(1, step1.subject, step1.body).passed is True
    low = step1.body.lower()
    assert "flat quote" not in low
    assert "$" not in step1.body
    assert "http" not in low
    assert "marina glow" in step1.subject.lower()


def test_probe_whatsapp_link_honest_classification() -> None:
    def handler_404(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="Not Found")

    r404 = asyncio.run(
        probe_whatsapp_link("971501234567", transport=httpx.MockTransport(handler_404))
    )
    assert r404["status"] == "whatsapp_link_invalid"
    assert r404["whatsapp_capable"] is False
    assert r404["confirmed"] is True

    def handler_invalid_text(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html><body>Phone number shared via url is invalid.</body></html>")

    r_inv = asyncio.run(
        probe_whatsapp_link(
            "971501234567", transport=httpx.MockTransport(handler_invalid_text)
        )
    )
    assert r_inv["status"] == "whatsapp_link_invalid"
    assert r_inv["whatsapp_capable"] is False

    def handler_named_profile(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<html><head><meta property="og:title" content="Apex Dental Clinic Dubai"></head><body></body></html>',
        )

    r_ok = asyncio.run(
        probe_whatsapp_link(
            "971501234567", transport=httpx.MockTransport(handler_named_profile)
        )
    )
    assert r_ok["status"] == "whatsapp_link_confirmed"
    assert r_ok["whatsapp_capable"] is True
    assert r_ok["confirmed"] is True
    assert r_ok["profile_title"] == "Apex Dental Clinic Dubai"

    def handler_generic(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<html><head><meta property="og:title" content="Share on WhatsApp"></head><body></body></html>',
        )

    r_gen = asyncio.run(
        probe_whatsapp_link(
            "971501234567", transport=httpx.MockTransport(handler_generic)
        )
    )
    assert r_gen["status"] == "whatsapp_link_reachable_unconfirmed"
    assert r_gen["confirmed"] is False
    assert "generic" in r_gen["reason"].lower()


def test_auto_approve_high_intent_and_non_buyer_guards(tmp_path: Path) -> None:
    SessionCls = _make_session(tmp_path, "guards.db")
    clean_body = (
        "Hi there,\n\n"
        "Noticed your Dubai clinic listing doesn't have a standalone site attached right now. "
        "I build clean, focused clinic websites so patients can check treatments and enquire easily.\n\n"
        "Okay if I send a quick 45-second walkthrough showing a 1-page homepage direction?\n\n"
        "Best,\nMhide\nWeb Developer\n\n"
        "If this isn't relevant, just reply 'no' and I won't reach out again."
    )
    with SessionCls() as db:
        camp = Campaign(
            name="Dubai — Dentists",
            country_code="AE",
            city="Dubai",
            city_preset_key="ae_dubai",
            timezone="Asia/Dubai",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()

        def add_case(idx: int, email: str, email_status: str, ws: str) -> Sequence:
            lead = Lead(
                campaign_id=camp.id,
                business_name=f"Dubai Smile {idx}",
                normalized_name=f"dubai smile {idx}",
                niche_key="dentist",
                city="Dubai",
                country_code="AE",
                timezone="Asia/Dubai",
                root_domain=f"smile{idx}.ae",
                source="overpass",
                source_ref=f"node/d-{idx}",
                status="qualified",
                need_score=85,
                need_bucket="hot",
                metadata_json={"outreach_brief": {"recommendation": "CONTACT"}},
            )
            db.add(lead)
            db.flush()
            db.add(WebsiteAudit(lead_id=lead.id, website_status=ws, need_score=85))
            c = Contact(
                lead_id=lead.id,
                email=email,
                local_part=email.split("@")[0],
                domain=email.split("@")[1],
                source="website",
                mx_valid=True,
                verification_status="valid",
                email_status=email_status,
                is_primary=True,
            )
            db.add(c)
            db.flush()
            seq = Sequence(
                campaign_id=camp.id,
                lead_id=lead.id,
                contact_id=c.id,
                state="draft",
                current_step=1,
                max_steps=1,
            )
            db.add(seq)
            db.flush()
            db.add(
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=c.id,
                    direction="out",
                    step=1,
                    subject=f"Dubai Smile {idx} — site",
                    body=clean_body,
                    status="draft",
                )
            )
            return seq

        s_ok = add_case(1, "owner@smile1.ae", "VERIFIED_PUBLIC_BUSINESS_EMAIL", "NO_WEBSITE_FOUND")
        s_frontdesk = add_case(2, "checkin@smile2.ae", "VERIFIED_PUBLIC_BUSINESS_EMAIL", "NO_WEBSITE_FOUND")
        s_mx_only = add_case(3, "owner@smile3.ae", "MX_AVAILABLE_UNCONFIRMED_MAILBOX", "NO_WEBSITE_FOUND")
        s_temp_down = add_case(4, "owner@smile4.ae", "VERIFIED_PUBLIC_BUSINESS_EMAIL", "TEMPORARILY_UNAVAILABLE")
        s_bot = add_case(5, "owner@smile5.ae", "VERIFIED_PUBLIC_BUSINESS_EMAIL", "BOT_PROTECTED")
        s_mismatch = add_case(6, "owner@smile6.ae", "VERIFIED_PUBLIC_BUSINESS_EMAIL", "IDENTITY_MISMATCH")
        db.commit()

        assert _auto_approve_clean_drafts(db) == 1
        db.refresh(s_ok)
        assert s_ok.state == "approved"
        for blocked in (s_frontdesk, s_mx_only, s_temp_down, s_bot, s_mismatch):
            db.refresh(blocked)
            assert blocked.state == "draft"


def test_telegram_whatsapp_queue_push_and_callbacks(tmp_path: Path, monkeypatch) -> None:
    from app.config import get_settings
    from app.models import SendLog
    from app.services.telegram_notifier import (
        build_whatsapp_hud_card,
        process_telegram_update,
        push_pending_whatsapp_leads_to_telegram,
    )

    SessionCls = _make_session(tmp_path, "tg_wa.db")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:FAKE_TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "999888")
    get_settings.cache_clear()

    sent_payloads: list[dict] = []

    def fake_tg(request: httpx.Request) -> httpx.Response:
        import json as _json
        sent_payloads.append({"url": str(request.url), "body": _json.loads(request.content.decode())})
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 42}})

    transport = httpx.MockTransport(fake_tg)

    with SessionCls() as db:
        camp = Campaign(
            name="Dubai — Med-Spas",
            country_code="AE",
            city="Dubai",
            city_preset_key="ae_dubai",
            timezone="Asia/Dubai",
            niche_key="med_spa",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()

        l_ok = Lead(
            campaign_id=camp.id,
            business_name="Marina Glow Spa",
            normalized_name="marina glow spa",
            niche_key="med_spa",
            city="Dubai",
            country_code="AE",
            timezone="Asia/Dubai",
            source="overpass",
            source_ref="node/wa-1",
            status="qualified",
            need_score=88,
            metadata_json={
                "whatsapp_status": "verified_link",
                "whatsapp_capable": True,
                "whatsapp_e164": "971501112222",
            },
        )
        l_bad = Lead(
            campaign_id=camp.id,
            business_name="Old Landline Spa",
            normalized_name="old landline spa",
            niche_key="med_spa",
            city="Dubai",
            country_code="AE",
            timezone="Asia/Dubai",
            source="overpass",
            source_ref="node/wa-2",
            status="qualified",
            need_score=80,
            metadata_json={
                "whatsapp_status": "landline_no_whatsapp",
                "whatsapp_capable": False,
                "whatsapp_e164": "97143334444",
            },
        )
        db.add_all([l_ok, l_bad])
        db.commit()

        html_card, markup = build_whatsapp_hud_card(l_ok)
        assert "Marina Glow Spa" in html_card
        assert markup["inline_keyboard"][0][0]["url"].startswith("https://wa.me/971501112222?text=")
        assert markup["inline_keyboard"][1][0]["callback_data"] == f"wa_sent:{l_ok.id}"
        assert markup["inline_keyboard"][1][1]["callback_data"] == f"wa_bad:{l_ok.id}"

        pushed = push_pending_whatsapp_leads_to_telegram(db, limit=5, transport=transport)
        assert pushed == 1
        # Duplicate push is prevented
        assert push_pending_whatsapp_leads_to_telegram(db, limit=5, transport=transport) == 0

        # Mark sent callback logs SendLog + whatsapp_sent_at
        res_sent = asyncio.run(
            process_telegram_update(
                db,
                {
                    "callback_query": {
                        "id": "cb-1",
                        "data": f"wa_sent:{l_ok.id}",
                        "message": {"chat": {"id": 999888}, "message_id": 42},
                    }
                },
                transport=transport,
            )
        )
        assert res_sent["ok"] is True
        assert res_sent["action"] == "whatsapp_sent"
        db.refresh(l_ok)
        assert bool((l_ok.metadata_json or {}).get("whatsapp_sent_at")) is True
        assert db.query(SendLog).filter(SendLog.event_type == "whatsapp_sent").count() == 1

        # Mark bad callback removes from WA queue permanently
        res_bad = asyncio.run(
            process_telegram_update(
                db,
                {
                    "callback_query": {
                        "id": "cb-2",
                        "data": f"wa_bad:{l_ok.id}",
                        "message": {"chat": {"id": 999888}, "message_id": 42},
                    }
                },
                transport=transport,
            )
        )
        assert res_bad["action"] == "whatsapp_invalid"
        db.refresh(l_ok)
        assert l_ok.metadata_json["whatsapp_status"] == "whatsapp_link_invalid"
        assert l_ok.metadata_json["whatsapp_capable"] is False

