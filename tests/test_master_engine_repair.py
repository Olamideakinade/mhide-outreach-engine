"""Comprehensive Master Engine Repair tests (Phases 2-12, all 29 verification scenarios)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.search_api import SearchAPIAdapter
from app.config import Settings
from app.db import create_db_engine, init_db
from app.models import Campaign, Contact, Lead, Message, Sequence, WebsiteAudit
from app.services.autopilot import _auto_approve_clean_drafts
from app.services.identity_verifier import verify_business_website_identity
from app.services.research_intelligence import (
    classify_website_opportunity,
    detect_communication_language,
    extract_structured_business_evidence,
)
from app.services.scanner import audit_lead_website
from app.services.website_discovery import (
    generate_discovery_queries,
    run_multi_stage_website_discovery,
    score_website_candidate,
)


def _make_session(tmp_path: Path, name: str = "repair.db"):
    url = f"sqlite:///{tmp_path / name}"
    eng = create_db_engine(url)
    init_db(
        target_engine=eng,
        settings=Settings(_env_file=None, database_url=url, app_env="test"),
    )
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)


def _lead(**kwargs) -> Lead:
    defaults = dict(
        campaign_id=1,
        business_name="Marina Glow Aesthetics",
        normalized_name="marina glow aesthetics",
        niche_key="med_spa",
        city="Dubai",
        country_code="AE",
        timezone="Asia/Dubai",
        source="overpass",
        source_ref="node/r-1",
    )
    defaults.update(kwargs)
    return Lead(**defaults)


def test_discovery_queries_multi_signal_and_local_language() -> None:
    qs_en = generate_discovery_queries(
        business_name="Marina Glow Aesthetics LLC",
        city="Dubai",
        country_code="AE",
        phone="+971 50 123 4567",
        address="Jumeirah Beach Road, Dubai",
        niche_key="med_spa",
        social_url="https://instagram.com/marinaglowdubai",
        max_queries=8,
    )
    assert any("Marina Glow Aesthetics" in q for q in qs_en)
    assert any("+971 50 123 4567" in q for q in qs_en)
    assert any("Jumeirah Beach Road" in q for q in qs_en)
    assert any("marinaglowdubai" in q for q in qs_en)

    qs_fr = generate_discovery_queries(
        business_name="Cabinet Dentaire Lumiere SARL",
        city="Paris",
        country_code="FR",
        niche_key="dentist",
        max_queries=4,
    )
    assert any("site officiel" in q.lower() for q in qs_fr)

    qs_ar = generate_discovery_queries(
        business_name="Al Noor Dental Clinic",
        city="Riyadh",
        country_code="SA",
        niche_key="dentist",
        max_queries=4,
    )
    assert any("الموقع الرسمي" in q for q in qs_ar)


def test_exact_and_alternative_domain_discovery_via_phone_and_brand() -> None:
    def fake_brave(request: httpx.Request) -> httpx.Response:
        q = request.url.params.get("q", "").lower()
        if "blue valley" in q:
            return httpx.Response(
                200,
                json={
                    "web": {
                        "results": [
                            {
                                "title": "Blue Star Hair Studio — unrelated",
                                "url": "https://bluestarhair.com",
                                "description": "Hair salon in Austin",
                            },
                            {
                                "title": "Blue Valley Salon | Yelp",
                                "url": "https://www.yelp.com/biz/blue-valley-salon",
                                "description": "Reviews for Blue Valley",
                            },
                            {
                                "title": "Blue Valley Salon",
                                "url": "https://instagram.com/bluevalleysalon",
                                "description": "Official IG",
                            },
                            {
                                "title": "BVS Beauty Lounge — Blue Valley Salon",
                                "url": "https://bvsbeautylounge.com",
                                "description": "Call +1 512 555 0199 at 120 Congress Ave, Austin",
                            },
                        ]
                    }
                },
            )
        return httpx.Response(200, json={"web": {"results": []}})

    adapter = SearchAPIAdapter(
        provider="brave",
        api_key="test-key",
        transport=httpx.MockTransport(fake_brave),
    )
    rep = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Blue Valley Salon",
            city="Austin",
            country_code="US",
            niche_key="salon_spa",
            phone="+1 512-555-0199",
            address="120 Congress Ave, Austin, TX",
            search_adapters=[adapter],
        )
    )
    assert rep.accepted_root == "bvsbeautylounge.com"
    assert rep.existence_status == "WEBSITE_VERIFIED"
    assert rep.social_url_found == "https://instagram.com/bluevalleysalon"
    assert any("yelp.com" in r.get("root_domain", "") and r.get("category") == "directory" for r in rep.rejected_candidates)
    assert any("bluestarhair.com" in r.get("root_domain", "") for r in rep.rejected_candidates)


def test_search_quota_exhausted_disabled_and_timeout_return_inconclusive() -> None:
    # 1. Quota exhausted (HTTP 402)
    def fake_402(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": "quota exceeded"})

    rep_402 = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Desert Pearl Clinic",
            city="Dubai",
            country_code="AE",
            search_adapters=[
                SearchAPIAdapter(provider="brave", api_key="k", transport=httpx.MockTransport(fake_402))
            ],
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])),
        )
    )
    assert rep_402.existence_status == "DISCOVERY_INCONCLUSIVE"
    assert rep_402.provider_statuses.get("brave") == "quota_exhausted"

    # 2. Search API disabled (no provider configured)
    rep_disabled = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Desert Pearl Clinic",
            city="Dubai",
            country_code="AE",
            search_adapters=[SearchAPIAdapter(provider="none", api_key="")],
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])),
        )
    )
    assert rep_disabled.existence_status == "DISCOVERY_INCONCLUSIVE"
    assert rep_disabled.provider_statuses.get("none") == "disabled"

    # 3. Search timeout
    def fake_timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    rep_to = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Desert Pearl Clinic",
            city="Dubai",
            country_code="AE",
            search_adapters=[
                SearchAPIAdapter(provider="brave", api_key="k", transport=httpx.MockTransport(fake_timeout))
            ],
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[])),
        )
    )
    assert rep_to.existence_status == "DISCOVERY_INCONCLUSIVE"
    assert rep_to.provider_statuses.get("brave") == "timeout"


def test_adequate_empty_search_distinguishes_social_directory_and_none() -> None:
    def empty_search(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"web": {"results": []}})

    adapter = SearchAPIAdapter(provider="brave", api_key="k", transport=httpx.MockTransport(empty_search))
    clearbit_empty = httpx.MockTransport(lambda req: httpx.Response(200, json=[]))

    rep_none = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Unique Oasis Bakery",
            city="Dubai",
            country_code="AE",
            search_adapters=[adapter],
            transport=clearbit_empty,
        )
    )
    assert rep_none.adequate_coverage is True
    assert rep_none.existence_status == "NO_WEBSITE_FOUND"

    rep_social = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Unique Oasis Bakery",
            city="Dubai",
            country_code="AE",
            existing_social_url="https://instagram.com/uniqueoasis",
            search_adapters=[adapter],
            transport=clearbit_empty,
        )
    )
    assert rep_social.existence_status == "SOCIAL_ONLY"

    def dir_only_search(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"web": {"results": [{"title": "Unique Oasis Bakery", "url": "https://www.tripadvisor.com/r/123", "description": ""}]}},
        )

    rep_dir = asyncio.run(
        run_multi_stage_website_discovery(
            business_name="Unique Oasis Bakery",
            city="Dubai",
            country_code="AE",
            search_adapters=[SearchAPIAdapter(provider="brave", api_key="k", transport=httpx.MockTransport(dir_only_search))],
            transport=clearbit_empty,
        )
    )
    assert rep_dir.existence_status == "DIRECTORY_ONLY"


def test_identity_verifier_requires_independent_signals_and_matches_jsonld() -> None:
    # Domain keyword alone MUST NOT become VERIFIED
    weak = verify_business_website_identity(
        business_name="Marina Glow Aesthetics",
        city="Dubai",
        country_code="AE",
        website_url="https://marinaglow.ae",
    )
    assert weak.status != "VERIFIED"

    # Name + phone + address + social cross-link => VERIFIED
    strong = verify_business_website_identity(
        business_name="Marina Glow Aesthetics",
        city="Dubai",
        country_code="AE",
        niche_key="med_spa",
        phone="+971 50 777 8899",
        address="Jumeirah Beach Road, Dubai",
        social_url="https://instagram.com/marinaglowdubai",
        website_url="https://glowclinic.co.uk",  # Soft ccTLD mismatch overridden by verified phone!
        page_title="Marina Glow Aesthetics — Dubai",
        page_excerpt="Luxury skin & laser clinic on Jumeirah Beach Road, Dubai. Call +971 50 777 8899.",
        jsonld_same_as=["https://instagram.com/marinaglowdubai"],
    )
    assert strong.status == "VERIFIED"
    assert strong.confidence >= 0.7

    # Regulatory / competitor mismatch caught
    conflict = verify_business_website_identity(
        business_name="Marina Glow Aesthetics",
        city="Dubai",
        country_code="AE",
        website_url="https://ada.org",
        page_title="American Dental Association",
    )
    assert conflict.status == "IDENTITY_MISMATCH"
    assert conflict.is_regulatory_site is True


def test_scanner_http_403_429_404_timeout_dns_ssl_redirect_and_js_shell() -> None:
    # HTTP 403 -> ACCESS_RESTRICTED / BLOCKED_BY_HOST (never NO_WEBSITE_FOUND or IDENTITY_MISMATCH!)
    lead = _lead(website_url="https://marinaglow.ae", root_domain="marinaglow.ae")
    r403 = asyncio.run(
        audit_lead_website(
            lead, transport=httpx.MockTransport(lambda req: httpx.Response(403, text="Forbidden"))
        )
    )
    assert r403.website_status == "ACCESS_RESTRICTED"
    assert r403.existence_status == "WEBSITE_LIKELY"
    assert r403.availability_status == "BLOCKED_BY_HOST"
    assert r403.opportunity_type == "INSUFFICIENT_EVIDENCE"

    # HTTP 429 -> BOT_PROTECTED / BLOCKED_BY_HOST
    r429 = asyncio.run(
        audit_lead_website(
            lead, transport=httpx.MockTransport(lambda req: httpx.Response(429, text="Too many requests"))
        )
    )
    assert r429.website_status == "BOT_PROTECTED"
    assert r429.availability_status == "BLOCKED_BY_HOST"
    assert r429.existence_status == "WEBSITE_LIKELY"

    # HTTP 404 -> CONFIRMED_OFFLINE / HTTP_ERROR
    r404 = asyncio.run(
        audit_lead_website(
            lead, transport=httpx.MockTransport(lambda req: httpx.Response(404, text="Not Found"))
        )
    )
    assert r404.website_status == "CONFIRMED_OFFLINE"
    assert r404.availability_status == "HTTP_ERROR"

    # Timeout -> CONNECTION_TIMEOUT / TEMPORARILY_UNAVAILABLE
    def raise_timeout(req: httpx.Request):
        raise httpx.ReadTimeout("timed out")

    r_to = asyncio.run(audit_lead_website(lead, transport=httpx.MockTransport(raise_timeout)))
    assert r_to.website_status == "CONNECTION_TIMEOUT"
    assert r_to.availability_status == "TEMPORARILY_UNAVAILABLE"
    assert r_to.opportunity_type == "INSUFFICIENT_EVIDENCE"

    # DNS failure -> DNS_FAILURE / DNS_ERROR
    def raise_dns(req: httpx.Request):
        raise httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known")

    r_dns = asyncio.run(audit_lead_website(lead, transport=httpx.MockTransport(raise_dns)))
    assert r_dns.website_status == "DNS_FAILURE"
    assert r_dns.availability_status == "DNS_ERROR"

    # SSL failure -> SSL_OR_TLS_ERROR / SSL_ERROR
    def raise_ssl(req: httpx.Request):
        raise httpx.ConnectError("SSL: CERTIFICATE_VERIFY_FAILED certificate has expired")

    r_ssl = asyncio.run(audit_lead_website(lead, transport=httpx.MockTransport(raise_ssl)))
    assert r_ssl.website_status == "SSL_OR_TLS_ERROR"
    assert r_ssl.availability_status == "SSL_ERROR"

    # Redirect handling -> WORKING_WITH_REDIRECT / REDIRECTING
    def redirect_handler(req: httpx.Request):
        if str(req.url).startswith("http://marinaglow.ae"):
            return httpx.Response(301, headers={"Location": "https://www.marinaglow.ae/"})
        return httpx.Response(
            200,
            text=(
                '<html><head><title>Marina Glow Aesthetics Dubai</title>'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<meta name="description" content="Aesthetics clinic in Dubai"></head>'
                '<body><h1>Marina Glow Aesthetics</h1><a href="/book">Book Now</a></body></html>'
            ),
        )

    lead_http = _lead(website_url="http://marinaglow.ae", root_domain="marinaglow.ae")
    r_red = asyncio.run(audit_lead_website(lead_http, transport=httpx.MockTransport(redirect_handler)))
    assert r_red.website_status == "WORKING_WITH_REDIRECT"
    assert r_red.availability_status == "REDIRECTING"
    assert r_red.opportunity_type == "WELL_BUILT_WEBSITE"

    # JS SPA shell -> INSUFFICIENT_EVIDENCE (never falsely labeled empty/basic)
    spa_html = '<html><head><title>Marina Glow Aesthetics</title></head><body><div id="root"></div><noscript>Enable JavaScript</noscript></body></html>'
    ev = extract_structured_business_evidence(spa_html, base_url="https://marinaglow.ae")
    assert ev.is_js_app_shell is True
    opp_spa, _, rec_spa = classify_website_opportunity(
        existence_status="WEBSITE_VERIFIED",
        availability_status="ONLINE",
        is_js_app_shell=True,
    )
    assert opp_spa == "INSUFFICIENT_EVIDENCE"
    assert rec_spa == "REVIEW"


def test_language_detection_enterprise_and_well_built_skip() -> None:
    assert detect_communication_language(country_code="FR", html_lang="fr")["code"] == "fr"
    assert detect_communication_language(
        country_code="AE", page_text="مرحبا بكم في عيادة النور لطب الأسنان في دبي خدماتنا المتخصصة"
    )["code"] == "ar"
    assert detect_communication_language(
        country_code="FR", html_lang="fr", manual_override="en"
    )["code"] == "en"

    opp_ent, _, rec_ent = classify_website_opportunity(
        existence_status="WEBSITE_VERIFIED",
        availability_status="ONLINE",
        is_enterprise_signal=True,
    )
    assert opp_ent == "ENTERPRISE_OR_CHAIN"
    assert rec_ent == "SKIP"

    opp_good, _, rec_good = classify_website_opportunity(
        existence_status="WEBSITE_VERIFIED",
        availability_status="ONLINE",
        has_https=True,
        ssl_valid=True,
        has_mobile_viewport=True,
        has_booking_cta=True,
        has_title=True,
        has_meta_description=True,
        has_h1=True,
        services_count=4,
    )
    assert opp_good == "WELL_BUILT_WEBSITE"
    assert rec_good == "SKIP"


def test_autopilot_blocks_inconclusive_well_built_and_enterprise_leads(tmp_path: Path) -> None:
    SessionCls = _make_session(tmp_path, "repair_auto.db")
    clean_body = (
        "Hi there,\n\n"
        "Your Dubai listing currently links straight to Instagram without a standalone site. "
        "I build clean, focused clinic websites so patients can browse treatments easily.\n\n"
        "Okay if I send a quick 45-second walkthrough showing a 1-page homepage direction?\n\n"
        "Best,\nMhide\nWeb Developer\n\n"
        "If this isn't relevant, just reply 'no' and I won't reach out again."
    )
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

        def mk(idx: int, ex: str, opp: str, id_st: str = "VERIFIED") -> Sequence:
            lead = Lead(
                campaign_id=camp.id,
                business_name=f"Glow Clinic {idx}",
                normalized_name=f"glow clinic {idx}",
                niche_key="med_spa",
                city="Dubai",
                country_code="AE",
                timezone="Asia/Dubai",
                root_domain=f"glow{idx}.ae",
                source="overpass",
                source_ref=f"node/gc-{idx}",
                status="qualified",
                need_score=85,
                need_bucket="hot",
                metadata_json={"outreach_brief": {"recommendation": "CONTACT"}},
            )
            db.add(lead)
            db.flush()
            db.add(
                WebsiteAudit(
                    lead_id=lead.id,
                    website_status="WORKING" if opp == "WELL_BUILT_WEBSITE" else "NO_WEBSITE_FOUND",
                    existence_status=ex,
                    availability_status="ONLINE",
                    opportunity_type=opp,
                    identity_status=id_st,
                    need_score=85,
                )
            )
            c = Contact(
                lead_id=lead.id,
                email=f"owner@glow{idx}.ae",
                local_part="owner",
                domain=f"glow{idx}.ae",
                source="website",
                mx_valid=True,
                verification_status="valid",
                email_status="VERIFIED_PUBLIC_BUSINESS_EMAIL",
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
                    subject=f"Glow Clinic {idx} — site",
                    body=clean_body,
                    status="draft",
                )
            )
            return seq

        s_ok = mk(1, "SOCIAL_ONLY", "NO_WEBSITE")
        s_inc = mk(2, "DISCOVERY_INCONCLUSIVE", "INSUFFICIENT_EVIDENCE")
        s_good = mk(3, "WEBSITE_VERIFIED", "WELL_BUILT_WEBSITE")
        s_ent = mk(4, "WEBSITE_VERIFIED", "ENTERPRISE_OR_CHAIN")
        s_mm = mk(5, "WEBSITE_LIKELY", "WEBSITE_WITH_OPPORTUNITIES", id_st="IDENTITY_MISMATCH")
        db.commit()

        assert _auto_approve_clean_drafts(db) == 1
        db.refresh(s_ok)
        assert s_ok.state == "approved"
        for blocked in (s_inc, s_good, s_ent, s_mm):
            db.refresh(blocked)
            assert blocked.state == "draft"
