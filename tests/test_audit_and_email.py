"""Phase 3 tests: website scanner, PageSpeed, need scorer, email crawler, and MX verifier."""

from __future__ import annotations

import asyncio
from pathlib import Path

import dns.resolver
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import EmailVerifierAdapter, VerificationResult
from app.config import Settings, get_settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, WebsiteAudit
from app.services.email_finder import (
    MXOnlyVerifier,
    classify_and_rank_email,
    crawl_site_for_emails,
    extract_emails_from_html,
    is_junk_email,
    run_email_finding,
)
from app.services.scanner import (
    analyze_html,
    audit_lead_website,
    fetch_pagespeed_mobile,
    run_campaign_scan,
)


def _make_session(tmp_path: Path) -> Session:
    db_file = tmp_path / "phase3.db"
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    init_db(target_engine=eng, settings=Settings(_env_file=None, database_url=url))
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)()


def test_scanner_scores_bad_site_hot_and_modern_site_skip() -> None:
    bad_html = """
    <html><head><title>Old Dental</title></head>
    <body><p>Welcome to our clinic.</p><footer>© 2019 Old Dental</footer></body></html>
    """
    bad = analyze_html(
        bad_html,
        final_url="http://olddental.example",
        http_status=200,
        ssl_valid=False,
        ssl_error=None,
        pagespeed_score=38,
        pagespeed_lcp_ms=6400.0,
        current_year=2026,
    )
    assert bad.need_bucket == "hot"
    assert bad.need_score >= 90
    assert any("HTTP" in r for r in bad.reasons)
    assert any("38/100" in r for r in bad.reasons)
    assert any("viewport" in r.lower() for r in bad.reasons)
    assert any("2019" in r for r in bad.reasons)
    assert any("booking" in r.lower() or "contact form" in r.lower() for r in bad.reasons)

    good_html = """
    <html><head>
      <title>Modern Dental Studio</title>
      <meta name="description" content="Cosmetic dentistry in Austin, TX.">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <meta property="og:title" content="Modern Dental Studio">
    </head>
    <body>
      <h1>Smile With Confidence</h1>
      <a href="/book">Book Appointment</a>
      <form><input name="email"><textarea name="message"></textarea></form>
      <footer>© 2026 Modern Dental Studio</footer>
    </body></html>
    """
    good = analyze_html(
        good_html,
        final_url="https://moderndental.example",
        http_status=200,
        ssl_valid=True,
        ssl_error=None,
        pagespeed_score=91,
        pagespeed_lcp_ms=1800.0,
        current_year=2026,
    )
    assert good.need_score == 0
    assert good.need_bucket == "skip"
    assert good.reasons == []


def test_scanner_parked_page_and_legacy_builder() -> None:
    parked = analyze_html(
        "<html><head><title>Domain For Sale</title></head><body>Buy this domain on Afternic.</body></html>",
        final_url="https://parked.example",
        http_status=200,
        ssl_valid=True,
        ssl_error=None,
        current_year=2026,
    )
    assert parked.is_parked_or_dead is True
    assert parked.need_score == 85
    assert parked.need_bucket == "hot"

    diy = analyze_html(
        """
        <html><head><title>Local Roofers</title><meta name="viewport" content="width=device-width">
        <meta name="description" content="Roof repair"></head>
        <body><h1>Roofing</h1><img src="https://img1.wsimg.com/logo.png">
        <a href="/quote">Get a Quote</a><footer>© 2026</footer></body></html>
        """,
        final_url="https://localroofers.example",
        http_status=200,
        ssl_valid=True,
        ssl_error=None,
        current_year=2026,
    )
    assert diy.detected_tech == "GoDaddy Website Builder"
    assert diy.need_score == 10
    assert diy.need_bucket == "skip"

    waf_blocked = analyze_html(
        "<html><head><title>Just a moment...</title></head><body>Checking browser</body></html>",
        final_url="https://protected.example",
        http_status=403,
        ssl_valid=True,
        ssl_error=None,
        current_year=2026,
    )
    assert waf_blocked.is_parked_or_dead is False
    assert waf_blocked.need_bucket == "skip"
    assert "403" in waf_blocked.reasons[0]


