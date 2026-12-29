"""Google Places API (New) & review-signal enrichment + revenue-signal scoring."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Campaign, Lead, WebsiteAudit
from app.services.normalization import (
    extract_root_domain,
    normalize_business_name,
    normalize_phone,
    split_website_and_social,
)
from app.services.scanner import (
    CORPORATE_CHAIN_DOMAINS,
    is_domain_country_compatible,
)

logger = logging.getLogger(__name__)

PLACES_TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
PLACES_FIELD_MASK = (
    "places.id,places.displayName,places.rating,places.userRatingCount,"
    "places.googleMapsUri,places.websiteUri,places.nationalPhoneNumber"
)

_RATING_SNIPPET_PATTERNS = (
    # e.g. "4.8 (142)" or "4.9 ★ (85 reviews)" or "4.8/5 (64)"
    re.compile(r"\b([3-5]\.\d)\s*(?:/\s*5)?\s*(?:★|stars?|out of 5)?\s*\(\s*([\d,]{1,6})\s*(?:reviews?|ratings?|votes?)?\s*\)", re.I),
    # e.g. "Rating: 4.8 · 120 reviews" or "Rated 4.7 out of 5 based on 64 reviews" or "TrustScore 4.8 | 190 reviews"
    re.compile(r"\b(?:rating\s*:?\s*|trustscore\s+)?([3-5]\.\d)\s*(?:/\s*5|★|stars?|out of 5)?\s*(?:[·|\-–—]|based on|from)?\s*([\d,]{1,6})\s*(?:google\s+|client\s+|customer\s+)?(?:reviews?|ratings?|votes?)\b", re.I),
)


def extract_rating_from_text(text: str) -> tuple[float | None, int | None]:
    """Parse (rating, review_count) from search snippets when Places API key is absent."""
    if not text:
        return None, None
    cleaned = text.replace("\u200e", "").replace("\u200f", "")
    for pat in _RATING_SNIPPET_PATTERNS:
        m = pat.search(cleaned)
        if not m:
            continue
        try:
            rating = float(m.group(1))
            count = int(m.group(2).replace(",", ""))
        except ValueError:
            continue
        if 1.0 <= rating <= 5.0 and count >= 1:
            return round(rating, 1), count
    return None, None


_REVIEW_PAIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Customers mention trouble booking online", re.compile(r"\b(?:couldn'?t|hard to|can'?t|unable to|difficult to)\s+(?:book|schedule|make an appointment)\b", re.I)),
    ("Customers mention website issues or broken links", re.compile(r"\bwebsite\s+(?:doesn'?t work|is down|is broken|won'?t load|is outdated|needs work|error|404)\b", re.I)),
    ("Customers mention missing prices or service info online", re.compile(r"\b(?:no prices|couldn'?t find prices|pricing not listed|no menu online|no website)\b", re.I)),
    ("Customers mention trouble reaching or contacting them", re.compile(r"\b(?:hard to reach|couldn'?t get through|never answered|no online form|no way to contact)\b", re.I)),
)


def extract_review_pain_signals(text: str) -> list[str]:
    """Detect genuine customer complaints about booking, website usability, or missing info."""
    if not text:
        return []
    hits: list[str] = []
    for label, pattern in _REVIEW_PAIN_PATTERNS:
        if pattern.search(text) and label not in hits:
            hits.append(label)
    return hits


@dataclass
class PlaceSignal:
    """Rating and metadata discovered for a local business."""

    rating: float | None = None
    review_count: int | None = None
    place_id: str | None = None
    maps_url: str | None = None
    website_url: str | None = None
    phone: str | None = None
    social_url: str | None = None
    pain_signals: list[str] | None = None
    source: str = "google_places"


@dataclass
class PlacesEnrichSummary:
    """Aggregate metrics returned after enriching a campaign with review signals."""

    campaign_id: int
    processed: int = 0
    enriched: int = 0
    boosted: int = 0
    websites_backfilled: int = 0
    source_used: str = "none"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _name_tokens(name: str) -> set[str]:
    norm = normalize_business_name(name)
    stop = {
        "the", "and", "of", "in", "at", "for", "inc", "llc", "ltd", "pc",
        "clinic", "studio", "center", "centre", "group", "salon", "spa",
    }
    return {t for t in norm.split() if len(t) >= 3 and t not in stop}


def _place_name_matches(lead_name: str, place_name: str) -> bool:
    a = normalize_business_name(lead_name)
    b = normalize_business_name(place_name)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    ta = _name_tokens(lead_name)
    tb = _name_tokens(place_name)
    if not ta or not tb:
        return False
    overlap = len(ta & tb)
    return overlap >= 2 or (overlap == 1 and min(len(ta), len(tb)) == 1)


async def lookup_google_place(
    business_name: str,
    city: str,
    country_code: str,
    *,
    api_key: str,
    timeout_seconds: float = 12.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PlaceSignal | None:
    """Query Google Places API (New) Text Search for rating, review count, and Maps URL."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None
    query = f"{business_name} {city} {country_code}".strip()
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": clean_key,
        "X-Goog-FieldMask": PLACES_FIELD_MASK,
    }
    payload = {"textQuery": query, "maxResultCount": 3}
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            resp = await client.post(PLACES_TEXT_SEARCH_URL, headers=headers, json=payload)
            if resp.status_code != 200:
                logger.info("Google Places API returned HTTP %s for '%s'", resp.status_code, query)
                return None
            data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("Google Places lookup failed for '%s': %s", query, exc)
        return None

    places = data.get("places") or []
    for place in places:
        disp = (place.get("displayName") or {}).get("text") or ""
        if not _place_name_matches(business_name, disp):
            continue
        rating = place.get("rating")
        count = place.get("userRatingCount")
        return PlaceSignal(
            rating=round(float(rating), 1) if isinstance(rating, (int, float)) else None,
            review_count=int(count) if isinstance(count, (int, float)) else None,
            place_id=str(place.get("id") or "") or None,
            maps_url=str(place.get("googleMapsUri") or "") or None,
            website_url=str(place.get("websiteUri") or "") or None,
            phone=str(place.get("nationalPhoneNumber") or "") or None,
            source="google_places",
        )
    return None


