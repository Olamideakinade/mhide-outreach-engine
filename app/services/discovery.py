"""Lead discovery orchestration: fetch, normalize, suppress, deduplicate, and persist."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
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
from app.services.data_quality import (
    detect_invalid_business_name,
    has_distinct_street_number,
    is_non_business_document_url,
)
from app.services.scanner import (
    is_domain_country_compatible,
    is_generic_facility_name,
    is_listicle_or_directory_name,
)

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
    # Check pending objects in the current session first (session uses autoflush=False)
    for pending in db.new:
        if (
            isinstance(pending, DeletedLead)
            and pending.source == lead.source
            and pending.source_ref == lead.source_ref
        ):
            pending.normalized_name = pending.normalized_name or lead.normalized_name
            pending.city = pending.city or lead.city
            pending.root_domain = pending.root_domain or lead.root_domain
            pending.normalized_phone = pending.normalized_phone or lead.normalized_phone
            if reason == "already_emailed":
                pending.reason = reason
            return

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


def record_lead_tombstones_batch(
    db: Session,
    leads: list[Lead],
    *,
    default_reason: str = "deleted",
) -> None:
    """Fast, duplicate-safe batch tombstone upsert (1 query instead of N roundtrips)."""
    if not leads:
        return

    # 1. Deduplicate incoming leads by (source, source_ref)
    by_key: dict[tuple[str, str], tuple[Lead, str]] = {}
    for lead in leads:
        key = (lead.source, lead.source_ref)
        reason = (
            "already_emailed"
            if lead.status in ("sent", "replied", "won", "bounced", "suppressed")
            else default_reason
        )
        if key not in by_key or reason == "already_emailed":
            by_key[key] = (lead, reason)

    # 2. Index already-pending tombstones in this session
    pending_map: dict[tuple[str, str], DeletedLead] = {
        (obj.source, obj.source_ref): obj
        for obj in db.new
        if isinstance(obj, DeletedLead)
    }

    # 3. Fetch all existing DB tombstones for these source_refs in one query
    refs = list({k[1] for k in by_key})
    existing_map: dict[tuple[str, str], DeletedLead] = {}
    for start in range(0, len(refs), 250):
        chunk = refs[start : start + 250]
        rows = (
            db.execute(
                select(DeletedLead).where(DeletedLead.source_ref.in_(chunk))
            )
            .scalars()
            .all()
        )
        for row in rows:
            existing_map[(row.source, row.source_ref)] = row

    for key, (lead, reason) in by_key.items():
        target = existing_map.get(key) or pending_map.get(key)
        if target is None:
            tomb = DeletedLead(
                source=lead.source,
                source_ref=lead.source_ref,
                normalized_name=lead.normalized_name,
                city=lead.city,
                root_domain=lead.root_domain,
                normalized_phone=lead.normalized_phone,
                reason=reason,
            )
            db.add(tomb)
            pending_map[key] = tomb
        else:
            target.normalized_name = target.normalized_name or lead.normalized_name
            target.city = target.city or lead.city
            target.root_domain = target.root_domain or lead.root_domain
            target.normalized_phone = target.normalized_phone or lead.normalized_phone
            if reason == "already_emailed":
                target.reason = reason


@dataclass
class _DedupState:
    """In-memory lookup structures distinguishing permanent tombstones from active lead records."""

    seen_refs: set[tuple[str, str]] = field(default_factory=set)
    seen_domains: set[str] = field(default_factory=set)
    seen_phones: set[str] = field(default_factory=set)
    tombstone_name_city: set[tuple[str, str]] = field(default_factory=set)
    # Map (norm_name, city_lower) -> list of (root_domain | None, street_key | None)
    active_name_city: dict[tuple[str, str], list[tuple[str | None, str | None]]] = field(
        default_factory=dict
    )


def _normalize_street_key(address: str | None) -> str | None:
    if not address:
        return None
    first_part = address.split(",", 1)[0].strip().lower()
    cleaned = " ".join(first_part.split())
    return cleaned if len(cleaned) >= 5 else None


def _is_name_city_collision_duplicate(
    state: _DedupState,
    name_city_key: tuple[str, str],
    root_domain: str | None,
    street_key: str | None,
) -> bool:
    """Avoid collapsing two genuinely distinct businesses that happen to share a name in one city.

    - Permanent tombstones (deleted / already_emailed) always block re-import.
    - If two active records share `(norm_name, city)` but have *different* verified root domains
      or *different* explicit street addresses (with no shared domain/phone), keep both distinct!
    """
    if name_city_key in state.tombstone_name_city:
        return True
    existing_entries = state.active_name_city.get(name_city_key)
    if not existing_entries:
        return False
    norm_name = name_city_key[0]
    for ex_domain, ex_street in existing_entries:
        if root_domain and ex_domain and root_domain != ex_domain:
            # Two different official websites -> distinct businesses/independent branches
            continue
        if (
            not root_domain
            and not ex_domain
            and has_distinct_street_number(street_key, ex_street)
        ):
            # Two clearly different explicit street numbers -> distinct branches
            continue
        return True
    return False


def _preload_dedup_state(db: Session) -> _DedupState:
    """Load existing + deleted/emailed identifiers once for fast, accurate batch deduplication."""
    state = _DedupState()
    rows = db.execute(
        select(
            Lead.source,
            Lead.source_ref,
            Lead.root_domain,
            Lead.normalized_phone,
            Lead.normalized_name,
            Lead.city,
            Lead.address,
        )
    ).all()

    for source, source_ref, root_domain, norm_phone, norm_name, city, address in rows:
        state.seen_refs.add((source, source_ref))
        dom_low = root_domain.lower() if root_domain else None
        if dom_low:
            state.seen_domains.add(dom_low)
        if norm_phone:
            state.seen_phones.add(norm_phone)
        if norm_name and city:
            key = (norm_name, city.strip().lower())
            state.active_name_city.setdefault(key, []).append(
                (dom_low, _normalize_street_key(address))
            )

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
        state.seen_refs.add((source, source_ref))
        if root_domain:
            state.seen_domains.add(root_domain.lower())
        if norm_phone:
            state.seen_phones.add(norm_phone)
        if norm_name and city:
            state.tombstone_name_city.add((norm_name, city.strip().lower()))

    return state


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

    # Dedicated global radar-stream campaigns bypass Overpass/Nominatim and pull directly from their stream
    _stream_sources = {"new_company_registry", "web3_builder", "linktree_brand", "indie_mvp"}
    camp_sources = [str(s).strip().lower() for s in (campaign.sources_json or [])]
    matched_streams = [s for s in camp_sources if s in _stream_sources]
    if matched_streams and adapters is None:
        summary = DiscoverySummary(campaign_id=campaign.id, sources_used=matched_streams)
        now_utc = datetime.now(timezone.utc)
        for stream_key in matched_streams:
            try:
                if stream_key == "new_company_registry":
                    from app.services.buyer_radar import RADAR_SETTING_KEY
                    from app.services.new_company_radar import scan_worldwide_new_companies
                    from app.services.scheduler import get_runtime_setting, set_runtime_setting

                    nc_res = await scan_worldwide_new_companies(
                        db,
                        verify_websites=True,
                        import_to_leads=True,
                        target_campaign_id=campaign.id,
                        max_candidates=min(20, max(6, limit)),
                    )
                    summary.fetched += int(nc_res.get("candidates_checked") or 0)
                    summary.inserted += int(nc_res.get("imported_leads") or 0)
                    summary.no_website += int(nc_res.get("verified_no_website") or 0)
                    new_entries = nc_res.get("radar_entries") or []
                    if new_entries:
                        ex = get_runtime_setting(db, RADAR_SETTING_KEY, [])
                        ex_list = [x for x in ex if isinstance(x, dict)] if isinstance(ex, list) else []
                        seen_u = {str(x.get("url") or "").strip().lower() for x in ex_list}
                        added = [e for e in new_entries if str(e.get("url") or "").strip().lower() not in seen_u]
                        if added:
                            set_runtime_setting(db, RADAR_SETTING_KEY, (added + ex_list)[:80])
                else:
                    from app.services.buyer_radar import scan_stream_to_campaign

                    st_res = await scan_stream_to_campaign(
                        db,
                        signal_type=stream_key,
                        campaign_id=campaign.id,
                        max_items=min(25, max(8, limit)),
                    )
                    summary.fetched += int(st_res.get("fetched") or 0)
                    summary.inserted += int(st_res.get("inserted") or 0)
                    summary.duplicates_skipped += int(st_res.get("duplicates_skipped") or 0)
                    summary.social_only += int(st_res.get("inserted") or 0)
            except Exception as exc:
                logger.exception("Stream discovery '%s' failed for campaign %s", stream_key, campaign.id)
                summary.errors.append(f"{stream_key}: {exc}")
        campaign = db.get(Campaign, campaign_id)
        if campaign is not None:
            campaign.last_scan_at = now_utc
        db.add(
            SendLog(
                log_date=now_utc.strftime("%Y-%m-%d"),
                event_type="scan",
                campaign_id=campaign_id,
                detail=f"Stream scan ({', '.join(matched_streams)}): +{summary.inserted} new leads ({summary.fetched} checked)",
            )
        )
        db.commit()
        return summary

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
    # Release any idle DB transaction back to the pool before long external HTTP discovery calls
    # so cloud PgBouncer/Neon never drops an idle-in-transaction SSL socket!
    db.commit()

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

    dedup = _preload_dedup_state(db)

    def _estimate_fresh_candidates(items: list[RawLead]) -> int:
        fresh = 0
        for r in items:
            if (r.source, r.source_ref) in dedup.seen_refs:
                continue
            _, r_dom, _ = split_website_and_social(r.website_url, r.social_url)
            if r_dom and r_dom.lower() in dedup.seen_domains:
                continue
            fresh += 1
        return fresh

    min_fresh_target = min(10, max(3, limit // 2))

    # Automatic free fallback: if Overpass returned insufficient fresh results,
    # fall back seamlessly to OpenStreetMap Nominatim so discovery stays productive.
    if (
        adapters is None
        and _estimate_fresh_candidates(raw_batch) < min_fresh_target
        and any(a.name == "overpass" for a in active_adapters)
        and not any(a.name == "nominatim" for a in active_adapters)
        and bbox is not None
    ):
        try:
            fallback = NominatimAdapter()
            logger.info(
                "Primary discovery returned <%s fresh leads; topping up via Nominatim for campaign %s",
                min_fresh_target,
                campaign.id,
            )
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

    # Secondary cloud fallback: if OSM sources still returned insufficient fresh results,
    # try configured SearchAPIAdapter (Brave / Google CSE) or free DDGS even if not originally listed.
    if (
        adapters is None
        and _estimate_fresh_candidates(raw_batch) < min_fresh_target
        and not any(a.name == "search_api" for a in active_adapters)
    ):
        search_fallback = SearchAPIAdapter()
        if not search_fallback.is_configured:
            search_fallback = SearchAPIAdapter(provider="ddgs")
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
            summary.sources_used.append(
                f"{search_fallback.provider} (fallback)"
            )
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

    # Refresh dedup snapshot on a fresh pre-pinged connection AFTER slow network discovery calls
    db.commit()
    campaign = db.get(Campaign, campaign_id)
    if campaign is None:
        raise ValueError(f"Campaign {campaign_id} not found.")
    dedup = _preload_dedup_state(db)
    summary.fetched = len(raw_batch)

    for raw in raw_batch:
        from app.services.scanner import is_institutional_or_chain_name

        norm_name = normalize_business_name(raw.business_name)
        bad_doc_url, _doc_reason = is_non_business_document_url(raw.website_url)
        invalid_name_reason = detect_invalid_business_name(
            raw.business_name,
            city=(raw.city or campaign.city).strip(),
            website_url=raw.website_url,
        )
        if (
            not raw.business_name.strip()
            or not norm_name
            or bad_doc_url
            or invalid_name_reason is not None
            or is_generic_facility_name(raw.business_name)
            or is_listicle_or_directory_name(raw.business_name)
            or is_institutional_or_chain_name(raw.business_name)
        ):
            summary.invalid_skipped += 1
            continue

        target_cc = (raw.country_code or campaign.country_code).upper()
        city_clean = (raw.city or campaign.city).strip()
        city_key = city_clean.lower()
        website_url, root_domain, social_url = split_website_and_social(
            raw.website_url, raw.social_url
        )
        # Never attach a foreign-ccTLD domain to a local business; strip bad URL or skip search false-hit
        if root_domain and not is_domain_country_compatible(root_domain, target_cc):
            if raw.source.startswith("search_"):
                summary.invalid_skipped += 1
                continue
            website_url = None
            root_domain = None

        norm_phone = normalize_phone(raw.phone)
        clean_email = normalize_email(raw.email)
        if clean_email and "@" in clean_email:
            em_dom = clean_email.rsplit("@", 1)[-1]
            if not is_domain_country_compatible(em_dom, target_cc):
                clean_email = None

        # Check global suppression list before inserting anything.
        if is_suppressed(db, email=clean_email, domain=root_domain):
            summary.suppressed_skipped += 1
            continue

        ref_key = (raw.source, raw.source_ref)
        name_city_key = (norm_name, city_key)
        street_key = _normalize_street_key(raw.address)
        dom_low = root_domain.lower() if root_domain else None

        is_dup = (
            ref_key in dedup.seen_refs
            or (dom_low is not None and dom_low in dedup.seen_domains)
            or (norm_phone is not None and norm_phone in dedup.seen_phones)
            or _is_name_city_collision_duplicate(dedup, name_city_key, dom_low, street_key)
        )
        if is_dup:
            summary.duplicates_skipped += 1
            continue

        # Never insert uncontactable ghost OSM records (no website, no phone, no address, no social, no email)
        if not any(
            (
                (raw.website_url or "").strip(),
                (raw.phone or "").strip(),
                (raw.address or "").strip(),
                (raw.social_url or "").strip(),
                (raw.email or "").strip(),
            )
        ):
            summary.invalid_skipped += 1
            continue

        try:
            with db.begin_nested():
                lead = Lead(
                    campaign_id=campaign.id,
                    business_name=raw.business_name.strip(),
                    normalized_name=norm_name,
                    niche_key=raw.niche_key or campaign.niche_key,
                    city=city_clean,
                    region=raw.region,
                    country_code=target_cc,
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
                    db.flush()
        except IntegrityError:
            # Another concurrent worker (e.g. Render Cloud + Local Mac sharing Neon DB) inserted this ref first
            summary.duplicates_skipped += 1
            dedup.seen_refs.add(ref_key)
            continue

        if clean_email:
            summary.with_email += 1

        # Track in-batch dedup state immediately
        dedup.seen_refs.add(ref_key)
        dedup.active_name_city.setdefault(name_city_key, []).append((dom_low, street_key))
        if dom_low:
            dedup.seen_domains.add(dom_low)
        if norm_phone:
            dedup.seen_phones.add(norm_phone)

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