def test_scanner_audit_lead_cases(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="London Hotels",
            country_code="GB",
            city="London",
            timezone="Europe/London",
            niche_key="boutique_hotel",
        )
        db.add(camp)
        db.flush()

        no_site = Lead(
            campaign_id=camp.id,
            business_name="Independent Inn",
            normalized_name="independent inn",
            niche_key="boutique_hotel",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            source="nominatim",
            source_ref="node/1",
        )
        social_only = Lead(
            campaign_id=camp.id,
            business_name="Soho Salon",
            normalized_name="soho salon",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            social_url="https://instagram.com/sohosalon",
            source="nominatim",
            source_ref="node/2",
        )
        chain = Lead(
            campaign_id=camp.id,
            business_name="Hilton London",
            normalized_name="hilton london",
            niche_key="boutique_hotel",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            website_url="https://www.hilton.com/london",
            root_domain="hilton.com",
            source="nominatim",
            source_ref="node/3",
        )
        redirect_ig = Lead(
            campaign_id=camp.id,
            business_name="Redirected Studio",
            normalized_name="redirected studio",
            niche_key="salon_spa",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            website_url="https://redirected.example",
            root_domain="redirected.example",
            source="nominatim",
            source_ref="node/4",
        )
        db.add_all([no_site, social_only, chain, redirect_ig])
        db.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if "redirected.example" in str(request.url):
                return httpx.Response(302, headers={"location": "https://www.instagram.com/redirected"})
            return httpx.Response(200, text="<html><body>Instagram</body></html>")

        summary = asyncio.run(
            run_campaign_scan(
                db,
                camp.id,
                transport=httpx.MockTransport(handler),
            )
        )
        assert summary.scanned == 4
        assert summary.hot == 0
        assert summary.warm == 2  # social_only + redirect_ig have social DM routes
        assert summary.unreachable == 1  # no_site has zero contact routes
        assert summary.skipped == 1
        assert summary.chains_skipped == 1

        # Name-based chain check works even when website_url is missing
        unnamed_chain = Lead(
            campaign_id=camp.id,
            business_name="Best Western Palace",
            normalized_name="best western palace",
            niche_key="boutique_hotel",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            source="nominatim",
            source_ref="node/99",
        )
        chain_res = asyncio.run(audit_lead_website(unnamed_chain))
        assert chain_res.is_corporate_chain is True
        assert chain_res.need_bucket == "skip"

        db.refresh(no_site)
        db.refresh(social_only)
        db.refresh(chain)
        db.refresh(redirect_ig)
        # Phase 1 unified 5-factor qualification: no contact route -> UNREACHABLE (never HOT!)
        assert no_site.need_bucket == "unreachable" and no_site.qualification_label == "UNREACHABLE"
        assert social_only.need_bucket == "warm" and social_only.qualification_label == "WARM"
        assert chain.need_bucket == "skip" and chain.status == "skipped"
        assert redirect_ig.audit.redirects_to_social is True and redirect_ig.need_bucket == "warm"
    finally:
        db.close()


def test_pagespeed_response_parsing() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "lighthouseResult": {
                    "categories": {"performance": {"score": 0.42}},
                    "audits": {"largest-contentful-paint": {"numericValue": 5230.5}},
                }
            },
        )

    score, lcp = asyncio.run(
        fetch_pagespeed_mobile(
            "https://example.com", transport=httpx.MockTransport(handler)
        )
    )
    assert score == 42
    assert lcp == 5230.5


