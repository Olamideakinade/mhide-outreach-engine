"""Autonomous background autopilot: scheduled pipeline replenishment, sending, and inbox polling."""

from __future__ import annotations

import asyncio
import logging
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.gmail_smtp import GmailSMTPAdapter
from app.config import Settings, get_settings
from app.models import Campaign, Contact, Lead, Message, SendLog, Sequence
from app.presets import INTERNATIONAL_CITIES, NICHES, get_city_preset, get_niche_preset
from app.services.copywriter import (
    approve_sequence,
    generate_drafts_for_campaign,
    lint_draft,
)
from app.services.discovery import run_discovery
from app.services.email_finder import (
    describe_contact_verification_tier,
    find_and_verify_for_lead,
    is_non_buyer_email,
    run_email_finding,
)
from app.services.inbox_monitor import poll_inbox_once
from app.services.jobs import make_session_factory
from app.services.places_enricher import (
    enrich_lead_reviews,
    run_campaign_places_enrichment,
)
from app.services.scanner import get_lead_quality_flags, run_campaign_scan
from app.services.scheduler import (
    get_all_runtime_settings,
    get_runtime_setting,
    run_scheduler_tick,
    set_runtime_setting,
)
from app.services.sync_store import pull_snapshot_from_cloud, push_snapshot_to_cloud
from app.services.telegram_notifier import (
    detect_and_save_chat_id,
    poll_telegram_updates_once,
    push_pending_drafts_to_telegram,
    push_pending_whatsapp_leads_to_telegram,
    register_telegram_webhook_if_production,
)
from app.services.whatsapp_verifier import probe_and_save_lead_whatsapp
from app.services.buyer_radar import run_buyer_radar_scan

logger = logging.getLogger(__name__)

# Global mutex shared by AutopilotLoop and POST /outreach/autopilot/run-now
# so two heavy cycles NEVER run concurrently on Render's 512MB / 0.1-vCPU container!
autopilot_run_lock = threading.Lock()


