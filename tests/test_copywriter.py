"""Phase 4 tests: grounded copywriter, LLM fallback, strict linter, review APIs, and DoH MX."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import dns.resolver
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import CopyContext, CopywriterAdapter, DraftEmail
from app.adapters.llm import (
    GeminiCopywriter,
    OPT_OUT_LINE,
    OpenAICopywriter,
    TemplateCopywriter,
)
from app.config import Settings, get_settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.services.copywriter import (
    DEFAULT_OFFER_SUMMARY,
    approve_sequence,
    discard_sequence,
    generate_drafts_for_campaign,
    generate_drafts_for_lead,
    lint_draft,
    normalize_offer_summary,
    update_draft_message,
)
from app.services.email_finder import MXOnlyVerifier


def _make_session(tmp_path: Path) -> Session:
    db_file = tmp_path / "phase4.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    init_db(target_engine=eng, settings=Settings(_env_file=None, database_url=url))
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)()


def _sample_ctx(**overrides) -> CopyContext:
    data = dict(
        business_name="Oakwood Dental",
        niche_label="Dentists & Dental Clinics",
        city="Austin",
        country_code="US",
        need_score=85,
        audit_reasons=[
            "Site loads over HTTP — shows 'Not Secure' in Chrome",
            "Mobile speed score is 34/100 (7.1s load)",
        ],
        website_url="http://oakwooddental.example",
        mobile_pagespeed_score=34,
        brand_summary="Oakwood Dental in Austin",
        sender_name="Mhide",
        sender_title="Web Developer",
        sender_portfolio_url="https://mhide.dev",
    )
    data.update(overrides)
    return CopyContext(**data)


def test_template_copywriter_is_grounded_and_passes_lint() -> None:
    writer = TemplateCopywriter()
    for ctx in (
        _sample_ctx(),
        _sample_ctx(website_url=None, audit_reasons=["No website listed — potential customers searching online can't find them"]),
        _sample_ctx(website_url="https://instagram.com/oakwood", audit_reasons=["Only uses a social/link-in-bio page instead of a dedicated brand website"]),
    ):
        drafts = asyncio.run(writer.generate_sequence(ctx))
        assert [d.step for d in drafts] == [1, 2, 3]
        assert drafts[2].subject.startswith("Re: ")
        assert drafts[1].subject.startswith("Re: ")
        assert "Oakwood Dental" in drafts[0].body
        assert OPT_OUT_LINE in drafts[0].body
        for d in drafts:
            check = lint_draft(d.step, d.subject, d.body)
            assert check.passed is True, f"Step {d.step} failed lint: {check.issues}"
            assert check.link_count == 0
            if d.step == 1:
                assert "?" in d.body
            assert not any(
                term in d.body.lower()
                for term in ("video", "walkthrough", "walk-through", "recording")
            )


def test_marketplace_outreach_does_not_invent_commission_savings() -> None:
    ctx = _sample_ctx(
        website_url="https://fresha.com/a/oakwood",
        audit_reasons=["Bookings are listed through Fresha"],
    )
    drafts = asyncio.run(TemplateCopywriter().generate_sequence(ctx))
    body = drafts[0].body.lower()

    assert "fresha" in body
    assert "booking link" in body
    assert "commission" not in body
    assert "fees" not in body
    assert "competitors" not in body


def test_linter_blocks_placeholders_spam_links_and_length() -> None:
    assert normalize_offer_summary("a 45-second video walkthrough") == DEFAULT_OFFER_SUMMARY
    assert normalize_offer_summary("a short written homepage outline") == "a short written homepage outline"

    # Placeholder caught
    bad_ph = lint_draft(
        1,
        "Hello {{company}}",
        "Hi [Name], we noticed your site is slow and wanted to offer a quick 60-second audit "
        "tailored to your brand in London with zero pressure or obligations whatsoever. "
        "Let me know if you want to take a look. If this isn't relevant, just reply 'no'.",
    )
    assert bad_ph.passed is False
    assert any("placeholder" in i.lower() for i in bad_ph.issues)

    # Spam phrase & exclamation marks caught
    bad_spam = lint_draft(
        1,
        "ACT NOW GUARANTEED RESULTS!!!",
        "Hi team, click here for 100% free guaranteed results today! This limited time offer "
        "will double your revenue fast in London with no wait at all. "
        "Just reply to get started right away today please. If this isn't relevant, reply 'no'.",
    )
    assert bad_spam.passed is False
    assert any("spam" in i.lower() for i in bad_spam.issues)
    assert any("exclamation" in i.lower() for i in bad_spam.issues)

    bad_media = lint_draft(
        1,
        "Apex Dental homepage",
        "Hi Dr. Patel, I build websites for dental practices and noticed your listing has no standalone site. "
        "I can record a short video walkthrough with two homepage ideas if that would help. "
        "If this isn't relevant, just reply 'no' and I won't reach out again.",
    )
    assert bad_media.passed is False
    assert any("written outline" in i.lower() for i in bad_media.issues)

    no_reply_question = lint_draft(
        1,
        "Apex Dental mobile site",
        "Hi Dr. Patel, Apex Dental's site currently loads over HTTP, and I help dental practices "
        "make their websites clearer and easier to use on phones. I could send a short written "
        "outline of the changes I'd prioritize. If this isn't relevant, just reply 'no' and I won't reach out again.",
    )
    assert no_reply_question.passed is False
    assert any("question" in i.lower() for i in no_reply_question.issues)

    # Link in step 1 blocked for Gmail deliverability
    bad_link = lint_draft(
        1,
        "quick note",
        "Hi team, I took a look at your clinic site in Austin and built a quick sample idea "
        "here https://example.com/demo for you to review whenever you have a spare minute "
        "this week, no rush or pressure at all. Just let me know what you think. "
        "If this isn't relevant, just reply 'no'.",
    )
    assert bad_link.passed is False
    assert any("0 links" in i.lower() for i in bad_link.issues)

    # Missing opt-out line in step 1 flagged
    no_optout = lint_draft(
        1,
        "quick note",
        "Hi Oakwood team, I took a quick look at your Austin clinic site and noticed it loads "
        "over HTTP without a mobile viewport tag. I build clean, fast websites focused on new "
        "patient bookings. Want me to send over a quick 60-second audit and homepage idea? Best, Mhide",
    )
    assert no_optout.passed is False
    assert any("opt-out" in i.lower() for i in no_optout.issues)

    # Too short flagged
    short = lint_draft(3, "Re: hi", "Checking in, bye.")
    assert short.passed is False
    assert any("too short" in i.lower() for i in short.issues)


def test_gemini_and_openai_copywriters_parse_and_fallback() -> None:
    good_json = json.dumps([
        {
            "step": 1,
            "subject": "Oakwood Dental mobile note",
            "body": (
                "Hi Oakwood Dental team,\n\nI checked your Austin site and noticed it loads over "
                "HTTP and scores 34/100 on mobile speed. Fixing those two pieces usually helps "
                "turn more local searches into patient bookings. Open to a quick 60-second audit "
                "and simple homepage concept? No pressure.\n\nBest,\nMhide\nWeb Developer\n\n"
                f"{OPT_OUT_LINE}"
            ),
        },
        {
            "step": 2,
            "subject": "Re: Oakwood Dental mobile note",
            "body": (
                "Hi Oakwood Dental team,\n\nJust following up on my note above. Most Austin "
                "patients check dental sites on their phone first, so HTTPS and fast mobile load "
                "times build instant trust.\n\nHappy to send a short written outline of the updates I'd prioritize.\n\nBest,\nMhide"
            ),
        },
        {
            "step": 3,
            "subject": "Re: Oakwood Dental mobile note",
            "body": (
                "Hi Oakwood Dental team,\n\nI won't crowd your inbox. If refreshing the site "
                "ever becomes a priority, feel free to reply anytime.\n\nBest,\nMhide"
            ),
        },
    ])

    def gemini_ok(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-goog-api-key"] == "fake-key"
        assert "key" not in req.url.params
        prompt = json.loads(req.content)["contents"][0]["parts"][0]["text"]
        assert "45–65 words" in prompt
        assert "Never imply that an outline" in prompt
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": good_json}]}}]},
        )

    gem = GeminiCopywriter(api_key="fake-key", transport=httpx.MockTransport(gemini_ok))
    gem_drafts = asyncio.run(gem.generate_sequence(_sample_ctx()))
    assert len(gem_drafts) == 3
    assert gem_drafts[0].subject == "Oakwood Dental mobile note"
    assert gem.last_model_used == gem.model
    assert gem.last_fallback_reason is None

    def gemini_stable_model(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-goog-api-key"] == "fake-key"
        if "gemini-2.5-flash:generateContent" in req.url.path:
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": good_json}]}}]},
            )
        return httpx.Response(503, text="temporarily unavailable")

    stable_fallback = GeminiCopywriter(
        api_key="fake-key",
        model="unavailable-model",
        transport=httpx.MockTransport(gemini_stable_model),
    )
    asyncio.run(stable_fallback.generate_sequence(_sample_ctx()))
    assert stable_fallback.last_model_used == "gemini-2.5-flash"
    assert stable_fallback.last_fallback_reason is None

    def gemini_unavailable(req: httpx.Request) -> httpx.Response:
        assert req.headers["x-goog-api-key"] == "fake-key"
        assert "key" not in req.url.params
        return httpx.Response(503, text="temporarily unavailable")

    failed_gem = GeminiCopywriter(
        api_key="fake-key",
        transport=httpx.MockTransport(gemini_unavailable),
    )
    fallback_drafts = asyncio.run(failed_gem.generate_sequence(_sample_ctx()))
    assert len(fallback_drafts) == 3
    assert failed_gem.last_model_used is None
    assert failed_gem.last_fallback_reason
    assert "fake-key" not in failed_gem.last_fallback_reason

    def openai_fail(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    oai = OpenAICopywriter(api_key="fake-key", transport=httpx.MockTransport(openai_fail))
    oai_drafts = asyncio.run(oai.generate_sequence(_sample_ctx()))
    assert len(oai_drafts) == 3
    assert OPT_OUT_LINE in oai_drafts[0].body  # cleanly fell back to template


class _BadLLMCopywriter(CopywriterAdapter):
    name = "bad_llm"

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        return [
            DraftEmail(step=1, subject="ACT NOW {{company}}!!!", body="Buy now https://spam.example"),
            DraftEmail(step=2, subject="Re: spam", body="Too short"),
            DraftEmail(step=3, subject="Re: spam", body="Bye"),
        ]


def test_campaign_draft_generation_fallback_idempotency_and_approval(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="Austin Dentists",
            country_code="US",
            city="Austin",
            timezone="America/Chicago",
            niche_key="dentist",
            review_mode=True,
        )
        db.add(camp)
        db.flush()

        lead = Lead(
            campaign_id=camp.id,
            business_name="Oakwood Dental",
            normalized_name="oakwood dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            website_url="http://oakwooddental.example",
            root_domain="oakwooddental.example",
            status="qualified",
            need_score=85,
            need_bucket="hot",
            source="nominatim",
            source_ref="node/1",
        )
        lead_no_email = Lead(
            campaign_id=camp.id,
            business_name="No Email Dental",
            normalized_name="no email dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            status="qualified",
            need_score=85,
            need_bucket="hot",
            source="nominatim",
            source_ref="node/2",
        )
        db.add_all([lead, lead_no_email])
        db.flush()
        db.add(
            WebsiteAudit(
                lead_id=lead.id,
                reachable=True,
                has_https=False,
                need_score=85,
                reasons_json=["Site loads over HTTP — shows 'Not Secure' in Chrome"],
            )
        )
        db.add(
            Contact(
                lead_id=lead.id,
                email="hello@oakwooddental.example",
                local_part="hello",
                domain="oakwooddental.example",
                source="website",
                syntax_valid=True,
                mx_valid=True,
                verification_status="valid",
                is_primary=True,
            )
        )
        db.commit()

        # Bad LLM draft triggers safe template fallback!
        summary = asyncio.run(
            generate_drafts_for_campaign(db, camp.id, copywriter=_BadLLMCopywriter())
        )
        assert summary.sequences_created == 1
        assert summary.skipped_no_primary_email == 1
        assert summary.fallback_used == 1
        assert summary.lint_warnings == 0

        def gemini_unavailable(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="temporarily unavailable")

        failed_gem = GeminiCopywriter(
            api_key="fake-key",
            transport=httpx.MockTransport(gemini_unavailable),
        )
        _seq, outcome, warnings, used_fallback = asyncio.run(
            generate_drafts_for_lead(db, lead, copywriter=failed_gem, regenerate=True)
        )
        assert outcome == "regenerated"
        assert warnings == 0
        assert used_fallback is True

        # Idempotent re-run skips existing sequence
        summary2 = asyncio.run(generate_drafts_for_campaign(db, camp.id))
        assert summary2.sequences_created == 0
        assert summary2.skipped_existing == 1

        seq = db.query(Sequence).filter_by(lead_id=lead.id).one()
        assert seq.state == "draft"
        step1 = db.query(Message).filter_by(sequence_id=seq.id, step=1).one()

        # Editing with a placeholder returns failed lint and blocks approval
        _msg, bad_lint = update_draft_message(
            db, step1.id, body=step1.body + " {{bad_placeholder}}"
        )
        assert bad_lint.passed is False
        with pytest.raises(ValueError, match="failed safety lint"):
            approve_sequence(db, seq.id)

        # Fixing it allows approval
        clean_body = step1.body.replace(" {{bad_placeholder}}", "")
        _msg, good_lint = update_draft_message(db, step1.id, body=clean_body)
        assert good_lint.passed is True
        approved = approve_sequence(db, seq.id)
        assert approved.state == "approved"
        assert all(m.status == "approved" for m in approved.messages)
        db.refresh(lead)
        assert lead.status == "queued"

        # Discarding stops the sequence cleanly
        discarded = discard_sequence(db, seq.id)
        assert discarded.state == "stopped"
        assert all(m.status == "discarded" for m in discarded.messages)
    finally:
        db.close()


def test_phase4_draft_review_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "api4.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    monkeypatch.setenv("DATABASE_URL", url)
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

    with SessionCls() as db:
        init_db(target_engine=eng)
        camp = Campaign(
            name="London Clinics",
            country_code="GB",
            city="London",
            timezone="Europe/London",
            niche_key="clinic",
            review_mode=True,
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Mayfair Physio",
            normalized_name="mayfair physio",
            niche_key="clinic",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            website_url="http://mayfairphysio.example",
            root_domain="mayfairphysio.example",
            status="qualified",
            need_score=80,
            need_bucket="hot",
            source="nominatim",
            source_ref="node/401",
        )
        db.add(lead)
        db.flush()
        db.add(
            WebsiteAudit(
                lead_id=lead.id,
                reachable=True,
                has_https=False,
                need_score=80,
                reasons_json=["Site loads over HTTP — shows 'Not Secure' in Chrome"],
            )
        )
        db.add(
            Contact(
                lead_id=lead.id,
                email="hello@mayfairphysio.example",
                local_part="hello",
                domain="mayfairphysio.example",
                source="website",
                syntax_valid=True,
                mx_valid=True,
                verification_status="valid",
                is_primary=True,
            )
        )
        db.commit()
        camp_id, lead_id = camp.id, lead.id

    with TestClient(app) as client:
        gen_res = client.post(f"/campaigns/{camp_id}/generate-drafts", json={"limit": 10})
        assert gen_res.status_code == 200
        assert gen_res.json()["sequences_created"] == 1

        drafts_res = client.get("/drafts?state=draft")
        assert drafts_res.status_code == 200
        drafts = drafts_res.json()
        assert len(drafts) == 1
        seq_id = drafts[0]["id"]
        msg_id = drafts[0]["messages"][0]["id"]
        assert drafts[0]["messages"][0]["lint"]["passed"] is True

        patch_res = client.patch(
            f"/messages/{msg_id}",
            json={"subject": "quick note for Mayfair Physio"},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["lint"]["passed"] is True

        approve_res = client.post(f"/sequences/{seq_id}/approve")
        assert approve_res.status_code == 200
        assert approve_res.json()["state"] == "approved"

        # Regenerating an approved sequence works cleanly
        regen_res = client.post(f"/leads/{lead_id}/regenerate-drafts")
        assert regen_res.status_code == 200
        assert regen_res.json()["outcome"] == "regenerated"

        discard_res = client.post(f"/sequences/{seq_id}/discard")
        assert discard_res.status_code == 200
        assert discard_res.json()["state"] == "stopped"

    get_settings.cache_clear()


def test_mx_verifier_doh_fallback_when_udp_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_resolve(self, qname: str, rdtype: str):
        raise dns.resolver.LifetimeTimeout()

    def fake_doh_get(url: str, params=None, headers=None, timeout=5.0):
        name = (params or {}).get("name")
        if name == "valid-doh.example":
            return httpx.Response(
                200,
                json={"Status": 0, "Answer": [{"type": 15, "data": "10 mx.valid-doh.example."}]},
            )
        return httpx.Response(200, json={"Status": 3, "Answer": []})

    monkeypatch.setattr(dns.resolver.Resolver, "resolve", fail_resolve)
    monkeypatch.setattr(dns.resolver.Resolver, "read_resolv_conf", lambda self, f: None)
    monkeypatch.setattr(httpx, "get", fake_doh_get)

    verifier = MXOnlyVerifier()
    ok = asyncio.run(verifier.verify("hello@valid-doh.example"))
    assert ok.status == "valid"
    assert ok.mx_valid is True
    assert ok.mx_hosts == ["mx.valid-doh.example"]

    bad = asyncio.run(verifier.verify("hello@missing-doh.example"))
    assert bad.status == "invalid"
    assert bad.mx_valid is False
