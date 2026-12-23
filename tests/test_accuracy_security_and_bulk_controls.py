"""Isolated tests for discovery accuracy, website failure classification, honest email tiers, fail-closed prod auth, and safe bulk clear/delete controls."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.adapters.base import LeadSourceAdapter, RawLead
from app.adapters.nominatim import parse_nominatim_items
from app.adapters.overpass import parse_overpass_elements
from app.adapters.search_api import SearchAPIAdapter
from app.config import Settings, get_settings
from app.db import create_db_engine, get_db, init_db
from app.main import create_app
from app.models import Campaign, Contact, DeletedLead, Lead, Message, Sequence, WebsiteAudit
from app.services.autopilot import _auto_approve_clean_drafts
from app.services.discovery import record_lead_tombstone, run_discovery
from app.services.email_finder import (
    decode_cloudflare_email,
    describe_contact_verification_tier,
    extract_emails_from_html,
)
from app.services.scanner import (
    analyze_html,
    audit_lead_website,
    is_corporate_chain_lead,
)
from app.services.web_enricher import lookup_domain_clearbit


def _make_session(tmp_path: Path, name: str = "upgrade.db") -> tuple[str, sessionmaker[Session]]:
    db_file = tmp_path / name
    url = f"sqlite:///{db_file}"
    eng = create_db_engine(url)
    cfg = Settings(_env_file=None, database_url=url, app_env="test", dry_run=True)
    init_db(target_engine=eng, settings=cfg)
    return url, sessionmaker(bind=eng, autoflush=False, autocommit=False, class_=Session)


class _StaticAdapter(LeadSourceAdapter):
    name = "static_test"

    def __init__(self, items: list[RawLead]) -> None:
        self._items = items

    async def discover(self, **kwargs) -> list[RawLead]:
        return list(self._items)


def test_closed_and_public_pois_filtered_and_independent_brands_not_chains() -> None:
    elements = [
        {
            "type": "node",
            "id": 10,
            "tags": {"name": "Old Closed Dental", "disused:amenity": "dentist"},
        },
        {
            "type": "node",
            "id": 11,
            "tags": {"name": "City Public Hospital", "amenity": "hospital", "operator:type": "public"},
        },
        {
            "type": "node",
            "id": 12,
            "tags": {
                "name": "Harbour Boutique Hostel",
                "tourism": "hostel",
                "brand": "Harbour Boutique Hostel",
                "website": "https://harbourhostel.co.uk",
            },
        },
    ]
    parsed = parse_overpass_elements(
        elements,
        niche_key="boutique_hotel",
        city="London",
        country_code="GB",
        timezone="Europe/London",
    )
    assert len(parsed) == 1
    assert parsed[0].business_name == "Harbour Boutique Hostel"
    assert parsed[0].metadata["has_brand_wikidata"] is False

    # Independent hostel with self-tagged brand name must NOT be treated as a corporate chain
    indep_lead = Lead(
        campaign_id=1,
        business_name="Harbour Boutique Hostel",
        normalized_name="harbour boutique hostel",
        niche_key="boutique_hotel",
        city="London",
        country_code="GB",
        timezone="Europe/London",
        website_url="https://harbourhostel.co.uk",
        root_domain="harbourhostel.co.uk",
        source="overpass",
        source_ref="node/12",
        metadata_json=parsed[0].metadata,
    )
    assert is_corporate_chain_lead(indep_lead) is False

    # Generic OSM placeholder is skipped accurately WITHOUT being mislabeled a corporate chain
    generic_lead = Lead(
        campaign_id=1,
        business_name="Office/Gym",
        normalized_name="office gym",
        niche_key="gym_fitness",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        source="overpass",
        source_ref="node/13",
    )
    assert is_corporate_chain_lead(generic_lead) is False
    audit_gen = asyncio.run(audit_lead_website(generic_lead))
    assert audit_gen.need_bucket == "skip"
    assert audit_gen.is_corporate_chain is False
    assert audit_gen.failure_type == "generic_placeholder"

    # Nominatim filters foreign country codes and closed extratags
    nom_items = [
        {"osm_type": "node", "osm_id": 1, "name": "Closed Spa", "extratags": {"closed": "yes"}, "address": {"country_code": "gb"}},
        {"osm_type": "node", "osm_id": 2, "name": "Paris Clinic", "extratags": {}, "address": {"country_code": "fr"}},
        {"osm_type": "node", "osm_id": 3, "name": "Mayfair Aesthetics", "extratags": {}, "address": {"country_code": "gb"}},
    ]
    nom_parsed = parse_nominatim_items(
        nom_items,
        niche_key="med_spa",
        city="London",
        country_code="GB",
        timezone="Europe/London",
    )
    assert [r.business_name for r in nom_parsed] == ["Mayfair Aesthetics"]


def test_strict_business_to_website_matching_blocks_competitors_and_directories() -> None:
    def search_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "Book on Fresha - Best Salons in Austin",
                            "url": "https://www.fresha.com/a/velvet-glow-austin",
                            "description": "Book online at support@fresha.com",
                        },
                        {
                            "title": "Austin Cosmetic Dental | Austin TX Dentist",
                            "url": "https://austincosmeticdental.com",
                            "description": "Contact competitor at info@austincosmeticdental.com",
                        },
                        {
                            "title": "Oakridge Family Dental | Dentist in Austin",
                            "url": "https://oakridgedentalaustin.com",
                            "description": "Email Oakridge Family Dental at hello@oakridgedentalaustin.com",
                        },
                    ]
                }
            },
        )

    cfg = Settings(
        _env_file=None,
        app_env="test",
        search_api_provider="brave",
        search_api_key="fake-brave-key",
    )
    adapter = SearchAPIAdapter(
        settings=cfg, transport=httpx.MockTransport(search_handler)
    )

    # Searching for "Austin Family Dental" must NOT attach "austincosmeticdental.com"!
    bad_site, _ = asyncio.run(
        adapter.find_business_website("Austin Family Dental", "Austin", country_code="US")
    )
    assert bad_site is None

    # Searching for "Oakridge Family Dental" DOES match oakridgedentalaustin.com and ignores competitor/Fresha emails
    emails, good_site = asyncio.run(
        adapter.find_public_emails_for_business(
            "Oakridge Family Dental", "Austin", country_code="US"
        )
    )
    assert good_site == "https://oakridgedentalaustin.com"
    assert emails == ["hello@oakridgedentalaustin.com"]

    # Clearbit also rejects generic city+niche overlap without distinctive brand match
    def clearbit_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[{"name": "Austin Cosmetic Dental", "domain": "austincosmeticdental.com"}],
        )

    cb_site, _ = asyncio.run(
        lookup_domain_clearbit(
            "Austin Family Dental",
            country_code="US",
            transport=httpx.MockTransport(clearbit_handler),
        )
    )
    assert cb_site is None


def test_dedup_keeps_distinct_multi_domain_businesses_while_enforcing_tombstones(
    tmp_path: Path,
) -> None:
    _, SessionCls = _make_session(tmp_path, "dedup.db")
    with SessionCls() as db:
        camp = Campaign(
            name="Austin Dental",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        db.add(camp)
        db.commit()

        batch = [
            RawLead(
                source="overpass",
                source_ref="node/1",
                business_name="Smile Dental",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                website_url="https://northaustinsmiledental.com",
                address="100 North Lamar Blvd, Austin",
            ),
            # Same normalized name in Austin, but completely different official website domain -> keep!
            RawLead(
                source="overpass",
                source_ref="node/2",
                business_name="Smile Dental",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                website_url="https://southcongresssmiledental.com",
                address="2400 South Congress Ave, Austin",
            ),
            # True duplicate with same domain -> skip!
            RawLead(
                source="overpass",
                source_ref="node/3",
                business_name="Smile Dental North",
                niche_key="dentist",
                city="Austin",
                country_code="US",
                timezone="America/Chicago",
                website_url="https://www.northaustinsmiledental.com/contact",
            ),
        ]
        summary = asyncio.run(
            run_discovery(db, camp.id, adapters=[_StaticAdapter(batch)])
        )
        db.commit()
        assert summary.inserted == 2
        assert summary.duplicates_skipped == 1

        # Record tombstone for one lead and confirm it never reappears
        first_lead = db.query(Lead).filter_by(source_ref="node/1").one()
        record_lead_tombstone(db, first_lead, reason="deleted")
        db.delete(first_lead)
        db.commit()

        summary2 = asyncio.run(
            run_discovery(db, camp.id, adapters=[_StaticAdapter([batch[0]])])
        )
        assert summary2.inserted == 0
        assert summary2.duplicates_skipped == 1


def test_scanner_www_fallback_and_transient_vs_dead_classification() -> None:
    # 1. Apex fails ConnectError, but www. succeeds 200 OK -> never falsely marked broken!
    lead_www = Lead(
        campaign_id=1,
        business_name="Lakeline Nails",
        normalized_name="lakeline nails",
        niche_key="salon_spa",
        city="Austin",
        country_code="US",
        timezone="America/Chicago",
        website_url="https://lakelinenails.example",
        root_domain="lakelinenails.example",
        source="overpass",
        source_ref="node/50",
    )

    def www_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "lakelinenails.example":
            raise httpx.ConnectError("Connection refused on apex")
        return httpx.Response(
            200,
            text=(
                "<html lang='en'><head><title>Lakeline Nails</title>"
                "<meta name='viewport' content='width=device-width'>"
                "<meta name='description' content='Nail salon in Austin'></head>"
                "<body><nav><a href='/services'>Services</a></nav><h1>Lakeline Nails</h1>"
                "<a href='/book'>Book Appointment</a><footer>© 2026</footer></body></html>"
            ),
        )

    res_www = asyncio.run(
        audit_lead_website(lead_www, transport=httpx.MockTransport(www_handler))
    )
    assert res_www.reachable is True
    assert res_www.is_parked_or_dead is False
    assert res_www.need_score == 0

    # 2. Non-NXDOMAIN ConnectError on both apex and www -> classified as transient/unverified (NOT dead!)
    def transient_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("TLS handshake reset by peer")

    res_trans = asyncio.run(
        audit_lead_website(lead_www, transport=httpx.MockTransport(transient_handler))
    )
    assert res_trans.is_parked_or_dead is False
    assert res_trans.failure_type == "transient_connection"
    assert res_trans.need_bucket == "warm"

    # 3. Definitive NXDOMAIN on both apex and www -> genuinely dead/unregistered domain
    def nxdomain_handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known")

    res_nx = asyncio.run(
        audit_lead_website(lead_www, transport=httpx.MockTransport(nxdomain_handler))
    )
    assert res_nx.is_parked_or_dead is True
    assert res_nx.failure_type == "dns_unregistered"
    assert res_nx.need_bucket == "hot"

    # 4. Dead '#' booking button without contact form is flagged accurately
    dead_cta = analyze_html(
        "<html><head><title>Spa</title><meta name='viewport' content='width=device-width'>"
        "<meta name='description' content='Spa'></head>"
        "<body><h1>Spa</h1><a href='#'>Book Now</a><footer>© 2026</footer></body></html>",
        final_url="https://spa.example",
        http_status=200,
        ssl_valid=True,
        ssl_error=None,
        current_year=2026,
    )
    assert dead_cta.has_booking_cta is False
    assert any("inactive '#'" in r for r in dead_cta.reasons)


def test_cloudflare_email_decoding_and_honest_verification_tiers(tmp_path: Path) -> None:
    # Encode "owner@oakdental.com" with XOR key 0x2A
    target_email = "owner@oakdental.com"
    key = 0x2A
    cf_hex = f"{key:02x}" + "".join(f"{ord(ch) ^ key:02x}" for ch in target_email)
    assert decode_cloudflare_email(cf_hex) == target_email

    html = f'<html><body><a class="__cf_email__" data-cfemail="{cf_hex}">[email&#160;protected]</a></body></html>'
    assert extract_emails_from_html(html) == [target_email]

    # Honest tier distinction: On-site domain MX vs third-party search MX-only
    onsite_c = Contact(
        lead_id=1,
        email="owner@oakdental.com",
        local_part="owner",
        domain="oakdental.com",
        source="website",
        mx_valid=True,
        verification_status="valid",
    )
    search_c = Contact(
        lead_id=1,
        email="info@oakdental.com",
        local_part="info",
        domain="oakdental.com",
        source="search",
        mx_valid=True,
        verification_status="valid",
    )
    t_onsite = describe_contact_verification_tier(onsite_c, "oakdental.com")
    t_search = describe_contact_verification_tier(search_c, "oakdental.com")
    assert t_onsite["tier"] == "onsite_domain_mx"
    assert t_onsite["safe_for_auto_send"] is True
    assert t_search["tier"] == "search_domain_mx"
    assert t_search["safe_for_auto_send"] is False
    assert "not individual mailbox" in t_search["note"]

    # Autopilot refuses to auto-approve unconfirmed search-snippet contacts
    _, SessionCls = _make_session(tmp_path, "autopilot_guard.db")
    with SessionCls() as db:
        camp = Campaign(
            name="Austin Dental",
            country_code="US",
            city="Austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        db.add(camp)
        db.flush()
        lead = Lead(
            campaign_id=camp.id,
            business_name="Oak Dental",
            normalized_name="oak dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            website_url="http://oakdental.com",
            root_domain="oakdental.com",
            source="overpass",
            source_ref="node/77",
            status="qualified",
            need_score=80,
            need_bucket="hot",
            metadata_json={"outreach_brief": {"recommendation": "CONTACT"}},
        )
        db.add(lead)
        db.flush()
        c_search = Contact(
            lead_id=lead.id,
            email="info@oakdental.com",
            local_part="info",
            domain="oakdental.com",
            source="search",
            mx_valid=True,
            verification_status="valid",
            is_primary=True,
        )
        db.add(c_search)
        db.flush()
        seq = Sequence(
            campaign_id=camp.id,
            lead_id=lead.id,
            contact_id=c_search.id,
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
                contact_id=c_search.id,
                direction="out",
                step=1,
                subject="oak dental website",
                body=(
                    "Hi Oak Dental team,\n\n"
                    "Noticed oakdental.com currently loads over plain HTTP without SSL in Chrome. "
                    "I'm an independent web developer and rebuild clean, secure clinic sites.\n\n"
                    "Would you be open to a quick 1-page outline?\n\n"
                    "Best,\nMhide\nWeb Developer\n\n"
                    "If this isn't relevant, just reply 'no' and I won't reach out again."
                ),
                status="draft",
            )
        )
        db.commit()

        assert _auto_approve_clean_drafts(db) == 0  # Blocked because source == 'search'
        c_search.source = "website"
        db.commit()
        assert _auto_approve_clean_drafts(db) == 1  # Allowed once confirmed on official website


def test_production_missing_dashboard_password_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, SessionCls = _make_session(tmp_path, "prod_auth.db")
    prod_eng = create_db_engine(url)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "")
    get_settings.cache_clear()

    import app.db as app_db
    import app.main as app_main

    monkeypatch.setattr(app_db, "engine", prod_eng)
    monkeypatch.setattr(app_main.autopilot_loop, "start", lambda: None)

    async def _noop_stop() -> None:
        return None

    monkeypatch.setattr(app_main.autopilot_loop, "stop", _noop_stop)

    app = create_app()

    def _override_db():
        with SessionCls() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        # Public health check still works for load balancers
        assert client.get("/health").status_code == 200
        # Dashboard & API MUST fail closed with 503 when DASHBOARD_PASSWORD is missing in production
        assert client.get("/").status_code == 503
        assert client.get("/overview").status_code == 503
        assert client.get("/campaigns").status_code == 503
        assert client.post("/auth/login", json={"password": ""}).status_code == 503

        # Once DASHBOARD_PASSWORD is set in production, normal 401 gate + Secure login cookie works
        monkeypatch.setenv("DASHBOARD_PASSWORD", "super-secret-passcode")
        get_settings.cache_clear()

        assert client.get("/overview").status_code == 401
        bad_login = client.post("/auth/login", json={"password": "wrong"})
        assert bad_login.status_code == 401

        ok_login = client.post("/auth/login", json={"password": "super-secret-passcode"})
        assert ok_login.status_code == 200
        assert "Secure" in ok_login.headers.get("set-cookie", "")
        assert client.get("/overview", headers={"x-dashboard-password": "super-secret-passcode"}).status_code == 200


def test_bulk_clear_and_delete_protects_approved_active_and_sent_outreach(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, SessionCls = _make_session(tmp_path, "bulk_safe.db")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()

    with SessionCls() as db:
        camp_mixed = Campaign(
            name="Austin — Dentists (Mixed)",
            country_code="US",
            city="Austin",
            city_preset_key="us_austin",
            timezone="America/Chicago",
            niche_key="dentist",
        )
        camp_unapproved = Campaign(
            name="Miami — Salons (Unapproved Only)",
            country_code="US",
            city="Miami",
            city_preset_key="us_miami",
            timezone="America/New_York",
            niche_key="salon_spa",
        )
        db.add_all([camp_mixed, camp_unapproved])
        db.flush()

        # Protected Lead 1: Approved sequence waiting for morning window
        lead_approved = Lead(
            campaign_id=camp_mixed.id,
            business_name="Approved Dental",
            normalized_name="approved dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            source="overpass",
            source_ref="node/1001",
            status="queued",
            need_score=85,
            need_bucket="hot",
        )
        # Protected Lead 2: Already sent step 1 (active sequence)
        lead_sent = Lead(
            campaign_id=camp_mixed.id,
            business_name="Already Sent Dental",
            normalized_name="already sent dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            source="overpass",
            source_ref="node/1002",
            status="sent",
            need_score=90,
            need_bucket="hot",
        )
        # Unapproved Lead 3 in camp_mixed (draft sequence)
        lead_draft = Lead(
            campaign_id=camp_mixed.id,
            business_name="Unapproved Draft Dental",
            normalized_name="unapproved draft dental",
            niche_key="dentist",
            city="Austin",
            country_code="US",
            timezone="America/Chicago",
            source="overpass",
            source_ref="node/1003",
            status="qualified",
            need_score=80,
            need_bucket="hot",
        )
        # Unapproved Lead 4 in camp_unapproved
        lead_miami_1 = Lead(
            campaign_id=camp_unapproved.id,
            business_name="Miami Glow Spa",
            normalized_name="miami glow spa",
            niche_key="salon_spa",
            city="Miami",
            country_code="US",
            timezone="America/New_York",
            source="overpass",
            source_ref="node/2001",
            status="new",
        )
        lead_miami_2 = Lead(
            campaign_id=camp_unapproved.id,
            business_name="Miami Beach Hair",
            normalized_name="miami beach hair",
            niche_key="salon_spa",
            city="Miami",
            country_code="US",
            timezone="America/New_York",
            source="overpass",
            source_ref="node/2002",
            status="warm",
            need_score=55,
            need_bucket="warm",
        )
        db.add_all([lead_approved, lead_sent, lead_draft, lead_miami_1, lead_miami_2])
        db.flush()

        for ld, em, seq_state, msg_status in [
            (lead_approved, "hi@approveddental.com", "approved", "approved"),
            (lead_sent, "hi@sentdental.com", "active", "sent"),
            (lead_draft, "hi@draftdental.com", "draft", "draft"),
        ]:
            c = Contact(
                lead_id=ld.id,
                email=em,
                local_part="hi",
                domain=em.split("@")[1],
                source="website",
                mx_valid=True,
                verification_status="valid",
                is_primary=True,
            )
            db.add(c)
            db.flush()
            seq = Sequence(
                campaign_id=ld.campaign_id,
                lead_id=ld.id,
                contact_id=c.id,
                state=seq_state,
                current_step=2 if seq_state == "active" else 1,
                max_steps=3,
            )
            db.add(seq)
            db.flush()
            db.add(
                Message(
                    sequence_id=seq.id,
                    lead_id=ld.id,
                    contact_id=c.id,
                    direction="out",
                    step=1,
                    subject="quick question",
                    body="Hello team",
                    status=msg_status,
                    dry_run=False,
                )
            )
        db.commit()
        mixed_id = camp_mixed.id
        unapp_id = camp_unapproved.id
        approved_lead_id = lead_approved.id
        sent_lead_id = lead_sent.id
        miami_1_id = lead_miami_1.id

    app = create_app()

    def _override_db():
        with SessionCls() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db

    with TestClient(app) as client:
        # 1. Check /campaigns exposes accurate protected vs unapproved counts
        camps = {c["id"]: c for c in client.get("/campaigns").json()}
        assert camps[mixed_id]["protected_count"] == 2
        assert camps[mixed_id]["unapproved_count"] == 1
        assert camps[unapp_id]["protected_count"] == 0
        assert camps[unapp_id]["unapproved_count"] == 2

        # 2. Bulk clear 1 Miami lead with allow-research (no tombstone created!)
        l_res = client.post(
            "/leads/bulk-action",
            json={
                "lead_ids": [miami_1_id, approved_lead_id],
                "action": "clear_allow_research",
                "protect_approved_and_sent": True,
            },
        )
        assert l_res.status_code == 200
        assert l_res.json()["deleted"] == 1
        assert l_res.json()["protected_skipped"] == 1

        # 2b. Pre-existing tombstone for a lead's (source, source_ref) must NOT crash delete_and_block!
        with SessionCls() as db:
            pre_tomb = Lead(
                campaign_id=unapp_id,
                business_name="Already Tombstoned Salon",
                normalized_name="already tombstoned salon",
                niche_key="salon_spa",
                city="Miami",
                country_code="US",
                timezone="America/New_York",
                source="nominatim",
                source_ref="node/dup-tomb-1",
                status="new",
            )
            db.add(pre_tomb)
            db.add(
                DeletedLead(
                    source="nominatim",
                    source_ref="node/dup-tomb-1",
                    normalized_name="already tombstoned salon",
                    city="Miami",
                    reason="deleted",
                )
            )
            db.commit()
            dup_lead_id = pre_tomb.id

        blk_res = client.post(
            "/leads/bulk-action",
            json={
                "lead_ids": [dup_lead_id],
                "action": "delete_and_block",
                "protect_approved_and_sent": True,
            },
        )
        assert blk_res.status_code == 200
        assert blk_res.json()["deleted"] == 1

        # Clean up that test tombstone so the assertion below verifies clear_unapproved adds 0 tombstones
        with SessionCls() as db:
            db.query(DeletedLead).delete()
            db.commit()

        # 3. Global 'delete_unapproved_campaigns' deletes Miami campaign, clears unapproved draft in Austin,
        #    and keeps Austin campaign + both Approved and Sent sequences 100% intact!
        c_res = client.post(
            "/campaigns/bulk-action",
            json={"action": "delete_unapproved_campaigns"},
        )
        assert c_res.status_code == 200
        body = c_res.json()
        assert body["campaigns_deleted"] == 1
        assert body["campaigns_preserved_with_approved"] == 1
        assert body["unapproved_leads_cleared"] == 2  # lead_draft + lead_miami_2
        assert body["protected_leads_kept"] == 2

        remaining_camps = client.get("/campaigns").json()
        assert len(remaining_camps) == 1
        assert remaining_camps[0]["id"] == mixed_id
        assert remaining_camps[0]["lead_count"] == 2
        assert remaining_camps[0]["protected_count"] == 2
        assert remaining_camps[0]["unapproved_count"] == 0

    # Verify DB state: zero DeletedLead tombstones created for cleared unapproved leads (re-searchable!),
    # and both approved & active sequences still exist untouched!
    with SessionCls() as db:
        assert db.query(DeletedLead).count() == 0
        kept_ids = {l.id for l in db.query(Lead).all()}
        assert kept_ids == {approved_lead_id, sent_lead_id}
        kept_states = {s.state for s in db.query(Sequence).all()}
        assert kept_states == {"approved", "active"}


def test_autonomous_campaign_auto_creation_and_telegram_draft_hud(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    from datetime import datetime, timezone
    from app.services.autopilot import auto_create_next_campaign
    from app.services.telegram_notifier import (
        compute_telegram_webhook_secret,
        process_telegram_update,
        push_pending_drafts_to_telegram,
    )

    url, SessionCls = _make_session(tmp_path, "tg_hud.db")
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TEST_HUD_TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "99887766")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "hud-pass")
    get_settings.cache_clear()
    cfg = get_settings()

    tg_calls: list[tuple[str, dict]] = []

    def tg_handler(req: httpx.Request) -> httpx.Response:
        method = req.url.path.rsplit("/", 1)[-1]
        body = json.loads(req.content.decode("utf-8")) if req.content else {}
        tg_calls.append((method, body))
        if method == "sendMessage":
            return httpx.Response(200, json={"ok": True, "result": {"message_id": 501}})
        return httpx.Response(200, json={"ok": True, "result": True})

    mock_tg = httpx.MockTransport(tg_handler)

    with SessionCls() as db:
        # 1. Autonomous campaign creation picks an unexplored market in business hours without duplicating
        wed_15_utc = datetime(2026, 12, 23, 15, 0, tzinfo=timezone.utc)  # 9:00 AM in Austin, 3:00 PM in London
        c1 = auto_create_next_campaign(db, wed_15_utc, settings=cfg)
        c2 = auto_create_next_campaign(db, wed_15_utc, settings=cfg)
        assert c1 is not None and c2 is not None
        assert (c1.city_preset_key, c1.niche_key) != (c2.city_preset_key, c2.niche_key)

        # 2. Seed a clean Draft sequence and push it to Telegram Draft HUD
        lead = Lead(
            campaign_id=c1.id,
            business_name="Bright Harbour Dental",
            normalized_name="bright harbour dental",
            niche_key=c1.niche_key,
            city=c1.city,
            country_code=c1.country_code,
            timezone=c1.timezone,
            website_url="http://brightharbourdental.com",
            root_domain="brightharbourdental.com",
            source="overpass",
            source_ref="node/8801",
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
                need_score=85,
                reasons_json=["Site loads over HTTP — shows 'Not Secure' in Chrome"],
            )
        )
        contact = Contact(
            lead_id=lead.id,
            email="hello@brightharbourdental.com",
            local_part="hello",
            domain="brightharbourdental.com",
            source="website",
            mx_valid=True,
            verification_status="valid",
            is_primary=True,
        )
        db.add(contact)
        db.flush()
        seq = Sequence(
            campaign_id=c1.id,
            lead_id=lead.id,
            contact_id=contact.id,
            state="draft",
            current_step=1,
            max_steps=3,
        )
        db.add(seq)
        db.flush()
        msg1 = Message(
            sequence_id=seq.id,
            lead_id=lead.id,
            contact_id=contact.id,
            direction="out",
            step=1,
            subject="Bright Harbour Dental website",
            body=(
                "Hi Bright Harbour Dental team,\n\n"
                "Noticed brightharbourdental.com currently loads over HTTP in Chrome. "
                "I'm an independent web developer and rebuild clean, secure clinic websites in 5–7 days.\n\n"
                "Would you be open to seeing a quick 1-page outline?\n\n"
                "Best,\nMhide\nWeb Developer\n\n"
                "If this isn't relevant, just reply 'no' and I won't reach out again."
            ),
            status="draft",
        )
        db.add(msg1)
        db.commit()
        seq_id = seq.id
        msg1_id = msg1.id

        pushed = push_pending_drafts_to_telegram(
            db, settings=cfg, transport=mock_tg
        )
        assert pushed == 1
        # Second call without force_resend does NOT duplicate-spam the same draft
        assert push_pending_drafts_to_telegram(db, settings=cfg, transport=mock_tg) == 0
        sent_payload = tg_calls[0][1]
        assert "Bright Harbour Dental" in sent_payload["text"]
        cb_buttons = [
            btn["callback_data"]
            for row in sent_payload["reply_markup"]["inline_keyboard"]
            for btn in row
        ]
        assert f"approve:{seq_id}" in cb_buttons
        assert f"edit:{seq_id}:1" in cb_buttons
        assert f"sendnow:{seq_id}" in cb_buttons

        # 3. Unauthorized chat ID cannot approve or edit
        unauth = asyncio.run(
            process_telegram_update(
                db,
                {
                    "callback_query": {
                        "id": "cb-bad",
                        "data": f"approve:{seq_id}",
                        "message": {"message_id": 501, "chat": {"id": 111111}},
                    }
                },
                settings=cfg,
                transport=mock_tg,
            )
        )
        assert unauth["ok"] is False

        # 4. Authorized 'Edit Draft' callback + text reply updates subject & body while preserving opt-out!
        edit_cb = asyncio.run(
            process_telegram_update(
                db,
                {
                    "callback_query": {
                        "id": "cb-edit",
                        "data": f"edit:{seq_id}:1",
                        "message": {"message_id": 501, "chat": {"id": 99887766}},
                    }
                },
                settings=cfg,
                transport=mock_tg,
            )
        )
        assert edit_cb["action"] == "edit_prompted"

        edit_reply = asyncio.run(
            process_telegram_update(
                db,
                {
                    "message": {
                        "chat": {"id": 99887766},
                        "text": (
                            "Subject: quick note on brightharbourdental.com\n\n"
                            "Hi team,\n\n"
                            "Saw brightharbourdental.com loads without HTTPS in Chrome right now. "
                            "I'm a web developer and build fast, mobile-ready clinic sites in 5–7 days for a flat quote.\n\n"
                            "Open to a quick 1-page outline?\n\nBest,\nMhide"
                        ),
                    }
                },
                settings=cfg,
                transport=mock_tg,
            )
        )
        assert edit_reply["action"] == "edited"
        assert edit_reply["lint_passed"] is True
        db.refresh(msg1)
        assert msg1.subject == "quick note on brightharbourdental.com"
        assert "reply 'no'" in msg1.body.lower()

        # 5. Authorized 'Approve' callback moves sequence to 'approved'
        app_cb = asyncio.run(
            process_telegram_update(
                db,
                {
                    "callback_query": {
                        "id": "cb-ok",
                        "data": f"approve:{seq_id}",
                        "message": {"message_id": 501, "chat": {"id": 99887766}},
                    }
                },
                settings=cfg,
                transport=mock_tg,
            )
        )
        assert app_cb["action"] == "approved"
        db.refresh(seq)
        assert seq.state == "approved"

    # 6. Verify /telegram/webhook/{secret} enforces HMAC secret even while DASHBOARD_PASSWORD is active
    app = create_app()

    def _override_db():
        with SessionCls() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    valid_secret = compute_telegram_webhook_secret("123456:TEST_HUD_TOKEN")
    with TestClient(app) as client:
        assert client.post("/telegram/webhook/wrong-secret", json={}).status_code == 403
        ok_wh = client.post(f"/telegram/webhook/{valid_secret}", json={"update_id": 1})
        assert ok_wh.status_code == 200

