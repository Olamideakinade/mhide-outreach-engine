"""Phase 4: Cached AI Business Intelligence Card (unified dossier stored in Postgres).

Design principles:
  - Single reusable dossier per lead cached in `leads.metadata_json["ai_dossier"]` (Postgres/SQLite).
  - Deterministic `source_hash` invalidates cache automatically whenever lead or audit evidence changes.
  - Strictly separates `confirmed_facts` (from DB/audit) from `ai_recommendations` (service/angle proposals).
  - Never invents facts from missing information — lists uncertainties explicitly.
  - Optional Gemini enrichment pass only when explicitly requested (or configured on miss), never blocking.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Contact, Lead
from app.services.outreach_composer import build_business_dossier

logger = logging.getLogger(__name__)

DOSSIER_SCHEMA_VERSION = "p4-v1"


def compute_dossier_source_hash(lead: Lead) -> str:
    """Compute stable hash over all factual inputs feeding the Business Intelligence Card."""
    audit = lead.audit
    meta = lead.metadata_json or {}
    payload = {
        "v": DOSSIER_SCHEMA_VERSION,
        "name": lead.business_name,
        "city": lead.city,
        "cc": lead.country_code,
        "niche": lead.niche_key,
        "website": lead.website_url,
        "social": lead.social_url,
        "phone": lead.phone,
        "brand_summary": lead.brand_summary,
        "identity_status": lead.identity_status,
        "opportunity_type": lead.opportunity_type,
        "audit_status": audit.website_status if audit else meta.get("website_status"),
        "audit_https": audit.has_https if audit else None,
        "audit_viewport": audit.has_mobile_viewport if audit else None,
        "audit_ps": audit.mobile_pagespeed_score if audit else None,
        "audit_form": audit.has_contact_form if audit else None,
        "audit_booking": audit.has_booking_cta if audit else None,
        "audit_excerpt": (audit.raw_excerpt or "")[:500] if audit else "",
        "audit_lang": audit.detected_language if audit else None,
        "rating": meta.get("google_rating"),
        "reviews": meta.get("google_review_count"),
        "services": meta.get("services_found") or [],
        "booking_platform": meta.get("marketplace_platform"),
        "double_checked": bool(meta.get("website_double_checked")),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _build_opportunities_list(dossier_dict: dict[str, Any], lead: Lead) -> list[dict[str, str]]:
    """Derive typed opportunity items (website / seo / automation / mobile_app) strictly from evidence."""
    opps: list[dict[str, str]] = []
    angle = str(dossier_dict.get("outreach_angle") or "")
    ws = str(dossier_dict.get("website_status") or "").upper()
    bp = dossier_dict.get("booking_platform")
    issues = list(dossier_dict.get("verified_issues") or [])

    if angle == "BOOKING_PLATFORM_INDEPENDENT_SITE" and bp:
        opps.append({
            "type": "website",
            "title": f"Independent branded website alongside {bp}",
            "evidence": f"Currently uses {bp} without a standalone brand website.",
        })
    elif angle == "NO_INDEPENDENT_WEBSITE":
        opps.append({
            "type": "website",
            "title": "Clean mobile-ready business website",
            "evidence": "No independent standalone website confirmed in discovery.",
        })
    elif angle == "MOBILE_APP_OPPORTUNITY":
        opps.append({
            "type": "mobile_app",
            "title": "Lightweight repeat-booking mobile app",
            "evidence": "Strong existing website suited for repeat client rebooking.",
        })
    elif angle == "VERIFIED_WEBSITE_ISSUE" and issues:
        opps.append({
            "type": "website",
            "title": "Targeted website usability & trust fix",
            "evidence": issues[0],
        })
    if any("metadata" in i.lower() or "seo" in i.lower() for i in issues) or angle == "SEO_AND_SERVICE_PAGES":
        opps.append({
            "type": "seo",
            "title": "Service-page clarity & local SEO foundations",
            "evidence": "Incomplete page metadata/headings detected on inspected pages.",
        })
    if lead.audit and lead.audit.has_contact_form is False and lead.audit.has_booking_cta is False and ws == "WORKING":
        opps.append({
            "type": "automation",
            "title": "Direct online enquiry or booking flow",
            "evidence": "No clear contact form or booking CTA detected on the homepage.",
        })
    return opps


def _build_base_intelligence_card(db: Session, lead: Lead) -> dict[str, Any]:
    """Build deterministic evidence-backed Intelligence Card separating facts from recommendations."""
    dossier = build_business_dossier(lead).to_dict()
    contacts = list(lead.contacts or []) if lead.contacts else []
    meta = lead.metadata_json or {}
    source_hash = compute_dossier_source_hash(lead)

    # Evidence sources tracked transparently
    sources_used: list[str] = [lead.source] if lead.source else []
    if lead.audit and lead.audit.final_url:
        sources_used.append("website_audit")
    if lead.social_url:
        sources_used.append("social_profile")
    if meta.get("google_rating") is not None:
        sources_used.append("google_places")
    if contacts:
        sources_used.append("contact_records")

    # Confidence based purely on real signal coverage
    conf = 35
    if lead.identity_status == "VERIFIED":
        conf += 30
    elif lead.identity_status == "LIKELY_MATCH":
        conf += 18
    if lead.audit and lead.audit.website_status in ("WORKING", "WORKING_WITH_REDIRECT", "CONFIRMED_OFFLINE", "DNS_FAILURE", "SSL_OR_TLS_ERROR"):
        conf += 20
    if meta.get("services_found"):
        conf += 8
    if meta.get("google_rating") is not None:
        conf += 7
    conf = max(10, min(98, conf))

    contact_systems: list[str] = []
    if dossier.get("booking_platform"):
        contact_systems.append(str(dossier["booking_platform"]))
    if lead.audit and lead.audit.has_booking_cta:
        contact_systems.append("On-site booking CTA")
    if lead.audit and lead.audit.has_contact_form:
        contact_systems.append("On-site contact form")
    if meta.get("whatsapp_capable"):
        contact_systems.append("Verified WhatsApp")
    if lead.phone:
        contact_systems.append("Published phone")
    if any((c.verification_status or "") == "valid" for c in contacts):
        contact_systems.append("Verified email")

    opportunities = _build_opportunities_list(dossier, lead)
    now_iso = datetime.now(timezone.utc).isoformat()

    return {
        "schema_version": DOSSIER_SCHEMA_VERSION,
        "source_hash": source_hash,
        "generated_at": now_iso,
        "source_mode": "evidence_only",
        "model_used": None,
        "confidence_score": conf,
        "sources_used": list(dict.fromkeys(sources_used)),
        "stale": False,
        # --- CONFIRMED FACTS ---
        "confirmed_facts": {
            "business_name": dossier["business_name"],
            "location": f"{dossier['city']}, {dossier['country_code']}".strip(", "),
            "what_they_do": dossier["what_they_do"],
            "target_customers": dossier["target_customers"],
            "important_services": dossier["services_mentioned"],
            "digital_presence_summary": dossier["digital_presence_summary"],
            "website_status": dossier["website_status"],
            "booking_and_contact_systems": contact_systems,
            "verified_strengths": dossier["verified_strengths"],
            "verified_weaknesses": dossier["verified_issues"],
            "uncertainties_and_missing": dossier["uncertainties"],
            "detected_language": dossier["detected_language"],
            "language_code": dossier["language_code"],
            "language_confidence": dossier["confidence_score"],
            "language_reason": dossier["detection_reason"],
        },
        # --- RECOMMENDATIONS (clearly separated from facts!) ---
        "ai_recommendations": {
            "opportunities": opportunities,
            "recommended_service": dossier["recommended_service"],
            "why_relevant": dossier["angle_reason"],
            "outreach_angle": dossier["outreach_angle"],
            "skip_recommended": dossier["skip_recommended"],
            "skip_reason": dossier["skip_reason"],
        },
    }


async def _try_gemini_enrichment(
    card: dict[str, Any],
    lead: Lead,
    *,
    api_key: str,
    model: str = "gemini-2.5-flash",
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Optional concise Gemini enrichment strictly constrained to confirmed_facts (never invents facts)."""
    import time as _time
    from app.services.ai_reliability import (
        DOSSIER_GEMINI_SCHEMA,
        DossierEnrichmentSchema,
        ai_telemetry,
        check_unsupported_claims,
        extract_gemini_usage,
    )

    if not api_key.strip():
        return card, None
    facts_blob = json.dumps(card["confirmed_facts"], ensure_ascii=False)
    prompt = (
        "You are an honest B2B web-development analyst. Using ONLY the confirmed facts JSON below, "
        "return strict JSON with keys: {\"what_they_do_summary\": string, \"target_customers_refined\": string, "
        "\"why_service_is_relevant\": string, \"additional_uncertainty\": string or null}. "
        "NEVER invent services, defects, rankings, revenue, or missing features.\n\n"
        f"CONFIRMED FACTS:\n{facts_blob}\n\n"
        f"RECOMMENDED SERVICE: {card['ai_recommendations']['recommended_service']}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
            "responseMimeType": "application/json",
            "responseSchema": DOSSIER_GEMINI_SCHEMA,
            "maxOutputTokens": 400,
        },
    }
    t0 = _time.monotonic()
    in_tok = 0
    out_tok = 0
    val_failed = False
    halluc_flagged = False
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
            resp = await client.post(url, headers={"x-goog-api-key": api_key}, json=payload)
            resp.raise_for_status()
            data = resp.json()
            in_tok, out_tok = extract_gemini_usage(data)
            parts = data["candidates"][0]["content"]["parts"]
            raw = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            try:
                parsed = DossierEnrichmentSchema.model_validate(json.loads(raw))
            except Exception as v_exc:
                val_failed = True
                raise ValueError(f"Dossier schema validation failed: {v_exc}") from v_exc

            ws_status = str(card["confirmed_facts"].get("website_status") or "")
            combined = f"{parsed.what_they_do_summary} {parsed.target_customers_refined} {parsed.why_service_is_relevant}"
            unsupported = check_unsupported_claims(combined, website_status=ws_status)
            if unsupported:
                halluc_flagged = True
                raise ValueError(f"Unsupported AI claim rejected: {'; '.join(unsupported)}")

            recs = dict(card["ai_recommendations"])
            recs["why_relevant"] = parsed.why_service_is_relevant
            recs["business_summary"] = parsed.what_they_do_summary
            recs["target_customers_refined"] = parsed.target_customers_refined
            card["ai_recommendations"] = recs
            card["source_mode"] = "gemini_enriched"
            card["model_used"] = model
            ai_telemetry.record(
                operation="dossier_enrichment",
                model=model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                latency_ms=(_time.monotonic() - t0) * 1000.0,
                success=True,
            )
            return card, model
    except Exception as exc:
        ai_telemetry.record(
            operation="dossier_enrichment",
            model=model,
            input_tokens=in_tok,
            output_tokens=out_tok,
            latency_ms=(_time.monotonic() - t0) * 1000.0,
            success=False,
            validation_failed=val_failed,
            hallucination_flagged=halluc_flagged,
            used_fallback=True,
            error_category="hallucination" if halluc_flagged else ("validation" if val_failed else "api_error"),
        )
        logger.info("Optional Gemini dossier enrichment skipped for lead %s: %s", lead.id, str(exc)[:180])
        return card, None