def test_email_extraction_junk_filter_and_ranking() -> None:
    assert is_junk_email("logo@2x.png") is True
    assert is_junk_email("noreply@brand.com") is True
    assert is_junk_email("sentry@wixpress.com") is True
    assert is_junk_email("jobs@brand.com") is True
    assert is_junk_email("example@domain.com") is True
    assert is_junk_email("sarah@brightsmile.com") is False

    html = """
    <html>
      <head>
        <script type="application/ld+json">{"@type":"Dentist","email":"office@brightsmile.com"}</script>
      </head>
      <body>
        <a href="mailto:sarah@brightsmile.com?subject=Book">Email Dr. Sarah</a>
        <img src="banner@2x.png">
        <p>Ignore no-reply@brightsmile.com and reach us at hello [at] brightsmile [dot] com.</p>
      </body>
    </html>
    """
    extracted = extract_emails_from_html(html)
    assert "sarah@brightsmile.com" in extracted
    assert "office@brightsmile.com" in extracted
    assert "hello@brightsmile.com" in extracted
    assert all("no-reply" not in e and "png" not in e for e in extracted)

    _, personal_score = classify_and_rank_email("sarah@brightsmile.com", "brightsmile.com")
    _, generic_score = classify_and_rank_email("info@brightsmile.com", "brightsmile.com")
    _, webmail_score = classify_and_rank_email("brightsmile@gmail.com", "brightsmile.com")
    assert personal_score > generic_score > webmail_score


def test_email_crawler_follows_same_domain_contact_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return httpx.Response(404)
        if url == "https://boutique.example/contact":
            return httpx.Response(
                200,
                text="<html><body><a href='mailto:founder@boutique.example'>Founder</a></body></html>",
            )
        if url == "https://boutique.example":
            return httpx.Response(
                200,
                text=(
                    "<html><body>"
                    "<a href='/contact'>Contact Us</a>"
                    "<a href='https://external.example/contact'>External</a>"
                    "</body></html>"
                ),
            )
        return httpx.Response(404)

    found = asyncio.run(
        crawl_site_for_emails(
            "https://boutique.example",
            root_domain="boutique.example",
            transport=httpx.MockTransport(handler),
        )
    )
    assert found == ["founder@boutique.example"]


def test_mx_verifier_syntax_disposable_typo_and_dns() -> None:
    class _FakeMX:
        def __init__(self, pref: int, exchange: str) -> None:
            self.preference = pref
            self.exchange = exchange

    class _FakeResolver:
        def resolve(self, qname: str, rdtype: str):
            if qname == "good.example" and rdtype == "MX":
                return [_FakeMX(10, "aspmx.l.google.com.")]
            if qname == "dead.example":
                raise dns.resolver.NXDOMAIN()
            if qname == "nullmx.example" and rdtype == "MX":
                return [_FakeMX(0, ".")]
            raise dns.resolver.NoAnswer()

    verifier = MXOnlyVerifier(resolver=_FakeResolver())

    bad_syntax = asyncio.run(verifier.verify("not-an-email"))
    assert bad_syntax.status == "invalid"
    assert bad_syntax.syntax_valid is False

    disposable = asyncio.run(verifier.verify("abc@mailinator.com"))
    assert disposable.status == "invalid"
    assert disposable.is_disposable is True

    typo = asyncio.run(verifier.verify("owner@gmial.com"))
    assert typo.status == "risky"
    assert "gmail.com" in (typo.detail or "")

    good = asyncio.run(verifier.verify("hello@good.example"))
    assert good.status == "valid"
    assert good.mx_valid is True
    assert good.mx_hosts == ["aspmx.l.google.com"]

    dead = asyncio.run(verifier.verify("hello@dead.example"))
    assert dead.status == "invalid"
    assert dead.mx_valid is False

    null_mx = asyncio.run(verifier.verify("hello@nullmx.example"))
    assert null_mx.status == "invalid"
    assert null_mx.mx_valid is False


class _FakeVerifier(EmailVerifierAdapter):
    name = "fake"

    async def verify(self, email: str) -> VerificationResult:
        if "dead" in email:
            return VerificationResult(
                email=email, syntax_valid=True, is_disposable=False, mx_valid=False, status="invalid"
            )
        return VerificationResult(
            email=email,
            syntax_valid=True,
            is_disposable=False,
            mx_valid=True,
            mx_hosts=["mx.example"],
            status="valid",
        )