async def test_google_places_key(
    api_key: str,
    *,
    timeout_seconds: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Verify a Google Places API (New) key with a single lightweight search."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return {"ok": False, "error": "Google Places API key is empty."}
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": clean_key,
        "X-Goog-FieldMask": "places.displayName,places.rating,places.userRatingCount",
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            resp = await client.post(
                PLACES_TEXT_SEARCH_URL,
                headers=headers,
                json={"textQuery": "coffee shop Austin TX", "maxResultCount": 1},
            )
            if resp.status_code != 200:
                return {"ok": False, "error": f"HTTP {resp.status_code}: {resp.text[:220]}"}
            data = resp.json()
            count = len(data.get("places") or [])
            return {"ok": True, "sample_results": count, "error": None}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:220]}


async def lookup_rating_via_brave(
    business_name: str,
    city: str,
    *,
    api_key: str,
    timeout_seconds: float = 10.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PlaceSignal | None:
    """Zero-extra-key fallback: extract rating & review count from Brave Search snippets."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        return None
    headers = {
        "Accept": "application/json",
        "X-Subscription-Token": clean_key,
    }
    params = {"q": f'"{business_name}" {city} reviews', "count": 5}
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            resp = await client.get(
                "https://api.search.brave.com/res/v1/web/search",
                headers=headers,
                params=params,
            )
            if resp.status_code != 200:
                return None
            data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None

    results = ((data.get("web") or {}).get("results")) or []
    found_rating: float | None = None
    found_count: int | None = None
    found_social: str | None = None
    pain_signals: list[str] = []

    for item in results:
        url = str(item.get("url") or "").strip()
        snippet = " ".join(
            str(item.get(k) or "") for k in ("title", "description")
        )
        if found_rating is None:
            rating, count = extract_rating_from_text(snippet)
            if rating is not None and count is not None:
                found_rating, found_count = rating, count
        if found_social is None and any(d in url.lower() for d in ("instagram.com/", "facebook.com/")):
            found_social = url
        for hit in extract_review_pain_signals(snippet):
            if hit not in pain_signals:
                pain_signals.append(hit)

    if found_rating is not None or pain_signals or found_social:
        return PlaceSignal(
            rating=found_rating,
            review_count=found_count,
            social_url=found_social,
            pain_signals=pain_signals or None,
            source="brave_snippets",
        )
    return None


_APP_OPPORTUNITY_NICHE_HINTS: tuple[str, ...] = (
    "dent",
    "clinic",
    "physio",
    "med_spa",
    "medspa",
    "salon",
    "spa",
    "barber",
    "gym",
    "fitness",
    "pilates",
    "hotel",
    "restaurant",
    "real_estate",
)


def _is_app_ready_niche(lead: Lead) -> bool:
    blob = f"{lead.niche_key or ''} {lead.business_name or ''}".lower()
    return any(k in blob for k in _APP_OPPORTUNITY_NICHE_HINTS)


def compute_review_boost(rating: float | None, review_count: int | None) -> tuple[int, str | None]:
    """Calculate revenue-signal score boost for proven high-review local businesses."""
    if rating is None or review_count is None:
        return 0, None
    if rating >= 4.0 and review_count >= 100:
        return 15, f"Proven high-volume business: {rating:.1f}★ across {review_count:,} reviews"
    if rating >= 4.0 and review_count >= 25:
        return 10, f"Established local reputation: {rating:.1f}★ ({review_count:,} reviews)"
    if rating >= 4.0 and review_count >= 10:
        return 5, f"Active local reviews: {rating:.1f}★ ({review_count:,} reviews)"
    return 0, None


async def lookup_rating_via_search_adapter(
    business_name: str,
    city: str,
    *,
    adapter: Any | None = None,
) -> PlaceSignal | None:
    """Multi-engine snippet rating & pain-signal lookup via Yep / Brave / DDGS."""
    from app.adapters.search_api import SearchAPIAdapter

    active = adapter or SearchAPIAdapter()
    if not active.is_configured:
        return None
    try:
        results = await active._search_raw(f'"{business_name}" {city} reviews', count=6)
    except Exception:
        return None

    found_rating: float | None = None
    found_count: int | None = None
    found_social: str | None = None
    pain_signals: list[str] = []

    for item in results:
        url = str(item.get("url") or "").strip()
        snippet = " ".join(str(item.get(k) or "") for k in ("title", "snippet"))
        if found_rating is None:
            rating, count = extract_rating_from_text(snippet)
            if rating is not None and count is not None:
                found_rating, found_count = rating, count
        if found_social is None and any(d in url.lower() for d in ("instagram.com/", "facebook.com/")):
            found_social = url
        for hit in extract_review_pain_signals(snippet):
            if hit not in pain_signals:
                pain_signals.append(hit)

    if found_rating is not None or pain_signals or found_social:
        return PlaceSignal(
            rating=found_rating,
            review_count=found_count,
            social_url=found_social,
            pain_signals=pain_signals or None,
            source=f"search_{active.provider}_snippets",
        )
    return None


async def enrich_lead_reviews(
    db: Session,
    lead: Lead,
    *,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[bool, bool, bool]:
    """Enrich a single lead with Google rating/reviews and apply revenue-signal score boost.

    Returns (enriched, boosted, website_backfilled).
    """
    cfg = settings or get_settings()
    signal: PlaceSignal | None = None

    if cfg.google_places_api_key.strip():
        signal = await lookup_google_place(
            lead.business_name,
            lead.city,
            lead.country_code,
            api_key=cfg.google_places_api_key,
            transport=transport,
        )
    elif transport is not None or settings is not None or cfg.app_env == "test":
        if cfg.search_api_provider == "brave" and cfg.search_api_key.strip():
            signal = await lookup_rating_via_brave(
                lead.business_name,
                lead.city,
                api_key=cfg.search_api_key,
                transport=transport,
            )
    else:
        signal = await lookup_rating_via_search_adapter(
            lead.business_name,
            lead.city,
        )

    if signal is None:
        return False, False, False

    meta = dict(lead.metadata_json or {})
    if signal.rating is not None:
        meta["google_rating"] = signal.rating
    if signal.review_count is not None:
        meta["google_review_count"] = signal.review_count
    if signal.place_id:
        meta["google_place_id"] = signal.place_id
    if signal.maps_url:
        meta["google_maps_url"] = signal.maps_url
    if signal.pain_signals:
        meta["review_pain_signals"] = signal.pain_signals
    meta["rating_source"] = signal.source
    lead.metadata_json = meta

    if signal.social_url and not lead.social_url:
        lead.social_url = signal.social_url

    website_backfilled = False
    if signal.website_url and not lead.website_url:
        site, root, social = split_website_and_social(signal.website_url)
        if (
            site
            and root
            and root not in CORPORATE_CHAIN_DOMAINS
            and is_domain_country_compatible(root, lead.country_code)
        ):
            lead.website_url = site
            lead.root_domain = root
            website_backfilled = True
            if transport is None:
                try:
                    from app.services.scanner import audit_lead_website, persist_lead_audit

                    audit_res = await audit_lead_website(lead, use_pagespeed=False)
                    if audit_res.website_status == "IDENTITY_MISMATCH":
                        lead.website_url = None
                        lead.root_domain = None
                        website_backfilled = False
                    else:
                        persist_lead_audit(db, lead, audit_res)
                except Exception as exc:
                    logger.debug("Re-audit after Places website backfill skipped for lead %s: %s", lead.id, exc)
        elif social and not lead.social_url:
            lead.social_url = social

    if signal.phone and not lead.phone:
        lead.phone = signal.phone.strip()
        lead.normalized_phone = normalize_phone(lead.phone)

    boost, reason = compute_review_boost(signal.rating, signal.review_count)
    audit = db.execute(
        select(WebsiteAudit).where(WebsiteAudit.lead_id == lead.id)
    ).scalar_one_or_none()
    ws = (audit.website_status if audit else meta.get("website_status")) or ""
    is_broken_or_ssl = bool(
        ws in ("CONFIRMED_OFFLINE", "SSL_OR_TLS_ERROR", "DNS_FAILURE")
        or (audit and (audit.is_parked_or_dead or audit.ssl_valid is False))
        or (lead.website_url and ".business.site" in lead.website_url.lower())
    )

    boosted = False
    # 1. Urgent Broken / SSL-Dead Site Sniper: 4.0★+ real business with dead/SSL-broken site jumps to 92+ HOT!
    if is_broken_or_ssl and ((signal.rating or 0) >= 4.0 or signal.pain_signals) and not meta.get("urgent_sniper_boost"):
        new_score = min(100, max(int(lead.need_score or 0) + max(boost, 12), 92))
        lead.need_score = new_score
        lead.need_bucket = "hot"
        if lead.status in ("new", "warm", "skipped"):
            lead.status = "qualified"
        meta["urgent_sniper_target"] = True
        meta["urgent_sniper_boost"] = True
        if audit is not None:
            reasons = list(audit.reasons_json or [])
            if reason and not any("reviews" in r.lower() for r in reasons):
                reasons.append(reason)
            audit.reasons_json = reasons
            audit.need_score = new_score
        lead.metadata_json = meta
        boosted = True
    # 2. Verified Customer Review Pain Boost (booking trouble / broken website mentioned by customers)
    elif signal.pain_signals and not meta.get("pain_boost_applied"):
        new_score = min(100, max(int(lead.need_score or 0) + max(boost, 10), 78))
        lead.need_score = new_score
        lead.need_bucket = "hot"
        if lead.status in ("new", "warm", "skipped"):
            lead.status = "qualified"
        if audit is not None:
            reasons = list(audit.reasons_json or [])
            for p in signal.pain_signals[:2]:
                if p not in reasons:
                    reasons.append(p)
            if reason and not any("reviews" in r.lower() for r in reasons):
                reasons.append(reason)
            audit.reasons_json = reasons
            audit.need_score = new_score
        meta["pain_boost_applied"] = True
        lead.metadata_json = meta
        boosted = True
    # 3. Standard Revenue-Signal Boost on leads with existing website/presence need
    elif boost > 0 and reason and (lead.need_score or 0) >= 45 and not meta.get("review_boost_applied"):
        new_score = min(100, int(lead.need_score or 0) + boost)
        lead.need_score = new_score
        lead.need_bucket = "hot" if new_score >= 75 else "warm"
        if lead.need_bucket == "hot" and lead.status == "warm":
            lead.status = "qualified"

        if audit is not None:
            reasons = list(audit.reasons_json or [])
            if not any("reviews" in r.lower() for r in reasons):
                reasons.append(reason)
                audit.reasons_json = reasons
            audit.need_score = new_score

        meta["review_boost_applied"] = True
        lead.metadata_json = meta
        boosted = True
    # 4. Lane B Mobile App Opportunity Promotion: 4.0★+ (12+ reviews) repeat-client business with an already-solid website!
    elif (
        lead.website_url
        and (lead.need_score or 0) < 45
        and (signal.rating or 0) >= 4.0
        and (signal.review_count or 0) >= 12
        and _is_app_ready_niche(lead)
        and lead.identity_status not in ("REJECTED", "IDENTITY_MISMATCH")
        and not meta.get("mobile_app_opportunity")
    ):
        app_reason = (
            f"mobile_app_opportunity: Proven {signal.rating:.1f}★ business ({signal.review_count:,} reviews) "
            f"with an active website — strong candidate for a branded mobile booking & client app"
        )
        new_score = max(int(lead.need_score or 0), 68)
        lead.need_score = new_score
        lead.need_bucket = "warm"
        lead.opportunity_type = "MOBILE_APP_OPPORTUNITY"
        if lead.status in ("new", "skipped"):
            lead.status = "warm"
        if audit is not None:
            reasons = list(audit.reasons_json or [])
            reasons.append(app_reason)
            audit.reasons_json = reasons
            audit.need_score = new_score
            audit.opportunity_type = "MOBILE_APP_OPPORTUNITY"
        meta["mobile_app_opportunity"] = True
        meta["review_boost_applied"] = True
        lead.metadata_json = meta
        boosted = True

    return True, boosted, website_backfilled


async def run_campaign_places_enrichment(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 25,
    settings: Settings | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    progress_cb: Any | None = None,
) -> PlacesEnrichSummary:
    """Enrich qualified/warm leads in a campaign with Google ratings & review counts."""
    cfg = settings or get_settings()
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")

    if cfg.google_places_api_key.strip():
        source_used = "google_places"
    elif transport is not None or settings is not None or cfg.app_env == "test":
        source_used = (
            "brave_snippets"
            if cfg.search_api_provider == "brave" and cfg.search_api_key.strip()
            else "none"
        )
    else:
        from app.adapters.search_api import SearchAPIAdapter

        live_search = SearchAPIAdapter()
        source_used = f"search_{live_search.provider}_snippets" if live_search.is_configured else "none"
    summary = PlacesEnrichSummary(campaign_id=campaign_id, source_used=source_used)
    if source_used == "none":
        return summary

    leads = (
        db.execute(
            select(Lead)
            .where(
                Lead.campaign_id == campaign_id,
                Lead.status.in_(("qualified", "warm", "no_email", "queued", "skipped")),
                Lead.qualification_label != "REJECTED",
            )
            .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
            .limit(limit * 2)
        )
        .scalars()
        .all()
    )
    unrated = [
        l for l in leads if not (l.metadata_json or {}).get("google_rating")
    ][:limit]
    db.commit()

    total = len(unrated)
    for idx, lead in enumerate(unrated, start=1):
        if progress_cb is not None:
            progress_cb(idx, total, lead.business_name)
        enriched, boosted, site_filled = await enrich_lead_reviews(
            db, lead, settings=cfg, transport=transport
        )
        db.commit()
        summary.processed += 1
        if enriched:
            summary.enriched += 1
        if boosted:
            summary.boosted += 1
        if site_filled:
            summary.websites_backfilled += 1

    db.commit()
    return summary
