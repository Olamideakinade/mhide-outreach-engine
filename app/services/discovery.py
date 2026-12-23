"""Lead discovery orchestration: fetch, normalize, suppress, deduplicate, and persist."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.base import LeadSourceAdapter, RawLead
from app.adapters.nominatim import NominatimAdapter
from app.adapters.overpass import OverpassAdapter
from app.adapters.search_api import SearchAPIAdapter
from app.models import Campaign, Contact, DeletedLead, Lead, SendLog
from app.presets import get_city_preset
from app.services.normalization import (
    is_suppressed,
    normalize_business_name,
    normalize_email,
    normalize_phone,
    split_website_and_social,
)
from app.services.scanner import is_generic_facility_name

logger = logging.getLogger(__name__)


@dataclass
class DiscoverySummary:
    """Metrics returned after running a discovery scan for a campaign."""

    campaign_id: int
    sources_used: list[str]
    fetched: int = 0
    inserted: int = 0
    duplicates_skipped: int = 0
    suppressed_skipped: int = 0
    invalid_skipped: int = 0
    with_website: int = 0
    no_website: int = 0
    social_only: int = 0
    with_email: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _resolve_bbox(campaign: Campaign) -> tuple[float, float, float, float] | None:
    if campaign.city_preset_key:
        preset = get_city_preset(campaign.city_preset_key)
        if preset:
            return preset.bbox
    return None


def _build_adapters(
    source_names: list[str],
    override_adapters: list[LeadSourceAdapter] | None = None,
) -> list[LeadSourceAdapter]:
    if override_adapters is not None:
        return override_adapters

    adapters: list[LeadSourceAdapter] = []
    for name in source_names:
        key = name.strip().lower()
        if key == "overpass":
            adapters.append(OverpassAdapter())
        elif key == "nominatim":
            adapters.append(NominatimAdapter())
        elif key == "search_api":
            search = SearchAPIAdapter()
            if search.is_configured:
                adapters.append(search)
        else:
            logger.warning("Unknown lead source adapter '%s' skipped.", name)
    return adapters


def record_lead_tombstone(
    db: Session,
    lead: Lead,
    *,
    reason: str = "deleted",
) -> None:
    """Persist a permanent tombstone so a deleted or already-emailed business never reappears."""
    existing = db.execute(
        select(DeletedLead).where(
            DeletedLead.source == lead.source,
            DeletedLead.source_ref == lead.source_ref,
        )
    ).scalar_one_or_none()
    if existing is None:
        db.add(
            DeletedLead(
                source=lead.source,
                source_ref=lead.source_ref,
                normalized_name=lead.normalized_name,
                city=lead.city,
                root_domain=lead.root_domain,
                normalized_phone=lead.normalized_phone,
                reason=reason,
            )
        )
    else:
        existing.normalized_name = existing.normalized_name or lead.normalized_name
        existing.city = existing.city or lead.city
        existing.root_domain = existing.root_domain or lead.root_domain
        existing.normalized_phone = existing.normalized_phone or lead.normalized_phone
        if reason == "already_emailed":
            existing.reason = reason


def _preload_dedup_sets(
    db: Session,
) -> tuple[set[tuple[str, str]], set[str], set[str], set[tuple[str, str]]]:
    """Load existing + deleted/emailed identifiers once for fast batch deduplication."""
    rows = db.execute(
        select(
            Lead.source,
            Lead.source_ref,
            Lead.root_domain,
            Lead.normalized_phone,
            Lead.normalized_name,
            Lead.city,
        )
    ).all()

    seen_refs: set[tuple[str, str]] = set()
    seen_domains: set[str] = set()
    seen_phones: set[str] = set()
    seen_name_city: set[tuple[str, str]] = set()

    for source, source_ref, root_domain, norm_phone, norm_name, city in rows:
        seen_refs.add((source, source_ref))
        if root_domain:
            seen_domains.add(root_domain.lower())
        if norm_phone:
            seen_phones.add(norm_phone)
        if norm_name and city:
            seen_name_city.add((norm_name, city.strip().lower()))

    deleted_rows = db.execute(
        select(
            DeletedLead.source,
            DeletedLead.source_ref,
            DeletedLead.root_domain,
            DeletedLead.normalized_phone,
            DeletedLead.normalized_name,
            DeletedLead.city,
        )
    ).all()
    for source, source_ref, root_domain, norm_phone, norm_name, city in deleted_rows:
        seen_refs.add((source, source_ref))
        if root_domain:
            seen_domains.add(root_domain.lower())
        if norm_phone:
            seen_phones.add(norm_phone)
        if norm_name and city:
            seen_name_city.add((norm_name, city.strip().lower()))

    return seen_refs, seen_domains, seen_phones, seen_name_city


async def run_discovery(
    db: Session,
    campaign_id: int,
    *,
    limit: int = 50,
    use_cache: bool = True,
    adapters: list[LeadSourceAdapter] | None = None,
) -> DiscoverySummary:
    """Execute configured discovery adapters for a campaign and persist unique leads."""
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")

    active_adapters = _build_adapters(campaign.sources_json or ["overpass"], adapters)
    summary = DiscoverySummary(
        campaign_id=campaign.id,
        sources_used=[a.name for a in active_adapters],
    )
    if not active_adapters:
        summary.errors.append("No active discovery adapters configured for this campaign.")
        return summary

    bbox = _resolve_bbox(campaign)
    raw_batch: list[RawLead] = []

    # Automatically dig deeper when re-scanning a campaign that already has leads
    existing_count = int(
        db.execute(
            select(func.count(Lead.id)).where(Lead.campaign_id == campaign.id)
        ).scalar()
        or 0
    )
    fetch_limit = min(200, limit + existing_count) if adapters is None else limit

    for adapter in active_adapters:
        try:
            if isinstance(adapter, (OverpassAdapter, NominatimAdapter)):
                found = await adapter.discover(
                    city=campaign.city,
                    country_code=campaign.country_code,
                    timezone=campaign.timezone,
                    niche_key=campaign.niche_key,
                    bbox=bbox,
                    limit=fetch_limit,
                    use_cache=use_cache,
                )
            else:
                found = await adapter.discover(
                    city=campaign.city,
                    country_code=campaign.country_code,
                    timezone=campaign.timezone,
                    niche_key=campaign.niche_key,
                    bbox=bbox,
                    limit=fetch_limit,
                )
            raw_batch.extend(found)
        except Exception as exc:
            logger.exception("Discovery adapter '%s' failed for campaign %s", adapter.name, campaign.id)
            summary.errors.append(f"{adapter.name}: {exc}")

    # Automatic free fallback: if Overpass mirrors are all busy/down and returned nothing,
    # fall back seamlessly to OpenStreetMap Nominatim so discovery stays reliable.
    if (
        adapters is None
        and not raw_batch
        and any(a.name == "overpass" for a in active_adapters)
        and not any(a.name == "nominatim" for a in active_adapters)
        and bbox is not None
    ):
        try:
            fallback = NominatimAdapter()
            logger.info("Overpass returned no leads; falling back to Nominatim for campaign %s", campaign.id)
            found = await fallback.discover(
                city=campaign.city,
                country_code=campaign.country_code,
                timezone=campaign.timezone,
                niche_key=campaign.niche_key,
                bbox=bbox,
                limit=fetch_limit,
                use_cache=use_cache,
            )
            raw_batch.extend(found)
            summary.sources_used.append("nominatim (fallback)")
        except Exception as exc:
            logger.exception("Fallback Nominatim adapter failed for campaign %s", campaign.id)
            summary.errors.append(f"nominatim: {exc}")

    # Secondary cloud fallback: if OSM sources returned 0 results (e.g. cloud IP rate-limited),
    # try configured SearchAPIAdapter (Brave / Google CSE) even if not originally listed.
    if (
        adapters is None
        and not raw_batch
        and not any(a.name == "search_api" for a in active_adapters)
    ):
        search_fallback = SearchAPIAdapter()
        if search_fallback.is_configured:
            try:
                found = await search_fallback.discover(
                    city=campaign.city,
                    country_code=campaign.country_code,
                    timezone=campaign.timezone,
                    niche_key=campaign.niche_key,
                    bbox=bbox,
                    limit=fetch_limit,
                )
                raw_batch.extend(found)
                summary.sources_used.append("search_api (fallback)")
            except Exception as exc:
                logger.exception("Fallback Search API failed for campaign %s", campaign.id)
                summary.errors.append(f"search_api: {exc}")

    # Sort raw leads so businesses WITH a website or email are processed first
    raw_batch.sort(
        key=lambda r: (
            0 if r.email else 1,
            0 if r.website_url else 1,
            0 if r.phone else 1,
        )
    )

    summary.fetched = len(raw_batch)
    seen_refs, seen_domains, seen_phones, seen_name_city = _preload_dedup_sets(db)

    for raw in raw_batch:
        norm_name = normalize_business_name(raw.business_name)
        if not raw.business_name.strip() or not norm_name or is_generic_facility_name(raw.business_name):
            summary.invalid_skipped += 1
            continue

        city_clean = (raw.city or campaign.city).strip()
        city_key = city_clean.lower()
        website_url, root_domain, social_url = split_website_and_social(
            raw.website_url, raw.social_url
        )
        norm_phone = normalize_phone(raw.phone)
        clean_email = normalize_email(raw.email)

        # Check global suppression list before inserting anything.
        if is_suppressed(db, email=clean_email, domain=root_domain):
            summary.suppressed_skipped += 1
            continue

        ref_key = (raw.source, raw.source_ref)
        name_city_key = (norm_name, city_key)

        is_dup = (
            ref_key in seen_refs
            or (root_domain is not None and root_domain in seen_domains)
            or (norm_phone is not None and norm_phone in seen_phones)
            or name_city_key in seen_name_city
        )
        if is_dup:
            summary.duplicates_skipped += 1
            continue

        lead = Lead(
            campaign_id=campaign.id,
            business_name=raw.business_name.strip(),
            normalized_name=norm_name,
            niche_key=raw.niche_key or campaign.niche_key,
            city=city_clean,
            region=raw.region,
            country_code=(raw.country_code or campaign.country_code).upper(),
            timezone=raw.timezone or campaign.timezone,
            address=raw.address,
            phone=raw.phone,
            normalized_phone=norm_phone,
            website_url=website_url,
            root_domain=root_domain,
            social_url=social_url,
            source=raw.source,
            source_ref=raw.source_ref,
            status="new",
            need_bucket="unscored",
            metadata_json=raw.metadata or {},
        )
        db.add(lead)
        db.flush()

        if clean_email:
            local_part, email_domain = clean_email.split("@", 1)
            contact = Contact(
                lead_id=lead.id,
                email=clean_email,
                local_part=local_part,
                domain=email_domain,
                source=raw.source,
                contact_type="unknown",
                syntax_valid=True,
                verification_status="unverified",
                is_primary=True,
            )
            db.add(contact)
            summary.with_email += 1

        # Track in-batch dedup sets immediately
        seen_refs.add(ref_key)
        seen_name_city.add(name_city_key)
        if root_domain:
            seen_domains.add(root_domain)
        if norm_phone:
            seen_phones.add(norm_phone)

        summary.inserted += 1
        if website_url:
            summary.with_website += 1
        else:
            summary.no_website += 1
            if social_url:
                summary.social_only += 1

    now_utc = datetime.now(timezone.utc)
    campaign.last_scan_at = now_utc
    src_label = (
        "Overpass + Nominatim backup"
        if any("nominatim" in s for s in summary.sources_used) and any("overpass" in s for s in summary.sources_used)
        else ", ".join(s.replace("_", " ").title() for s in summary.sources_used)
    )
    if summary.inserted > 0:
        detail_msg = (
            f"{campaign.name}: added {summary.inserted} new businesses "
            f"({summary.with_website} with website, {summary.with_email} with email) "
            f"via {src_label}"
        )
        if summary.duplicates_skipped:
            detail_msg += f" · skipped {summary.duplicates_skipped} already saved"
    elif summary.fetched > 0:
        detail_msg = (
            f"{campaign.name}: checked {summary.fetched} businesses via {src_label} — "
            f"all {summary.duplicates_skipped} were already in your database (no errors)"
        )
    else:
        detail_msg = f"{campaign.name}: no businesses returned via {src_label}"

    db.add(
        SendLog(
            log_date=now_utc.strftime("%Y-%m-%d"),
            event_type="scan",
            campaign_id=campaign.id,
            detail=detail_msg,
        )
    )
    db.commit()
    return summary