def test_run_email_finding_and_call_dm_fallback(tmp_path: Path) -> None:
    db = _make_session(tmp_path)
    try:
        camp = Campaign(
            name="Austin Dentists",
            country_code="US",
            city="Austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        db.add(camp)
        db.flush()

        lead_with_site = Lead(
            campaign_id=camp.id,
            business_name="Bright Smile",
            normalized_name="bright smile",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            website_url="https://brightsmile.example",
            root_domain="brightsmile.example",
            status="qualified",
            need_score=80,
            need_bucket="hot",
            source="nominatim",
            source_ref="node/1",
        )
        lead_no_email = Lead(
            campaign_id=camp.id,
            business_name="No Email Clinic",
            normalized_name="no email clinic",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            phone="+1 512 555 0199",
            status="qualified",
            need_score=85,
            need_bucket="hot",
            source="nominatim",
            source_ref="node/2",
        )
        lead_skipped = Lead(
            campaign_id=camp.id,
            business_name="Skipped Chain",
            normalized_name="skipped chain",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            status="skipped",
            need_score=0,
            need_bucket="skip",
            source="nominatim",
            source_ref="node/3",
        )
        db.add_all([lead_with_site, lead_no_email, lead_skipped])
        db.flush()
        db.add(
            WebsiteAudit(
                lead_id=lead_with_site.id,
                final_url="https://brightsmile.example",
                reachable=True,
                need_score=80,
            )
        )
        db.add(
            Contact(
                lead_id=lead_no_email.id,
                email="old@dead.example",
                local_part="old",
                domain="dead.example",
                source="osm",
                syntax_valid=True,
            )
        )
        db.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if str(request.url).endswith("/robots.txt"):
                return httpx.Response(404)
            return httpx.Response(
                200,
                text=(
                    "<html><body>"
                    "<a href='mailto:info@brightsmile.example'>Info</a>"
                    "<a href='mailto:owner@brightsmile.example'>Owner</a>"
                    "</body></html>"
                ),
            )

        summary = asyncio.run(
            run_email_finding(
                db,
                camp.id,
                verifier=_FakeVerifier(),
                transport=httpx.MockTransport(handler),
            )
        )
        assert summary.processed == 2  # skipped chain untouched
        assert summary.leads_with_valid_email == 1
        assert summary.leads_routed_to_call_dm == 1
        assert summary.invalid_filtered == 1

        primary = db.query(Contact).filter_by(lead_id=lead_with_site.id, is_primary=True).one()
        assert primary.email == "owner@brightsmile.example"  # ranked above info@
        assert primary.verification_status == "valid"

        db.refresh(lead_no_email)
        assert lead_no_email.call_dm_only is True
        assert lead_no_email.status == "no_email"
    finally:
        db.close()


def test_phase3_api_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "api3.db"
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
            name="Test Camp",
            country_code="GB",
            city="London",
            timezone="Europe/London",
            niche_key="dentist",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Mayfair Dental",
            normalized_name="mayfair dental",
            niche_key="dentist",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            source="nominatim",
            source_ref="node/501",
        )
        db.add(lead)
        db.commit()
        camp_id, lead_id = camp.id, lead.id

    with TestClient(app) as client:
        scan_res = client.post(f"/campaigns/{camp_id}/scan", json={"limit": 10})
        assert scan_res.status_code == 200
        assert scan_res.json()["unreachable"] == 1

        email_res = client.post(f"/campaigns/{camp_id}/find-emails", json={"limit": 10})
        assert email_res.status_code == 200
        assert email_res.json()["leads_routed_to_call_dm"] == 1

        detail_res = client.get(f"/leads/{lead_id}")
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert detail["need_bucket"] == "unreachable"
        assert detail["qualification_label"] == "UNREACHABLE"
        assert detail["call_dm_only"] is True
        assert detail["audit"]["need_score"] == 85

    get_settings.cache_clear()
