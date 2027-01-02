"""Phase 5 tests: strict schemas, hallucination guard, retries, 1-shot critique/repair, cost & telemetry."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.adapters.base import CopyContext
from app.adapters.llm import GeminiCopywriter, OpenAICopywriter
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Campaign, Lead
from app.services.ai_reliability import (
    DossierEnrichmentSchema,
    OutreachSequenceResponseSchema,
    ai_telemetry,
    check_unsupported_claims,
    estimate_cost_usd,
)
from app.services.intelligence_card import refresh_intelligence_card


def _ctx() -> CopyContext:
    return CopyContext(
        business_name="Velvet Brow Studio",
        niche_label="Salons & Spas",
        city="London",
        country_code="GB",
        need_score=78,
        audit_reasons=["Site loads over HTTP — shows 'Not Secure' in Chrome"],
        website_url="http://velvetbrow.co.uk",
        mobile_pagespeed_score=None,
        brand_summary="Velvet Brow Studio",
        sender_name="Mhide",
        sender_title="Web Developer",
        sender_portfolio_url="",
    )


def _valid_sequence_payload(*, body1: str | None = None, rec: str = "CONTACT") -> dict:
    b1 = body1 or (
        "Hello,\n\nI spent a few minutes on Velvet Brow Studio's site in London and noticed it opens over HTTP rather than HTTPS.\n\n"
        "I'm Mhide, an independent web developer. Would two short practical notes be helpful?\n\n"
        "Best,\nMhide\nWeb Developer\n\nIf this isn't relevant, just reply 'no' and I won't reach out again."
    )
    return {
        "business_understanding": "Independent brow studio serving clients in London.",
        "research_findings": "Website loads over HTTP without SSL.",
        "opportunity": "Enable HTTPS to keep mobile enquiries smooth.",
        "recommendation": rec,
        "recommendation_reason": "Clear verified HTTP issue.",
        "emails": [
            {"step": 1, "subject": "Velvet Brow Studio HTTPS note", "body": b1},
            {"step": 2, "subject": "Re: Velvet Brow Studio HTTPS note", "body": "Following up briefly — adding a clear booking button alongside HTTPS makes mobile enquiries simpler. Worth a quick note?"},
            {"step": 3, "subject": "Re: Velvet Brow Studio HTTPS note", "body": "No worries if now isn't the right time — happy to help whenever it's on your list."},
        ],
    }


def test_strict_pydantic_schemas_reject_missing_fields_and_invalid_enums() -> None:
    # Valid passes
    ok = OutreachSequenceResponseSchema.model_validate(_valid_sequence_payload())
    assert ok.recommendation == "CONTACT"

    # Invalid enum rejected
    bad_enum = _valid_sequence_payload()
    bad_enum["recommendation"] = "MAYBE"
    with pytest.raises(ValidationError):
        OutreachSequenceResponseSchema.model_validate(bad_enum)

    # Missing required field rejected
    bad_missing = _valid_sequence_payload()
    del bad_missing["opportunity"]
    with pytest.raises(ValidationError):
        OutreachSequenceResponseSchema.model_validate(bad_missing)

    # Invalid step number rejected
    bad_step = _valid_sequence_payload()
    bad_step["emails"][2]["step"] = 4
    with pytest.raises(ValidationError):
        OutreachSequenceResponseSchema.model_validate(bad_step)

    # Extra unknown field forbidden on DossierEnrichmentSchema
    with pytest.raises(ValidationError):
        DossierEnrichmentSchema.model_validate({
            "what_they_do_summary": "A local brow studio.",
            "target_customers_refined": "Local London clients.",
            "why_service_is_relevant": "Needs HTTPS on booking page.",
            "unexpected_field": "nope",
        })


def test_hallucination_validator_and_cost_math() -> None:
    assert check_unsupported_claims("We guarantee #1 on Google and 3x your revenue!") != []
    assert check_unsupported_claims("Your customers are complaining online.") != []
    assert check_unsupported_claims("Your website is down right now.", website_status="BOT_PROTECTED") != []
    assert check_unsupported_claims("The platform takes steep new-client commissions.") != []
    assert check_unsupported_claims("I build zero-commission booking sites.") != []
    assert check_unsupported_claims("I can deliver your site in one week.") != []
    assert check_unsupported_claims("Are any website updates planned this quarter?", website_status="BOT_PROTECTED") == []

    # Cost check: 1,000,000 input ($0.15) + 1,000,000 output ($0.60) = $0.75 on gemini-2.5-flash
    assert estimate_cost_usd("gemini-2.5-flash", 1_000_000, 1_000_000) == 0.75
    assert estimate_cost_usd("gemini-3.1-flash-lite", 1_000_000, 0) == 0.075


def test_gemini_schema_sent_repair_pass_and_telemetry_accuracy() -> None:
    ai_telemetry.reset()
    seen_calls: list[dict] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_calls.append(body)
        # Verify responseSchema is strictly sent on every request
        assert "responseSchema" in body["generationConfig"]
        if len(seen_calls) == 1:
            # First draft includes an unsupported hallucinated claim -> triggers 1-shot critique/repair!
            bad = _valid_sequence_payload(
                body1=(
                    "Hello,\n\nWe guarantee #1 on Google and 3x your revenue for Velvet Brow Studio.\n\n"
                    "Best,\nMhide\n\nIf this isn't relevant, just reply 'no' and I won't reach out again."
                )
            )
            return httpx.Response(200, json={
                "usageMetadata": {"promptTokenCount": 500, "candidatesTokenCount": 200},
                "candidates": [{"content": {"parts": [{"text": json.dumps(bad)}]}}],
            })
        # Repair call returns clean grounded draft
        good = _valid_sequence_payload()
        return httpx.Response(200, json={
            "usageMetadata": {"promptTokenCount": 600, "candidatesTokenCount": 210},
            "candidates": [{"content": {"parts": [{"text": json.dumps(good)}]}}],
        })

    writer = GeminiCopywriter(api_key="test-key", transport=httpx.MockTransport(handler))
    drafts = asyncio.run(writer.generate_sequence(_ctx()))
    assert len(drafts) == 3
    assert len(seen_calls) == 2  # Exactly 1 initial + 1 repair (no infinite loop!)
    assert "guarantee" not in drafts[0].body.lower()

    snap = ai_telemetry.summary()
    t = snap["totals"]
    assert t["requests"] == 1
    assert t["input_tokens"] == 1100
    assert t["output_tokens"] == 410
    assert t["hallucination_flags"] == 1
    assert t["repair_attempts"] == 1
    assert t["repair_successes"] == 1
    assert t["estimated_cost_usd"] > 0
    assert "Velvet Brow Studio" not in json.dumps(snap)  # Privacy-safe: zero customer PII


def test_gemini_falls_back_when_repair_still_has_unsupported_claims() -> None:
    call_count = 0

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        bad = _valid_sequence_payload(
            body1=(
                "Hello,\n\nVelvet Brow Studio's site loads over HTTP, and I build zero-commission sites.\n\n"
                "Would a short outline help?\n\n"
                "Best,\nMhide\n\nIf this isn't relevant, just reply 'no' and I won't reach out again."
            )
        )
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(bad)}]}}],
        })

    writer = GeminiCopywriter(api_key="test-key", transport=httpx.MockTransport(handler))
    drafts = asyncio.run(writer.generate_sequence(_ctx()))

    assert call_count == 2  # One original request and exactly one repair before safe fallback.
    assert writer.last_fallback_reason is not None
    assert all("commission" not in draft.body.lower() for draft in drafts)


def test_openai_falls_back_when_generated_copy_is_unsupported() -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        bad = _valid_sequence_payload(
            body1=(
                "Hello,\n\nVelvet Brow Studio's site loads over HTTP, and I build zero-commission sites.\n\n"
                "Would a short outline help?\n\n"
                "Best,\nMhide\n\nIf this isn't relevant, just reply 'no' and I won't reach out again."
            )
        )
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(bad)}}],
        })

    writer = OpenAICopywriter(api_key="test-key", transport=httpx.MockTransport(handler))
    drafts = asyncio.run(writer.generate_sequence(_ctx()))

    assert writer.last_fallback_reason is not None
    assert all("commission" not in draft.body.lower() for draft in drafts)


def test_malformed_json_timeout_429_retry_and_fallback_plus_endpoint(tmp_path) -> None:
    ai_telemetry.reset()
    call_count = 0

    def failing_handler(_req: httpx.Request) -> httpx.Response:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return httpx.Response(429, text="rate limit exceeded")
        if call_count == 2:
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "{broken json"}]}}]})

    writer = GeminiCopywriter(api_key="test-key", transport=httpx.MockTransport(failing_handler))
    drafts = asyncio.run(writer.generate_sequence(_ctx()))
    # Falls back cleanly to safe grounded template sequence
    assert len(drafts) == 3
    assert writer.last_fallback_reason is not None
    assert call_count == 4  # Tried all 4 fallback models once, bounded

    # Dossier enrichment rejects hallucinated Gemini response & falls back to evidence_only
    engine = create_db_engine(f"sqlite:///{tmp_path / 'p5.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)
    with SessionCls() as db:
        c = Campaign(name="Austin", niche_key="salon_spa", city="Austin", country_code="US", timezone="America/Chicago")
        db.add(c)
        db.flush()
        lead = Lead(campaign_id=c.id, business_name="Halo Hair", normalized_name="halo hair", niche_key="salon_spa", city="Austin", country_code="US", timezone="America/Chicago", source="overpass", source_ref="n/5")
        db.add(lead)
        db.commit()

        def halluc_handler(_req: httpx.Request) -> httpx.Response:
            bad = {
                "what_they_do_summary": "Hair salon in Austin.",
                "target_customers_refined": "Local clients.",
                "why_service_is_relevant": "Guaranteed #1 on Google and 3x your bookings!",
                "additional_uncertainty": None,
            }
            return httpx.Response(200, json={
                "usageMetadata": {"promptTokenCount": 200, "candidatesTokenCount": 80},
                "candidates": [{"content": {"parts": [{"text": json.dumps(bad)}]}}],
            })

        card = asyncio.run(refresh_intelligence_card(db, lead, use_gemini=True, transport=httpx.MockTransport(halluc_handler)))
        assert card["source_mode"] == "evidence_only"

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)
    resp = client.get("/ai/telemetry")
    assert resp.status_code == 200
    body = resp.json()
    assert body["totals"]["hallucination_flags"] >= 1
    assert "outreach_sequence" in body["by_operation"]
    assert "dossier_enrichment" in body["by_operation"]
    assert "No customer PII" in body["privacy_note"]