@dataclass
class AutopilotCycleResult:
    """Summary of one autonomous cycle (poll inbox → replenish low campaigns → send due)."""

    ran_at: str
    dry_run: bool
    inbox_polled: bool = False
    replies_matched: int = 0
    bounces_processed: int = 0
    campaigns_auto_created: int = 0
    campaigns_replenished: int = 0
    leads_discovered: int = 0
    drafts_created: int = 0
    drafts_auto_approved: int = 0
    telegram_drafts_pushed: int = 0
    telegram_wa_pushed: int = 0
    whatsapp_verified: int = 0
    radar_buyers_found: int = 0
    after_cap_mode: bool = False
    scheduler_sent: int = 0
    scheduler_paused: bool = False
    scheduler_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def get_autopilot_status(
    db: Session,
    settings: Settings | None = None,
    *,
    runtime_map: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    rt = runtime_map if runtime_map is not None else get_all_runtime_settings(db)
    enabled = bool(rt.get("autopilot_enabled", False))
    interval_min = int(rt.get("autopilot_interval_minutes", 10) or 10)
    auto_replenish = bool(rt.get("autopilot_auto_replenish", True))
    auto_create_campaigns = bool(rt.get("autopilot_auto_create_campaigns", True))
    auto_approve_clean = bool(rt.get("autopilot_auto_approve_clean", False))
    min_queue = int(rt.get("autopilot_min_queue", 5) or 5)
    last_run_at = rt.get("autopilot_last_run_at", None)
    last_summary = rt.get("autopilot_last_summary", None)
    return {
        "enabled": enabled,
        "interval_minutes": max(2, min(interval_min, 120)),
        "auto_replenish": auto_replenish,
        "auto_create_campaigns": auto_create_campaigns,
        "auto_approve_clean": auto_approve_clean,
        "min_queue": max(1, min(min_queue, 50)),
        "last_run_at": last_run_at,
        "last_summary": last_summary,
        "dry_run": bool(rt.get("dry_run", cfg.dry_run)),
        "global_pause": bool(rt.get("global_pause", False)),
        "circuit_breaker_tripped": bool(rt.get("circuit_breaker_tripped", False)),
    }


def _count_ready_sequences(db: Session, campaign_id: int) -> int:
    return int(
        db.execute(
            select(func.count(Sequence.id)).where(
                Sequence.campaign_id == campaign_id,
                Sequence.state.in_(("draft", "approved", "active")),
            )
        ).scalar()
        or 0
    )


_PRIORITY_AUTO_CITY_KEYS: tuple[str, ...] = (
    # Truly global rotation: Europe, Asia/China/Japan/Korea, Middle East, LATAM, Africa, North America & Oceania
    "de_berlin",
    "es_madrid",
    "cn_shanghai",
    "ae_dubai",
    "fr_paris",
    "us_austin",
    "jp_tokyo",
    "br_sao_paulo",
    "gb_london",
    "de_munich",
    "it_milan",
    "cn_shenzhen",
    "sg_singapore",
    "es_barcelona",
    "kr_seoul",
    "nl_amsterdam",
    "ch_zurich",
    "mx_mexico_city",
    "ae_abudhabi",
    "tr_istanbul",
    "pl_warsaw",
    "za_cape_town",
    "ca_toronto",
    "au_sydney",
    "cn_beijing",
    "de_hamburg",
    "it_rome",
    "us_miami",
    "gb_manchester",
    "sa_riyadh",
    "qa_doha",
    "hk_hong_kong",
    "tw_taipei",
    "cn_guangzhou",
    "de_frankfurt",
    "us_chicago",
    "us_los_angeles",
    "ca_vancouver",
    "au_melbourne",
    "nz_auckland",
    "ie_dublin",
)

_PRIORITY_AUTO_NICHE_KEYS: tuple[str, ...] = (
    # High-reply, owner-operated, direct-owner-inbox & repeat-booking niches FIRST
    "salon_spa",
    "auto_detailing",
    "wedding_events",
    "roofer_contractor",
    "med_spa",
    "photography_studio",
    "plumber",
    "hvac",
    "gym_fitness",
    "interior_design",
    "boutique_hotel",
    "real_estate",
    "clinic",
    "accountant",
    "dentist",
    "law_firm",
)

# Low-reply / gatekeeper / in-house-team niches excluded when focus_owner_operated is ON
_LOW_REPLY_AUTO_EXCLUDED_NICHES: set[str] = {
    "law_firm",
    "dentist",
    "accountant",
    "clinic",
    "real_estate",
}


def _timezone_window_rank(tz_name: str, now_utc: datetime) -> int:
    try:
        local = now_utc.astimezone(ZoneInfo(tz_name or "UTC"))
        if local.weekday() >= 5:
            return 3
        mins = local.hour * 60 + local.minute
        if 8 * 60 + 30 <= mins < 17 * 60:
            return 0
        if 6 * 60 <= mins < 8 * 60 + 30:
            return 1
        return 2
    except Exception:
        return 2


def auto_create_next_campaign(
    db: Session,
    now_utc: datetime,
    *,
    settings: Settings | None = None,
) -> Campaign | None:
    """Autonomously create one unexplored high-ticket (city, niche) campaign prioritized by open local business hours."""
    cfg = settings or get_settings()
    existing_rows = db.execute(
        select(Campaign.city_preset_key, Campaign.city, Campaign.country_code, Campaign.niche_key)
    ).all()
    existing_preset_pairs = {
        (str(cpk), str(nk)) for cpk, _city, _cc, nk in existing_rows if cpk and nk
    }
    existing_city_pairs = {
        (str(city or "").strip().lower(), str(cc or "").strip().upper(), str(nk))
        for _cpk, city, cc, nk in existing_rows
    }
    niche_usage_counts: dict[str, int] = {}
    for _cpk, _city, _cc, nk in existing_rows:
        if nk:
            niche_usage_counts[str(nk)] = niche_usage_counts.get(str(nk), 0) + 1

    pause_dentists = bool(get_runtime_setting(db, "pause_dentists", True))
    focus_owner_operated = bool(get_runtime_setting(db, "focus_owner_operated", True))
    ordered_city_keys = list(_PRIORITY_AUTO_CITY_KEYS) + [
        k for k in INTERNATIONAL_CITIES if k not in _PRIORITY_AUTO_CITY_KEYS
    ]
    ordered_niche_keys = [
        k
        for k in (
            list(_PRIORITY_AUTO_NICHE_KEYS)
            + [k for k in NICHES if k not in _PRIORITY_AUTO_NICHE_KEYS]
        )
        if not (pause_dentists and k == "dentist")
        and not (focus_owner_operated and k in _LOW_REPLY_AUTO_EXCLUDED_NICHES)
    ]

    # Interleave (city, niche) round-robin AND penalize over-represented niches (like dentist!)
    # so Autopilot diversifies across Roofers, Salons, Med-Spas, Interior Design, Fitness, Plumbers & Hotels.
    candidates: list[tuple[int, int, int, str, str]] = []
    idx_rank = 0
    for c_idx, c_key in enumerate(ordered_city_keys):
        c_preset = get_city_preset(c_key)
        if c_preset is None:
            continue
        tz_rank = _timezone_window_rank(c_preset.timezone, now_utc)
        for n_idx, n_key in enumerate(ordered_niche_keys):
            if get_niche_preset(n_key) is None:
                continue
            if (c_key, n_key) in existing_preset_pairs:
                continue
            if (c_preset.city.lower(), c_preset.country_code.upper(), n_key) in existing_city_pairs:
                continue
            overuse_penalty = niche_usage_counts.get(n_key, 0) * 3 + n_idx
            round_robin_rank = (c_idx + n_idx) * 2 + n_idx
            candidates.append((tz_rank, overuse_penalty, round_robin_rank + idx_rank, c_key, n_key))
            idx_rank += 1

    if not candidates:
        return None

    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    _tz_r, _pen, _idx_r, chosen_city_key, chosen_niche_key = candidates[0]
    city_preset = get_city_preset(chosen_city_key)
    niche_preset = get_niche_preset(chosen_niche_key)
    if city_preset is None or niche_preset is None:
        return None

    review_mode = bool(get_runtime_setting(db, "review_mode", cfg.review_mode))
    raw_cap = int(get_runtime_setting(db, "daily_cap", cfg.default_daily_cap) or cfg.default_daily_cap)
    daily_cap = cfg.effective_daily_cap(raw_cap)

    camp = Campaign(
        name=f"{city_preset.city} — {niche_preset.label}",
        country_code=city_preset.country_code,
        city=city_preset.city,
        city_preset_key=city_preset.key,
        timezone=city_preset.timezone,
        niche_key=niche_preset.key,
        sources_json=["overpass", "search_api"],
        daily_cap=daily_cap,
        review_mode=review_mode,
        status="active",
    )
    db.add(camp)
    db.commit()
    db.refresh(camp)
    logger.info("Autopilot auto-created new campaign #%s: %s", camp.id, camp.name)
    return camp


def _campaign_window_priority(camp: Campaign, now_utc: datetime) -> int:
    """Prioritize campaigns whose local weekday send window (8:30 AM – 5:00 PM) is active or approaching."""
    try:
        local = now_utc.astimezone(ZoneInfo(camp.timezone or "UTC"))
        mins = local.hour * 60 + local.minute
        if 8 * 60 + 30 <= mins < 17 * 60:
            return 0  # Window open right now
        if 6 * 60 <= mins < 8 * 60 + 30:
            return 1  # Opening soon
        return 2
    except Exception:
        return 2


def _campaign_engagement_momentum(db: Session, campaign_id: int) -> float:
    """Score a campaign's real open + reply momentum so Autopilot leans into winning markets."""
    replies = int(
        db.execute(
            select(func.count(Lead.id)).where(
                Lead.campaign_id == campaign_id,
                Lead.status.in_(("replied", "won")),
            )
        ).scalar()
        or 0
    )
    opens = int(
        db.execute(
            select(func.count(SendLog.id)).where(
                SendLog.campaign_id == campaign_id,
                SendLog.event_type == "email_open",
            )
        ).scalar()
        or 0
    )
    return replies * 10.0 + opens * 1.5


def _recover_transient_failed_sends(db: Session) -> int:
    """Re-queue approved/active outbound messages that failed only due to transient network/IPv6 errors."""
    failed_msgs = (
        db.execute(
            select(Message)
            .join(Sequence, Sequence.id == Message.sequence_id)
            .where(
                Message.direction == "out",
                Message.status == "failed",
                Sequence.state.in_(("approved", "active")),
            )
        )
        .scalars()
        .all()
    )
    recovered = 0
    transient_markers = (
        "network is unreachable",
        "timed out",
        "timeout",
        "temporary failure",
        "connection reset",
        "connection refused",
        "eof occurred",
        "server disconnected",
    )
    for msg in failed_msgs:
        err = (msg.error_message or "").lower()
        if any(m in err for m in transient_markers):
            msg.status = "approved"
            msg.error_message = None
            msg.sent_at = None
            recovered += 1
    if recovered:
        db.commit()
    return recovered


def _cleanup_skip_drafts(db: Session) -> int:
    """Automatically stop draft sequences that Gemini flagged as SKIP so the queue stays clean."""
    drafts = (
        db.execute(select(Sequence).where(Sequence.state == "draft"))
        .scalars()
        .all()
    )
    cleaned = 0
    for seq in drafts:
        lead = seq.lead
        if lead is None:
            continue
        brief = (lead.metadata_json or {}).get("outreach_brief") or {}
        if brief.get("recommendation") == "SKIP" or lead.need_bucket == "skip":
            seq.state = "stopped"
            seq.stop_reason = "autopilot_skip_recommendation"
            for msg in seq.messages:
                if msg.status == "draft":
                    msg.status = "cancelled"
            cleaned += 1
    return cleaned


_BLOCKED_AUTOSEND_WEBSITE_STATUSES = {
    "TEMPORARILY_UNAVAILABLE",
    "CONNECTION_TIMEOUT",
    "BOT_PROTECTED",
    "ACCESS_RESTRICTED",
    "IDENTITY_MISMATCH",
}

_BLOCKED_AUTOSEND_EMAIL_STATUSES = {
    "MX_AVAILABLE_UNCONFIRMED_MAILBOX",
    "INVALID_SYNTAX",
    "DOMAIN_NOT_FOUND",
    "CONFLICTING_EMAIL",
}

_BLOCKED_AUTOSEND_OPPORTUNITIES = {
    "WELL_BUILT_WEBSITE",
    "ENTERPRISE_OR_CHAIN",
    "INSUFFICIENT_EVIDENCE",
}

_BLOCKED_AUTOSEND_EXISTENCE = {
    "DISCOVERY_INCONCLUSIVE",
    "NEEDS_MANUAL_REVIEW",
}


def _auto_approve_clean_drafts(db: Session) -> int:
    """Safely auto-approve verified, clean, high-intent CONTACT drafts so Autopilot sends on schedule.

    Strict guardrails — ALL must pass before a draft is auto-approved:
      1. Lead need_bucket is 'hot' or 'warm' (never 'skip').
      2. outreach_brief.recommendation == 'CONTACT'.
      3. If audited, website_status is NOT a transient/bot/mismatch status, existence is NOT
         DISCOVERY_INCONCLUSIVE/NEEDS_MANUAL_REVIEW, and opportunity is NOT WELL_BUILT_WEBSITE /
         ENTERPRISE_OR_CHAIN / INSUFFICIENT_EVIDENCE.
      4. Primary contact email is MX-verified ('valid'), NOT a non-buyer inbox
         (checkin@/reservations@/frontdesk@/support@/billing@), and NOT an unconfirmed search snippet.
      5. Zero 'danger' quality flags (no generic OSM name, franchise, foreign TLD mismatch).
      6. All outbound draft messages pass lint_draft cleanly.
    """
    drafts = (
        db.execute(select(Sequence).where(Sequence.state == "draft"))
        .scalars()
        .all()
    )
    approved = 0
    for seq in drafts:
        lead = seq.lead
        if lead is None or lead.need_bucket not in ("hot", "warm"):
            continue
        meta = lead.metadata_json or {}
        is_high_signal_special = bool(
            meta.get("mobile_app_opportunity")
            or lead.opportunity_type == "MOBILE_APP_OPPORTUNITY"
            or meta.get("urgent_sniper_target")
            or meta.get("marketplace_commission_trap")
            or not lead.website_url
        )
        # Never auto-approve lukewarm score 45-55 existing websites (prevents weak/unconvincing pitches)
        if int(lead.need_score or 0) < 60 and not is_high_signal_special:
            continue
        if lead.audit is not None:
            ws = (lead.audit.website_status or "").upper()
            if ws in _BLOCKED_AUTOSEND_WEBSITE_STATUSES:
                continue
            ex = (lead.audit.existence_status or "").upper()
            if ex in _BLOCKED_AUTOSEND_EXISTENCE:
                continue
            opp = (lead.audit.opportunity_type or "").upper()
            if opp in _BLOCKED_AUTOSEND_OPPORTUNITIES:
                continue
            id_st = (lead.audit.identity_status or "").upper()
            if id_st in ("IDENTITY_MISMATCH", "REJECTED"):
                continue
        brief = (lead.metadata_json or {}).get("outreach_brief") or {}
        if brief.get("recommendation") != "CONTACT":
            continue
        contact = db.get(Contact, seq.contact_id)
        if contact is None or contact.verification_status != "valid":
            continue
        if is_non_buyer_email(contact.email):
            continue
        if (contact.email_status or "").upper() in _BLOCKED_AUTOSEND_EMAIL_STATUSES:
            continue
        ver_tier = describe_contact_verification_tier(contact, lead.root_domain)
        if not ver_tier.get("safe_for_auto_send", False):
            continue
        flags = get_lead_quality_flags(lead, recipient_email=contact.email)
        if any(f.get("level") == "danger" for f in flags):
            continue
        outbound = [m for m in seq.messages if m.direction == "out" and m.status == "draft"]
        if not outbound or any(not lint_draft(m.step, m.subject, m.body).passed for m in outbound):
            continue
        try:
            approve_sequence(db, seq.id)
            approved += 1
        except (ValueError, PermissionError):
            continue
    return approved


async def run_autopilot_cycle(
    db: Session,
    *,
    settings: Settings | None = None,
    force_replenish: bool = False,
) -> AutopilotCycleResult:
    """Execute one safe autonomous outreach cycle."""
    cfg = settings or get_settings()
    now = datetime.now(timezone.utc)
    dry_run = bool(get_runtime_setting(db, "dry_run", cfg.dry_run))
    result = AutopilotCycleResult(ran_at=now.isoformat(), dry_run=dry_run)

    # 0a. Auto-link Telegram chat_id once user taps /start on the bot
    if (
        cfg.app_env != "test"
        and cfg.telegram_bot_token.strip()
        and not (cfg.telegram_chat_id or "").strip()
        and not str(get_runtime_setting(db, "telegram_chat_id", "")).strip()
    ):
        try:
            detect_and_save_chat_id(db, settings=cfg)
        except Exception as exc:
            logger.debug("Telegram auto-detect skipped: %s", exc)

    # 0b. Pull latest cloud state first ONLY when running local SQLite (not shared Postgres)
    auto_sync_active = (
        cfg.is_sqlite
        and cfg.app_env != "production"
        and cfg.app_env != "test"
        and bool(cfg.cloud_sync_url.strip())
        and bool(get_runtime_setting(db, "autopilot_auto_sync", True))
    )
    if auto_sync_active:
        try:
            await pull_snapshot_from_cloud(
                db,
                cloud_url=cfg.cloud_sync_url.strip(),
                password=cfg.cloud_sync_password.strip(),
                sync_settings=False,
            )
        except Exception as exc:
            logger.warning("Autopilot pre-cycle cloud sync failed: %s", exc)

    # 1. Poll mailbox for replies / bounces / unsubscribes first (skip on Render Free container where outbound 993/465 is firewalled; GitHub Actions handles SMTP/IMAP)
    is_render_firewall = bool(os.getenv("RENDER")) and cfg.app_env == "production"
    mailer = GmailSMTPAdapter(settings=cfg)
    if mailer.is_configured and not is_render_firewall:
        try:
            in_sum = poll_inbox_once(db, mailer=mailer, settings=cfg)
            result.inbox_polled = True
            result.replies_matched = in_sum.replies_matched
            result.bounces_processed = in_sum.bounces_processed
        except Exception as exc:
            logger.exception("Autopilot inbox poll failed: %s", exc)

    # 2. Recover transient network-failed sends, clean SKIP drafts & auto-approve clean CONTACT drafts BEFORE sending
    _recover_transient_failed_sends(db)
    _cleanup_skip_drafts(db)
    if bool(get_runtime_setting(db, "autopilot_auto_approve_clean", False)):
        result.drafts_auto_approved = _auto_approve_clean_drafts(db)

    # 3. Dispatch due email FIRST (on Render Free container, leave approved messages untouched for GitHub Actions SMTP sender so Errno 101 never happens!)
    if is_render_firewall:
        from app.services.scheduler import _get_effective_global_cap, count_sent_today

        s_today = count_sent_today(db, now_utc=now)
        d_cap = _get_effective_global_cap(db, cfg)
        cap_reached = d_cap > 0 and s_today >= d_cap
        result.after_cap_mode = cap_reached
        result.scheduler_sent = 0
        result.scheduler_paused = False
        result.scheduler_note = (
            f"cloud_mailer_queued ({s_today}/{d_cap})"
            + (" [after_cap_prep]" if cap_reached else "")
        )
    else:
        tick = run_scheduler_tick(
            db,
            mailer=mailer,
            now_utc=now,
            dry_run_override=dry_run,
            max_to_send_this_tick=1,
            settings=cfg,
        )
        result.scheduler_sent = tick.sent
        result.scheduler_paused = tick.paused
        cap_reached = tick.daily_cap > 0 and tick.sent_today >= tick.daily_cap
        result.after_cap_mode = cap_reached
        result.scheduler_note = (
            tick.pause_reason
            if tick.paused
            else (
                f"sent={tick.sent} skipped_window={tick.skipped_window} "
                f"({tick.sent_today}/{tick.daily_cap})"
                + (" [after_cap_prep]" if cap_reached else "")
            )
        )

    # 4. Replenish active campaigns running low on draft/approved/active sequences
    #    After daily email cap is reached, pre-stage a full day's queue for tomorrow!
    auto_replenish = bool(get_runtime_setting(db, "autopilot_auto_replenish", True))
    min_queue = int(get_runtime_setting(db, "autopilot_min_queue", 5) or 5)
    if cap_reached:
        min_queue = max(min_queue, min(tick.daily_cap, 20))
    cooldown_cutoff = now - timedelta(hours=6)
    if auto_replenish or force_replenish:
        active_campaigns = (
            db.execute(
                select(Campaign).where(Campaign.status == "active").order_by(Campaign.id.asc())
            )
            .scalars()
            .all()
        )
        momentum_map = {c.id: _campaign_engagement_momentum(db, c.id) for c in active_campaigns}
        active_campaigns.sort(
            key=lambda c: (
                _campaign_window_priority(c, now),
                -momentum_map.get(c.id, 0.0),
                c.last_scan_at or datetime(1970, 1, 1, tzinfo=timezone.utc),
            )
        )
        replenished_this_cycle = 0
        max_campaigns_this_cycle = 4 if cap_reached else 2
        per_camp_limit = 30 if cap_reached else 20
        for camp in active_campaigns:
            if not force_replenish and replenished_this_cycle >= max_campaigns_this_cycle:
                break
            camp_id = int(camp.id)
            ready = _count_ready_sequences(db, camp_id)
            if not force_replenish and ready >= min_queue:
                continue
            last_scan = camp.last_scan_at
            if last_scan is not None and last_scan.tzinfo is None:
                last_scan = last_scan.replace(tzinfo=timezone.utc)
            if not force_replenish and last_scan is not None and last_scan > cooldown_cutoff:
                continue
            try:
                d_sum = await run_discovery(db, camp_id, limit=per_camp_limit, use_cache=True)
                await run_campaign_scan(db, camp_id, limit=per_camp_limit, use_pagespeed=False)
                await run_campaign_places_enrichment(db, camp_id, limit=20 if cap_reached else 15, settings=cfg)
                await run_email_finding(db, camp_id, limit=per_camp_limit)
                c_sum = await generate_drafts_for_campaign(db, camp_id, limit=per_camp_limit)
                result.campaigns_replenished += 1
                result.leads_discovered += d_sum.inserted
                result.drafts_created += c_sum.sequences_created
                replenished_this_cycle += 1
            except Exception as exc:
                db.rollback()
                logger.exception(
                    "Autopilot replenish failed for campaign %s: %s", camp_id, exc
                )

        # Autonomous Campaign Expansion: if global open queue (draft + approved) is low
        # and existing campaigns didn't yield enough fresh drafts, auto-create & explore a new market!
        total_waiting_queue = int(
            db.execute(
                select(func.count(Sequence.id)).where(
                    Sequence.state.in_(("draft", "approved"))
                )
            ).scalar()
            or 0
        )
        auto_create_enabled = bool(
            get_runtime_setting(db, "autopilot_auto_create_campaigns", True)
        )
        if (
            auto_create_enabled
            and cfg.app_env != "test"
            and (
                not active_campaigns
                or (total_waiting_queue < max(min_queue, 6) and result.drafts_created == 0)
            )
        ):
            new_camp = auto_create_next_campaign(db, now, settings=cfg)
            if new_camp is not None:
                new_camp_id = int(new_camp.id)
                result.campaigns_auto_created += 1
                try:
                    d_sum = await run_discovery(db, new_camp_id, limit=20, use_cache=True)
                    await run_campaign_scan(db, new_camp_id, limit=20, use_pagespeed=False)
                    await run_campaign_places_enrichment(db, new_camp_id, limit=15, settings=cfg)
                    await run_email_finding(db, new_camp_id, limit=20)
                    c_sum = await generate_drafts_for_campaign(db, new_camp_id, limit=20)
                    result.campaigns_replenished += 1
                    result.leads_discovered += d_sum.inserted
                    result.drafts_created += c_sum.sequences_created
                except Exception as exc:
                    db.rollback()
                    logger.exception(
                        "Autopilot pipeline on newly auto-created campaign %s failed: %s",
                        new_camp_id,
                        exc,
                    )

        # Enrich up to 4 unrated hot/warm leads with Google review signals BEFORE auto-approval
        from app.adapters.search_api import SearchAPIAdapter

        if cfg.google_places_api_key.strip() or SearchAPIAdapter().is_configured:
            review_candidates = (
                db.execute(
                    select(Lead)
                    .where(Lead.need_bucket.in_(("hot", "warm")))
                    .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
                    .limit(12)
                )
                .scalars()
                .all()
            )
            enriched_count = 0
            for lead in review_candidates:
                if enriched_count >= 3:
                    break
                if (lead.metadata_json or {}).get("google_rating"):
                    continue
                try:
                    ok, _boosted, _site = await enrich_lead_reviews(db, lead, settings=cfg)
                    if ok:
                        enriched_count += 1
                except Exception:
                    continue

        # Auto-clean any new SKIP drafts & approve clean verified CONTACT drafts
        _cleanup_skip_drafts(db)
        newly_approved = 0
        if bool(get_runtime_setting(db, "autopilot_auto_approve_clean", False)):
            newly_approved = _auto_approve_clean_drafts(db)
            result.drafts_auto_approved += newly_approved

        # Also gently enrich up to 3 existing no_email hot leads per cycle using Brave/Clearbit
        # (8 leads when in Turbo After-Cap deep-search mode!)
        no_email_limit = 8 if cap_reached else 3
        no_email_hot = (
            db.execute(
                select(Lead)
                .where(Lead.status == "no_email", Lead.need_bucket == "hot")
                .order_by(Lead.need_score.desc().nulls_last(), Lead.id.desc())
                .limit(no_email_limit)
            )
            .scalars()
            .all()
        )
        for lead in no_email_hot:
            try:
                has_valid, _saved, _inv = await find_and_verify_for_lead(db, lead)
                if has_valid:
                    await generate_drafts_for_campaign(db, lead.campaign_id, limit=5)
            except Exception:
                continue

        # WhatsApp Blitz (bypasses Gmail daily cap completely!):
        # Prioritize verified NO-WEBSITE owner-operated leads with phone numbers first for 15-30% reply rates!
        if cfg.app_env != "test":
            _owner_wa_niches = (
                "salon_spa",
                "med_spa",
                "roofer_contractor",
                "plumber",
                "hvac",
                "gym_fitness",
                "interior_design",
                "boutique_hotel",
                "accountant",
            )
            wa_candidates = (
                db.execute(
                    select(Lead)
                    .where(
                        Lead.phone.isnot(None),
                        Lead.status.notin_(("skipped", "rejected", "suppressed", "bounced")),
                        Lead.need_bucket.in_(("hot", "warm")),
                    )
                    .order_by(
                        Lead.website_url.is_(None).desc(),
                        Lead.niche_key.in_(_owner_wa_niches).desc(),
                        Lead.need_score.desc().nulls_last(),
                        Lead.id.desc(),
                    )
                    .limit(36)
                )
                .scalars()
                .all()
            )
            wa_limit = 12 if cap_reached else 6
            probed = 0
            for lead in wa_candidates:
                if probed >= wa_limit:
                    break
                meta = lead.metadata_json or {}
                if meta.get("whatsapp_probe_status"):
                    continue
                try:
                    probe_res = await probe_and_save_lead_whatsapp(lead, timeout_seconds=6.0)
                    probed += 1
                    if probe_res.get("confirmed"):
                        result.whatsapp_verified += 1
                except Exception:
                    continue
        db.commit()

        # If newly approved drafts appeared in this cycle and nothing sent yet, dispatch immediately (when SMTP is reachable)!
        if not is_render_firewall and newly_approved > 0 and result.scheduler_sent == 0 and not result.scheduler_paused:
            tick2 = run_scheduler_tick(
                db,
                mailer=mailer,
                now_utc=datetime.now(timezone.utc),
                dry_run_override=dry_run,
                max_to_send_this_tick=1,
                settings=cfg,
            )
            result.scheduler_sent += tick2.sent
            result.scheduler_paused = tick2.paused
            result.scheduler_note = (
                tick2.pause_reason
                if tick2.paused
                else (
                    f"sent={result.scheduler_sent} skipped_window={tick2.skipped_window} "
                    f"({tick2.sent_today}/{tick2.daily_cap})"
                )
            )

    # Live Buyer-Intent Radar: scan fresh Reddit/IndieHackers posts hiring a web or mobile app developer right now!
    # Runs every 30 min (or every cycle in After-Cap Mode) via Yep / Brave / DDGS.
    if cfg.app_env != "test":
        last_radar_raw = get_runtime_setting(db, "buyer_radar_last_scan_at", None)
        should_scan_radar = cap_reached or not last_radar_raw
        if not should_scan_radar and isinstance(last_radar_raw, str):
            try:
                last_dt = datetime.fromisoformat(last_radar_raw)
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                should_scan_radar = (now - last_dt) >= timedelta(minutes=30)
            except ValueError:
                should_scan_radar = True
        if should_scan_radar:
            try:
                radar_res = await run_buyer_radar_scan(db, settings=cfg, notify_telegram=True)
                result.radar_buyers_found = int(radar_res.get("new_found") or 0)
                set_runtime_setting(db, "buyer_radar_last_scan_at", now.isoformat())
            except Exception as exc:
                logger.debug("Autopilot buyer radar scan skipped: %s", exc)

    # Push waiting unapproved clean Drafts & verified 1-tap WhatsApp leads to Mhide's Telegram HUD!
    if cfg.app_env != "test" and cfg.telegram_bot_token.strip():
        try:
            result.telegram_drafts_pushed = push_pending_drafts_to_telegram(
                db, limit=5, settings=cfg
            )
        except Exception as exc:
            logger.debug("Telegram Draft HUD push skipped: %s", exc)
        try:
            result.telegram_wa_pushed = push_pending_whatsapp_leads_to_telegram(
                db, limit=5, settings=cfg
            )
        except Exception as exc:
            logger.debug("Telegram WhatsApp HUD push skipped: %s", exc)

    set_runtime_setting(db, "autopilot_last_run_at", result.ran_at)
    set_runtime_setting(db, "autopilot_last_summary", result.to_dict())
    db.add(
        SendLog(
            log_date=now.strftime("%Y-%m-%d"),
            event_type="autopilot",
            detail=(
                f"dry={dry_run} polled={result.inbox_polled} "
                f"repl={result.campaigns_replenished} auto_ok={result.drafts_auto_approved} "
                f"sent={result.scheduler_sent} note={result.scheduler_note}"
            ),
        )
    )
    db.commit()

    # 5. Push updated local changes back to cloud when auto-sync is enabled
    if auto_sync_active:
        try:
            await push_snapshot_to_cloud(
                db,
                cloud_url=cfg.cloud_sync_url.strip(),
                password=cfg.cloud_sync_password.strip(),
                sync_settings=False,
            )
        except Exception as exc:
            logger.warning("Autopilot post-cycle cloud sync failed: %s", exc)

    return result


class AutopilotLoop:
    """Lightweight asyncio background loop controlled safely from the dashboard."""

    def __init__(self) -> None:
        self._task: asyncio.Task[Any] | None = None
        self._tg_task: asyncio.Task[Any] | None = None
        self._stop_event: asyncio.Event | None = None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_forever())
        self._tg_task = asyncio.create_task(self._run_telegram_hud_poller())

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        for t in (self._task, self._tg_task):
            if t is not None:
                t.cancel()
                try:
                    await t
                except asyncio.CancelledError:
                    pass
        self._task = None
        self._tg_task = None

    async def _run_telegram_hud_poller(self) -> None:
        """Register 24/7 Render HTTPS webhook in production; otherwise poll getUpdates every 3.5s for instant HUD button response."""
        assert self._stop_event is not None
        SessionFactory = make_session_factory()
        try:
            await asyncio.to_thread(register_telegram_webhook_if_production)
        except Exception as exc:
            logger.debug("Telegram webhook setup skipped: %s", exc)

        while not self._stop_event.is_set():
            cfg = get_settings()
            if cfg.app_env != "test" and cfg.telegram_bot_token.strip():
                def _poll_once() -> None:
                    with SessionFactory() as tg_db:
                        asyncio.run(poll_telegram_updates_once(tg_db, settings=cfg))

                try:
                    await asyncio.to_thread(_poll_once)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.debug("Telegram HUD poller tick skipped: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=3.5)
            except asyncio.TimeoutError:
                continue

    async def _run_forever(self) -> None:
        assert self._stop_event is not None
        SessionFactory = make_session_factory()

        last_sync_at: datetime | None = datetime.now(timezone.utc)
        while not self._stop_event.is_set():
            sleep_seconds = 60.0

            def _tick_worker(prev_sync: datetime | None) -> tuple[float, datetime | None]:
                import httpx as _httpx

                cfg = get_settings()
                # Keep Render cloud awake cleanly when local Mac is active
                if cfg.app_env == "development" and cfg.public_base_url.strip():
                    try:
                        _httpx.get(
                            f"{cfg.public_base_url.strip().rstrip('/')}/health",
                            timeout=6.0,
                        )
                    except Exception:
                        pass

                with SessionFactory() as db:
                    status = get_autopilot_status(db, settings=cfg)
                    interval_sec = float(status["interval_minutes"]) * 60.0
                    ran_cycle = False
                    updated_sync = prev_sync

                    if status["enabled"] and not status["global_pause"] and not status["circuit_breaker_tripped"]:
                        last_iso = status.get("last_run_at")
                        due = True
                        if last_iso:
                            try:
                                last_dt = datetime.fromisoformat(last_iso)
                                elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
                                due = elapsed >= interval_sec - 5
                            except ValueError:
                                due = True
                        if due:
                            if autopilot_run_lock.acquire(blocking=False):
                                try:
                                    logger.info("Autopilot executing scheduled cycle in worker thread…")
                                    asyncio.run(run_autopilot_cycle(db, settings=cfg))
                                    ran_cycle = True
                                    updated_sync = datetime.now(timezone.utc)
                                finally:
                                    autopilot_run_lock.release()
                            else:
                                logger.info("Autopilot scheduled tick skipped — cycle already running.")

                    auto_sync = (
                        cfg.is_sqlite
                        and cfg.app_env not in ("production", "test")
                        and bool(cfg.cloud_sync_url.strip())
                        and bool(get_runtime_setting(db, "autopilot_auto_sync", True))
                    )
                    if auto_sync:
                        now_utc = datetime.now(timezone.utc)
                        if not ran_cycle and (
                            updated_sync is None
                            or (now_utc - updated_sync).total_seconds() >= 55
                        ):
                            try:
                                asyncio.run(
                                    pull_snapshot_from_cloud(
                                        db,
                                        cloud_url=cfg.cloud_sync_url.strip(),
                                        password=cfg.cloud_sync_password.strip(),
                                        sync_settings=False,
                                    )
                                )
                                asyncio.run(
                                    push_snapshot_to_cloud(
                                        db,
                                        cloud_url=cfg.cloud_sync_url.strip(),
                                        password=cfg.cloud_sync_password.strip(),
                                        sync_settings=False,
                                    )
                                )
                                updated_sync = now_utc
                            except Exception as sync_exc:
                                logger.warning("Background cloud sync failed: %s", sync_exc)
                        return 60.0, updated_sync
                    return 30.0, updated_sync

            try:
                sleep_seconds, last_sync_at = await asyncio.to_thread(_tick_worker, last_sync_at)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Autopilot loop error: %s", exc)
                sleep_seconds = 60.0

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=sleep_seconds)
            except asyncio.TimeoutError:
                continue


autopilot_loop = AutopilotLoop()
