"""Tests for Worldwide New-Company Radar, Web3 Builder Radar, Linktree/Ad-Leakage Brand Radar,
Indie MVP Radar, High-Ticket Niches, and New-Launch / Bio-Hub Copywriting.
"""

from __future__ import annotations

import asyncio

import httpx
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import db as app_db
from app.db import create_db_engine, init_db
from app.main import create_app
from app.models import Lead
from app.presets import NICHES, INTERNATIONAL_CITIES
from app.services.buyer_radar import (
    RADAR_SETTING_KEY,
    build_expansion_radar_pitch,
    is_valid_expansion_radar_item,
    list_radar_opportunities,
)
from app.services.new_company_radar import (
    evaluate_standalone_website_from_results,
    infer_service_niche,
    is_shell_or_holding_company,
    scan_worldwide_new_companies,
    strip_legal_suffix,
)
from app.services.outreach_composer import compose_multichannel_outreach
from app.services.scheduler import set_runtime_setting


def test_shell_company_blocker_and_legal_suffix_cleanup() -> None:
    assert is_shell_or_holding_company("Apex Capital Holdings Ltd") is True
    assert is_shell_or_holding_company("15492031 Limited") is True
    assert is_shell_or_holding_company("Beteiligungs Verwaltungs GmbH") is True
    assert is_shell_or_holding_company("SCI Patrimoine Invest") is True

    assert is_shell_or_holding_company("VELVET BROW STUDIO LIMITED") is False
    assert strip_legal_suffix("VELVET BROW STUDIO LIMITED") == "Velvet Brow Studio"
    assert strip_legal_suffix("Maison Éclat Beauté SAS") == "Maison Éclat Beauté"
    assert infer_service_niche("Apex Ceramic Auto Detailing LLC") == "auto_detailing"
    assert infer_service_niche("Lumière Wedding & Catering SARL") == "wedding_events"


def test_website_verification_never_mislabels_company_with_existing_domain() -> None:
    # Has real standalone website -> detected, must NOT be labeled no-website!
    site, soc = evaluate_standalone_website_from_results(
        "Velvet Brow Studio",
        [
            {"url": "https://find-and-update.company-information.service.gov.uk/company/123", "title": "VELVET BROW STUDIO LTD"},
            {"url": "https://www.velvetbrowstudio.co.uk/treatments", "title": "Velvet Brow Studio — London"},
        ],
    )
    assert site == "https://velvetbrowstudio.co.uk"

    # Only registry + Linktree/Instagram -> no standalone website, captures social_url!
    site2, soc2 = evaluate_standalone_website_from_results(
        "Maison Aura Pilates",
        [
            {"url": "https://annuaire-entreprises.data.gouv.fr/entreprise/999", "title": "MAISON AURA PILATES"},
            {"url": "https://linktr.ee/maisonaurapilates", "title": "Maison Aura Pilates | Book Classes"},
        ],
    )
    assert site2 is None
    assert soc2 == "https://linktr.ee/maisonaurapilates"


