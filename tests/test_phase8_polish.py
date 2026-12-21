"""Tests for Phase 8 upgrades: readable logs, deep discovery, Clearbit enricher, solution copy, timeout fix, and .env wizard."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.base import CopyContext
from app.adapters.llm import OPT_OUT_LINE, TemplateCopywriter
from app.adapters.overpass import build_overpass_query
from app.config import get_settings
from app.models import Lead
from app.services.copywriter import lint_draft
from app.services.env_store import update_env_values
from app.services.scanner import analyze_html, audit_lead_website, is_corporate_chain_lead
from app.services.web_enricher import lookup_domain_clearbit


def test_overpass_query_prefers_contactable_businesses() -> None:
    q = build_overpass_query(
        bbox=(30.13, -97.94, 30.52, -97.56),
        osm_tags=(("amenity", "dentist"),),
        limit=20,
        prefer_contactable=True,
    )
    assert '["website"]' in q
    assert '["contact:website"]' in q
    assert '["email"]' in q


def test_scanner_timeout_not_marked_dead_and_extracts_social_url() -> None:
    lead = Lead(
        campaign_id=1,
        business_name="Slow Dental",
        normalized_name="slow dental",
        niche_key="dentist",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        website_url="https://slowdental.example",
        root_domain="slowdental.example",
        source="overpass",
        source_ref="node/10",
    )

    def timeout_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    res = asyncio.run(
        audit_lead_website(lead, transport=httpx.MockTransport(timeout_handler))
    )
    assert res.is_parked_or_dead is False  # allows email crawler to still try!
    assert res.need_bucket == "warm"
    assert res.need_score == 50

    html = (
        "<html><head><title>Glow Spa</title></head><body>"
        "<a href='https://www.instagram.com/glowspaaustin/'>IG</a>"
        "</body></html>"
    )
    parsed = analyze_html(
        html,
        final_url="https://glowspa.example",
        http_status=200,
        ssl_valid=True,
        ssl_error=None,
        current_year=2026,
    )
    assert parsed.discovered_social_url == "https://www.instagram.com/glowspaaustin"

    # Gym chain now filtered automatically
    la_fitness = Lead(
        campaign_id=1,
        business_name="LA Fitness",
        normalized_name="la fitness",
        niche_key="gym_fitness",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        website_url="https://www.lafitness.com/pages/clubhome.aspx",
        root_domain="lafitness.com",
        source="overpass",
        source_ref="node/11",
    )
    assert is_corporate_chain_lead(la_fitness) is True


def test_clearbit_lookup_matches_strongly_and_skips_unrelated() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {"name": "Completely Different Corp", "domain": "different.com"},
                {"name": "River Place Dental Austin", "domain": "riverplacefamilydental.com"},
            ],
        )

    site, root = asyncio.run(
        lookup_domain_clearbit(
            "River Place Dental",
            transport=httpx.MockTransport(handler),
        )
    )
    assert site == "https://riverplacefamilydental.com"
    assert root == "riverplacefamilydental.com"

    # Unrelated match must be rejected
    site2, _ = asyncio.run(
        lookup_domain_clearbit(
            "Mayfair Physio Clinic",
            transport=httpx.MockTransport(handler),
        )
    )
    assert site2 is None


def test_solution_copywriter_gives_niche_specific_plan_and_passes_lint() -> None:
    writer = TemplateCopywriter()
    scenarios = [
        CopyContext(
            business_name="Austin Smile Studio",
            niche_label="Dentists & Dental Clinics",
            city="Austin",
            country_code="US",
            need_score=85,
            audit_reasons=["No website listed — potential customers searching online can't find them"],
            website_url=None,
            mobile_pagespeed_score=None,
            brand_summary=None,
            sender_name="Mhide",
            sender_title="Web Developer",
            sender_portfolio_url="",
        ),
        CopyContext(
            business_name="Glow MedSpa",
            niche_label="Med-Spas & Aesthetics Clinics",
            city="Miami",
            country_code="US",
            need_score=80,
            audit_reasons=[
                "Site loads over HTTP — shows 'Not Secure' in Chrome",
                "No clear booking link or contact form found on homepage",
            ],
            website_url="http://glowmedspa.example",
            mobile_pagespeed_score=44,
            brand_summary=None,
            sender_name="Mhide",
            sender_title="Web Developer",
            sender_portfolio_url="",
        ),
    ]
    for ctx in scenarios:
        drafts = asyncio.run(writer.generate_sequence(ctx))
        assert len(drafts) == 3
        assert OPT_OUT_LINE in drafts[0].body
        assert "Best," in drafts[1].body
        for d in drafts:
            check = lint_draft(d.step, d.subject, d.body)
            assert check.passed is True, f"Step {d.step} lint failed: {check.issues}"


def test_env_store_updates_safely_without_losing_comments(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("# comment\nDRY_RUN=true\nSMTP_PASSWORD=\n", encoding="utf-8")
    update_env_values(
        {"SMTP_PASSWORD": "abcdefghijklmnop", "SENDER_NAME": "Mhide"},
        env_path=env_file,
    )
    text = env_file.read_text(encoding="utf-8")
    assert "# comment" in text
    assert "DRY_RUN=true" in text
    assert "SMTP_PASSWORD=abcdefghijklmnop" in text
    assert "SENDER_NAME=Mhide" in text
    assert (os.stat(env_file).st_mode & 0o777) == 0o600
