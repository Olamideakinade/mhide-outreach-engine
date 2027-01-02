"""Phase 16 tests: copyright-safe originality guard, 9-criterion quality scoring,
multi-channel native messages, localization, follow-up differentiation & honest conversion analytics.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import CopyContext
from app.adapters.llm import TemplateCopywriter
from app.config import Settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, Message, SendLog, Sequence, WebsiteAudit
from app.services.outreach_quality import (
    build_conversion_analytics,
    check_message_originality,
    generate_channel_message,
    score_outreach_message,
)


def _make_session(tmp_path: Path, name: str = "p16.db"):
    url = f"sqlite:///{tmp_path / name}"
    eng = create_db_engine(url)
    init_db(
        target_engine=eng,
        settings=Settings(_env_file=None, database_url=url, app_env="test"),
    )
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)


def _ctx(name: str, niche: str, city: str, cc: str, reasons: list[str], site: str | None = None) -> CopyContext:
    return CopyContext(
        business_name=name,
        niche_label=niche,
        city=city,
        country_code=cc,
        need_score=85,
        audit_reasons=reasons,
        website_url=site,
        mobile_pagespeed_score=None,
        brand_summary=None,
        sender_name="Mhide",
        sender_title="Web Developer",
        sender_portfolio_url="https://mhidedev.netlify.app/",
    )


def test_different_businesses_receive_personalized_and_non_identical_messages() -> None:
    writer = TemplateCopywriter()
    d1 = asyncio.run(
        writer.generate_sequence(
            _ctx("Oasis Dental", "Dentists & Dental Clinics", "Dubai", "AE", ["No website listed"])
        )
    )
    d2 = asyncio.run(
        writer.generate_sequence(
            _ctx("Crown Roofing", "Roofers & Home Contractors", "Manchester", "GB", ["Site loads over HTTP — shows 'Not Secure'"], site="http://crownroofing.co.uk")
        )
    )
    assert "Oasis Dental" in d1[0].body
    assert "Crown Roofing" in d2[0].body
    assert d1[0].subject != d2[0].subject
    assert d1[0].body != d2[0].body
    # Follow-up must not repeat the exact Step 1 pitch body
    assert d1[1].body != d1[0].body
    assert d1[2].body != d1[0].body


def test_copied_website_text_and_duplicate_outreach_are_flagged() -> None:
    website_copy = (
        "Delivering bespoke luxury restorative dentistry across downtown Dubai with world leading "
        "digital smile design specialists for discerning families since 2012."
    )
    copied_email = (
        "Hi Apex team,\n\n"
        "I saw your promise of delivering bespoke luxury restorative dentistry across downtown Dubai "
        "with world-leading digital smile design specialists. Would you like a brief written outline of a homepage idea?\n\n"
        "Best,\nMhide\nWeb Developer"
    )
    orig = check_message_originality(
        subject="Apex Dental — Dubai",
        body=copied_email,
        website_excerpt=website_copy,
    )
    assert orig.passed is False
    assert len(orig.copied_source_phrases) >= 1

    # Duplicate message across prospects flagged
    prior = [
        (
            "Marina Glow — site",
            "Hi Marina Glow team, I noticed your listing in Dubai links only to social media without a dedicated page for booking treatments.",
        )
    ]
    dup = check_message_originality(
        subject="Marina Glow — site",
        body="Hi Marina Glow team, I noticed your listing in Dubai links only to social media without a dedicated page for booking treatments.",
        prior_messages=prior,
    )
    assert dup.duplicate_subject is True
    assert dup.duplicate_opening is True
    assert dup.passed is False
    assert dup.max_similarity_to_prior >= 0.72


def test_quality_scorer_blocks_unverified_identity_and_well_built_redesign_pitch() -> None:
    # Unverified identity hard-blocks even clean copy
    q_unver = score_outreach_message(
        channel="email",
        step=1,
        subject="Apex Dental — Jumeirah",
        body=(
            "Hi Apex Dental team,\n\n"
            "Your Dubai listing currently links straight to Instagram with no standalone site. "
            "Okay if I share a quick 1-page homepage direction?\n\n"
            "Best,\nMhide\nWeb Developer"
        ),
        business_name="Apex Dental",
        city="Dubai",
        has_verified_identity=False,
    )
    assert q_unver.hard_blocked is True
    assert q_unver.passed_gate is False
    assert q_unver.total_score <= 60

    # Redesign pitch on a WELL_BUILT_WEBSITE hard-blocks
    q_good = score_outreach_message(
        channel="email",
        step=1,
        subject="Apex Dental — redesign",
        body=(
            "Hi Apex Dental team,\n\n"
            "I think we should completely redesign your outdated site in Dubai. "
            "Want me to send a quote?\n\n"
            "Best,\nMhide\nWeb Developer"
        ),
        business_name="Apex Dental",
        city="Dubai",
        opportunity_type="WELL_BUILT_WEBSITE",
    )
    assert q_good.hard_blocked is True
    assert q_good.criteria["relevance"] < 50

    # Clean, original, grounded message scores strong/acceptable
    q_ok = score_outreach_message(
        channel="email",
        step=1,
        subject="Marina Glow — Jumeirah page",
        body=(
            "Hi Marina Glow team,\n\n"
            "Your Dubai listing links straight to Instagram right now, so new clients have to scroll posts to check treatments. "
            "I build clean, focused websites that put services and enquiries in one place.\n\n"
            "Would a short written homepage outline be useful?\n\n"
            "Best,\nMhide\nWeb Developer"
        ),
        business_name="Marina Glow",
        city="Dubai",
        has_verified_identity=True,
    )
    assert q_ok.passed_gate is True
    assert q_ok.total_score >= 85


def test_multichannel_messages_concise_localized_and_respects_well_built_skip() -> None:
    lead_no_site = Lead(
        id=1,
        campaign_id=1,
        business_name="Lumiere Dentaire",
        normalized_name="lumiere dentaire",
        niche_key="dentist",
        city="Paris",
        country_code="FR",
        timezone="Europe/Paris",
        source="overpass",
        source_ref="node/p-1",
        discovery_status="NO_WEBSITE_FOUND",
        preferred_language="fr",
        identity_status="VERIFIED",
        audit=WebsiteAudit(
            lead_id=1,
            existence_status="NO_WEBSITE_FOUND",
            availability_status="UNKNOWN",
            opportunity_type="NO_WEBSITE",
            detected_language="fr",
            reasons_json=["No website listed on directory"],
        ),
    )
    wa_fr = generate_channel_message(lead_no_site, channel="whatsapp")
    assert wa_fr["recommended_action"] == "SEND_CANDIDATE"
    assert wa_fr["language_code"] == "fr"
    assert "Bonjour" in wa_fr["body"]
    assert len(wa_fr["body"].split()) <= 50

    fb = generate_channel_message(lead_no_site, channel="facebook", language_override="en")
    cf = generate_channel_message(lead_no_site, channel="contact_form", language_override="en")
    assert fb["body"] != wa_fr["body"]
    assert cf["subject"] != ""
    assert "mhidedev.netlify.app" in cf["body"]

    # Excellent site -> SKIP across channels
    lead_good = Lead(
        id=2,
        campaign_id=1,
        business_name="Perfect Smile Clinic",
        normalized_name="perfect smile clinic",
        niche_key="dentist",
        city="Dubai",
        country_code="AE",
        timezone="Asia/Dubai",
        website_url="https://perfectsmile.ae",
        source="overpass",
        source_ref="node/p-2",
        opportunity_type="WELL_BUILT_WEBSITE",
        audit=WebsiteAudit(
            lead_id=2,
            existence_status="WEBSITE_VERIFIED",
            availability_status="ONLINE",
            opportunity_type="WELL_BUILT_WEBSITE",
        ),
    )
    assert generate_channel_message(lead_good, channel="whatsapp")["recommended_action"] == "SKIP"


def test_conversion_analytics_uses_only_actual_recorded_outcomes(tmp_path: Path) -> None:
    SessionCls = _make_session(tmp_path, "conv_real.db")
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
        lead = Lead(
            campaign_id=camp.id,
            business_name="Apex Dental Dubai",
            normalized_name="apex dental dubai",
            niche_key="dentist",
            city="Dubai",
            country_code="AE",
            timezone="Asia/Dubai",
            source="overpass",
            source_ref="node/c-1",
            status="won",
            preferred_language="en",
            opportunity_type="NO_WEBSITE",
        )
        db.add(lead)
        db.flush()
        c = Contact(
            lead_id=lead.id,
            email="owner@apexdental.ae",
            local_part="owner",
            domain="apexdental.ae",
            source="website",
            verification_status="valid",
            is_primary=True,
        )
        db.add(c)
        db.flush()
        seq = Sequence(campaign_id=camp.id, lead_id=lead.id, contact_id=c.id, state="replied")
        db.add(seq)
        db.flush()
        db.add_all(
            [
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=c.id,
                    direction="out",
                    channel="email",
                    language_code="en",
                    step=1,
                    subject="Apex Dental — Dubai",
                    body="Live sent body.",
                    status="sent",
                    dry_run=False,
                ),
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=c.id,
                    direction="out",
                    channel="email",
                    language_code="en",
                    step=1,
                    subject="Dry run body",
                    body="Should NOT count as real sent.",
                    status="sent",
                    dry_run=True,
                ),
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=c.id,
                    direction="in",
                    channel="email",
                    language_code="en",
                    step=0,
                    subject="Re: Apex Dental — Dubai",
                    body="Yes, interested! Send details.",
                    status="received",
                    sentiment="positive",
                ),
                Message(
                    sequence_id=seq.id,
                    lead_id=lead.id,
                    contact_id=c.id,
                    direction="in",
                    channel="email",
                    language_code="en",
                    step=0,
                    subject="Delivery Status Notification",
                    body="Delivery failed.",
                    status="bounced",
                ),
                SendLog(
                    log_date="2026-12-24",
                    campaign_id=camp.id,
                    lead_id=lead.id,
                    event_type="whatsapp_sent",
                    detail="Sent via Telegram HUD",
                ),
            ]
        )
        db.commit()

        stats = build_conversion_analytics(db)
        assert stats["totals"]["sent"] == 1  # dry-run excluded!
        assert stats["totals"]["replies"] == 1
        assert stats["by_channel"]["email"]["replies"] == 1
        assert stats["totals"]["positive_replies"] == 1
        assert stats["totals"]["won"] == 1
        assert stats["by_industry"]["dentist"]["won"] == 1
        assert stats["by_country"]["AE"]["sent"] == 1
        assert stats["by_language"]["en"]["positive_replies"] == 1
        assert stats["by_channel"]["whatsapp"]["sent"] == 1
        assert stats["by_website_condition"]["NO_WEBSITE"]["won"] == 1
        assert stats["campaign_learning"]["unique_contacted"] == 1
        assert stats["campaign_learning"]["status"] == "insufficient_data"
        assert "not changed automatically" in stats["campaign_learning"]["summary"]


def test_campaign_learning_requires_distinct_real_contact_sample(tmp_path: Path) -> None:
    SessionCls = _make_session(tmp_path, "campaign_learning.db")
    with SessionCls() as db:
        camp = Campaign(
            name="London Dentists",
            country_code="GB",
            city="London",
            city_preset_key="gb_london",
            timezone="Europe/London",
            niche_key="dentist",
            sources_json=["overpass"],
            daily_cap=15,
            review_mode=True,
        )
        db.add(camp)
        db.flush()
        for index in range(10):
            lead = Lead(
                campaign_id=camp.id,
                business_name=f"Dental Practice {index}",
                normalized_name=f"dental practice {index}",
                niche_key="dentist",
                city="London",
                country_code="GB",
                timezone="Europe/London",
                source="overpass",
                source_ref=f"node/learning-{index}",
                status="won" if index == 0 else ("replied" if index == 1 else "sent"),
                opportunity_type="NO_WEBSITE",
            )
            db.add(lead)
            db.flush()
            db.add(
                Message(
                    sequence_id=None,
                    lead_id=lead.id,
                    contact_id=None,
                    direction="out",
                    channel="email",
                    language_code="en",
                    step=1,
                    subject=f"Website note {index}",
                    body="A real sent message.",
                    status="sent",
                    dry_run=False,
                )
            )
            if index < 2:
                db.add(
                    Message(
                        sequence_id=None,
                        lead_id=lead.id,
                        contact_id=None,
                        direction="in",
                        channel="email",
                        language_code="en",
                        step=0,
                        subject=f"Re: Website note {index}",
                        body="Please send more details.",
                        status="received",
                        sentiment="positive" if index == 0 else "question",
                    )
                )
            if index == 0:
                db.add(
                    Message(
                        sequence_id=None,
                        lead_id=lead.id,
                        contact_id=None,
                        direction="in",
                        channel="email",
                        language_code="en",
                        step=0,
                        subject="Delivery Status Notification",
                        body="Delivery failed.",
                        status="bounced",
                    )
                )
        db.commit()

        learning = build_conversion_analytics(db)["campaign_learning"]
        dentist = next(
            item
            for item in learning["leaders"]
            if item["dimension"] == "niche" and item["segment"] == "dentist"
        )
        assert learning["status"] == "directional"
        assert dentist["contacted"] == 10
        assert dentist["replies"] == 2
        assert dentist["positive_replies"] == 1
        assert dentist["wins"] == 1
        assert dentist["reply_rate_pct"] == 20.0


def test_second_pass_validator_catches_wall_of_text_stiff_opener_and_no_site_mismatch() -> None:
    from app.adapters.base import DraftEmail
    from app.adapters.llm import OPT_OUT_LINE, _check_drafts_consistency

    ctx_no_site = _ctx(
        "Kabayan Men Salon",
        "Hair Salons & Day Spas",
        "Abu Dhabi",
        "AE",
        ["No website listed"],
        site=None,
    )
    bad_draft = DraftEmail(
        step=1,
        subject="Kabayan Men Salon",
        body=(
            "I am writing to you regarding Kabayan Men Salon in Abu Dhabi. "
            "Since you do not have a website, I can share two practical website improvements. "
            f"{OPT_OUT_LINE}"
        ),
    )
    problems = _check_drafts_consistency([bad_draft], ctx_no_site)
    joined = " | ".join(problems).lower()
    assert "wall of text" in joined
    assert "greeting" in joined
    assert "stiff formal" in joined
    assert "no standalone website" in joined


def test_first_email_must_reference_a_verified_audit_finding() -> None:
    from app.adapters.base import DraftEmail
    from app.adapters.llm import OPT_OUT_LINE, _check_drafts_consistency

    ctx = _ctx(
        "Harbour Dental",
        "Dentists & Dental Clinics",
        "London",
        "GB",
        ["Site loads over HTTP — shows 'Not Secure' in Chrome"],
        site="http://harbour-dental.example",
    )
    generic = DraftEmail(
        step=1,
        subject="Harbour Dental",
        body=(
            "Hi Harbour Dental team,\n\n"
            "I help dental practices make it easier for patients to book.\n\n"
            "Would two practical ideas be useful?\n\n"
            "Best,\nMhide\n\n"
            f"{OPT_OUT_LINE}"
        ),
    )
    grounded = DraftEmail(
        step=1,
        subject="Harbour Dental HTTPS",
        body=(
            "Hi Harbour Dental team,\n\n"
            "I noticed the site loads over HTTP rather than HTTPS.\n\n"
            "I can help outline the steps to enable a secure connection. Would a short note be useful?\n\n"
            "Best,\nMhide\n\n"
            f"{OPT_OUT_LINE}"
        ),
    )

    assert any(
        "specific finding from the verified audit" in issue
        for issue in _check_drafts_consistency([generic], ctx)
    )
    assert not any(
        "specific finding from the verified audit" in issue
        for issue in _check_drafts_consistency([grounded], ctx)
    )