def test_worldwide_new_company_scan_imports_verified_no_website_leads(tmp_path) -> None:
    engine = create_db_engine(f"sqlite:///{tmp_path / 'nc.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def mock_handler(request: httpx.Request) -> httpx.Response:
        u = str(request.url)
        if "recherche-entreprises.api.gouv.fr" in u:
            if "salon+coiffure" in u or "salon%20coiffure" in u:
                return httpx.Response(200, json={
                    "results": [
                        {
                            "nom_complet": "ATELIER LUMIERE COIFFURE SAS",
                            "date_creation": "2026-10-15",
                            "siren": "912345678",
                            "libelle_activite_principale": "Coiffure et soins de beauté",
                            "siege": {"libelle_commune": "PARIS"},
                            "dirigeants": [{"prenoms": "Camille", "nom": "Laurent"}],
                        },
                        {
                            "nom_complet": "LUMIERE CAPITAL HOLDINGS SAS",
                            "date_creation": "2026-10-20",
                            "siren": "999999999",
                            "libelle_activite_principale": "Activités des sociétés holding",
                            "siege": {"libelle_commune": "PARIS"},
                        },
                    ]
                })
            return httpx.Response(200, json={"results": []})
        if "data.brreg.no" in u:
            return httpx.Response(200, json={
                "_embedded": {
                    "enheter": [
                        {
                            "navn": "NORDIC AUTO DETAILING AS",
                            "organisasjonsnummer": "987654321",
                            "stiftelsesdato": "2026-09-18",
                            "hjemmeside": "",
                            "naeringskode1": {"beskrivelse": "Bilpleie og detailing"},
                            "forretningsadresse": {"poststed": "OSLO"},
                        },
                        {
                            "navn": "ALREADY ONLINE SALON AS",
                            "organisasjonsnummer": "987654322",
                            "stiftelsesdato": "2026-09-20",
                            "hjemmeside": "www.alreadyonline.no",
                            "naeringskode1": {"beskrivelse": "Frisør"},
                            "forretningsadresse": {"poststed": "OSLO"},
                        },
                    ]
                }
            })
        return httpx.Response(200, json={})

    async def fake_search(query: str):
        # Simulate search verification: neither Atelier Lumiere nor Nordic Auto Detailing has a standalone website yet
        if "Atelier Lumiere" in query:
            return [{"url": "https://instagram.com/atelierlumiereparis", "title": "Atelier Lumiere Coiffure Paris"}]
        return []

    transport = httpx.MockTransport(mock_handler)
    with SessionCls() as db:
        res = asyncio.run(
            scan_worldwide_new_companies(
                db,
                search_fn=fake_search,
                verify_websites=True,
                import_to_leads=True,
                transport=transport,
            )
        )
        assert res["verified_no_website"] == 2
        assert res["imported_leads"] == 2
        countries = {e["country_code"] for e in res["radar_entries"]}
        assert {"FR", "NO"} <= countries
        fr_entry = next(e for e in res["radar_entries"] if e["country_code"] == "FR")
        assert fr_entry["founder_name"] == "Camille Laurent"
        assert "Camille" in fr_entry["suggested_pitch"]

        # Verify outreach composer generates natural new-launch copy (no robotic SEO jargon)
        lead_fr = db.query(Lead).filter(Lead.country_code == "FR").first()
        assert lead_fr is not None
        assert lead_fr.metadata_json["newly_registered"] is True
        # Test English new-launch copy on an English newly-registered lead
        uk_new = Lead(
            id=501,
            campaign_id=lead_fr.campaign_id,
            business_name=" Mayfair Ceramic Detailing",
            normalized_name="mayfair ceramic detailing",
            niche_key="auto_detailing",
            city="London",
            country_code="GB",
            timezone="Europe/London",
            website_url=None,
            source="new_company_registry",
            source_ref="GB:mayfair",
            metadata_json={"newly_registered": True, "incorporation_date": "2026-10-12", "website_double_checked": True},
        )
        out = compose_multichannel_outreach(uk_new)
        assert out["strategy"] == "ONLINE_PRESENCE"
        assert "newly registered" in out["primary_opportunity"]["title"].lower()
        assert out["quality_score"] >= 80


def test_web3_linktree_and_indie_mvp_radar_streams_and_filtering(tmp_path) -> None:
    # Web3 builder stream: accepts hackathon builders, blocks token/airdrop scams
    assert is_valid_expansion_radar_item(
        "web3_builder",
        "https://ethglobal.com/showcase/paystream-onchain-x91",
        "PayStream — ETHGlobal Winner: Onchain Payroll Protocol",
        "Finalist project building smart contract streaming payroll; docs on Notion & Discord.",
    ) is True
    assert is_valid_expansion_radar_item(
        "web3_builder",
        "https://linktr.ee/moonpepe100x",
        "MoonPepe 100x Presale Live — Free Airdrop",
        "Claim now on pump.fun giveaway!",
    ) is False

    # Linktree brand stream: accepts real high-ticket service brands, blocks OnlyFans/gamer links
    assert is_valid_expansion_radar_item(
        "linktree_brand",
        "https://linktr.ee/glowmedspadubai",
        "Glow Med Spa Dubai | Book Appointment & Price List",
        "Book treatments via WhatsApp, view bridal skincare packages.",
    ) is True
    assert is_valid_expansion_radar_item(
        "linktree_brand",
        "https://linktr.ee/streamer99",
        "Streamer99 | Twitch & OnlyFans",
        "My gamer merch and patreon links.",
    ) is False

    # Indie MVP stream
    assert is_valid_expansion_radar_item(
        "indie_mvp",
        "https://news.ycombinator.com/item?id=42999111",
        "Show HN: ClausePilot – Contract review MVP (looking for feedback)",
        "Just launched our beta waitlist, iOS app coming soon.",
    ) is True

    cat_w3, ch_w3, _, _, pitch_w3 = build_expansion_radar_pitch(
        "web3_builder", "PayStream Protocol", "ETHGlobal finalist onchain payroll"
    )
    assert cat_w3 == "WEB3"
    assert "Telegram" in ch_w3
    assert "Mhide" in pitch_w3

    # Verify /radar/opportunities?signal_type= filter & new presets
    assert {"auto_detailing", "wedding_events", "photography_studio"} <= set(NICHES.keys())
    assert len(INTERNATIONAL_CITIES) >= 75

    engine = create_db_engine(f"sqlite:///{tmp_path / 'rad_exp.db'}")
    init_db(engine)
    SessionCls = sessionmaker(bind=engine, expire_on_commit=False)

    def _ov():
        with SessionCls() as s:
            yield s

    app = create_app()
    app.dependency_overrides[app_db.get_db] = _ov
    client = TestClient(app)

    with SessionCls() as db:
        set_runtime_setting(db, RADAR_SETTING_KEY, [
            {
                "id": "w3_1",
                "title": "PayStream — ETHGlobal Winner",
                "url": "https://ethglobal.com/showcase/paystream",
                "source": "ETHGlobal",
                "snippet": "Onchain protocol finalist",
                "budget_hint": None,
                "matched_project_name": "Fam Designs",
                "matched_project_url": "https://famdesignsllc.com/",
                "suggested_pitch": pitch_w3,
                "discovered_at": "2026-12-31T14:00:00Z",
                "category": "WEB3",
                "signal_type": "web3_builder",
                "country_code": "GLOBAL",
                "preferred_channel": ch_w3,
                "status": "new",
            },
            {
                "id": "nc_1",
                "title": "Atelier Lumiere (Paris, FR)",
                "url": "https://annuaire-entreprises.data.gouv.fr/entreprise/912345678",
                "source": "France SIRENE (FR)",
                "snippet": "Incorporated 2026-10-15 · Verified no website",
                "budget_hint": None,
                "matched_project_name": "Olaverve",
                "matched_project_url": "https://olaverve.co.za/",
                "suggested_pitch": "Hi Camille...",
                "discovered_at": "2026-12-31T14:00:00Z",
                "category": "NEW COMPANY",
                "signal_type": "new_company",
                "country_code": "FR",
                "preferred_channel": "Founder LinkedIn / Direct",
                "founder_name": "Camille Laurent",
                "status": "new",
            },
        ])
        db.commit()
        assert len(list_radar_opportunities(db)) == 2

    r_w3 = client.get("/radar/opportunities?signal_type=web3_builder")
    assert r_w3.status_code == 200
    assert len(r_w3.json()) == 1
    assert r_w3.json()[0]["category"] == "WEB3"

    r_nc = client.get("/radar/opportunities?signal_type=new_company")
    assert r_nc.status_code == 200
    assert len(r_nc.json()) == 1
    assert r_nc.json()[0]["country_code"] == "FR"