def get_cached_intelligence_card(
    db: Session,
    lead: Lead,
) -> tuple[dict[str, Any], bool]:
    """Return (intelligence_card, cache_hit). Automatically rebuilds & caches if missing or stale."""
    meta = dict(lead.metadata_json or {})
    cached = meta.get("ai_dossier")
    current_hash = compute_dossier_source_hash(lead)

    from app.services.ai_reliability import ai_telemetry

    if (
        isinstance(cached, dict)
        and cached.get("schema_version") == DOSSIER_SCHEMA_VERSION
        and cached.get("source_hash") == current_hash
        and not cached.get("stale")
    ):
        ai_telemetry.record_cache("dossier", hit=True)
        return cached, True

    ai_telemetry.record_cache("dossier", hit=False)
    card = _build_base_intelligence_card(db, lead)
    meta["ai_dossier"] = card
    lead.metadata_json = meta
    db.commit()
    return card, False


async def refresh_intelligence_card(
    db: Session,
    lead: Lead,
    *,
    use_gemini: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Force rebuild & persist the Business Intelligence Card (with optional Gemini enrichment)."""
    card = _build_base_intelligence_card(db, lead)
    cfg = get_settings()
    if use_gemini and cfg.gemini_api_key.strip() and cfg.app_env != "test":
        card, _model = await _try_gemini_enrichment(
            card,
            lead,
            api_key=cfg.gemini_api_key,
            model=cfg.llm_model or "gemini-2.5-flash",
            transport=transport,
        )
    elif use_gemini and transport is not None:
        card, _model = await _try_gemini_enrichment(
            card,
            lead,
            api_key=cfg.gemini_api_key or "test-key",
            transport=transport,
        )

    meta = dict(lead.metadata_json or {})
    meta["ai_dossier"] = card
    lead.metadata_json = meta
    db.commit()
    return card


def invalidate_intelligence_card(lead: Lead) -> None:
    """Mark cached dossier stale so the next read/generation refreshes automatically."""
    meta = dict(lead.metadata_json or {})
    existing = meta.get("ai_dossier")
    if isinstance(existing, dict):
        updated = dict(existing)
        updated["stale"] = True
        meta["ai_dossier"] = updated
        lead.metadata_json = meta
