"""Multi-mailbox sending: automatic failover to a second (or third) Gmail when one is exhausted.

How it works
------------
* The primary mailbox is the existing ``SENDER_EMAIL`` / ``SMTP_PASSWORD`` pair (unchanged).
* Extra mailboxes live in the ``extra_mailboxes`` runtime setting (Neon), so the 24/7 GitHub Actions
  sender picks them up with zero secret changes.
* Every sent message is tagged with ``quality_report_json["sender_mailbox"]``; untagged history counts
  as the primary mailbox. That gives exact per-mailbox quotas and bounce rates without a DB migration.
* Order of use: primary first, then extras in the order they were added. When one hits its cap, is
  rate-limited by Google, or fails authentication, the next mailbox takes over automatically.
* Follow-ups prefer the mailbox that sent step 1 (so a thread never changes sender mid-conversation).
* New extra mailboxes warm up: cap = min(daily_cap, 5 + 2 * age_in_days). Fresh Gmail accounts that
  suddenly send 30 cold emails get flagged, so we ramp instead of risking the account.
* If the global bounce circuit breaker has tripped, only mailboxes with a healthy bounce history may
  send; the burned mailbox rests while a clean one keeps working.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.base import IncomingEmail, MailerAdapter, OutgoingEmail, SendResult
from app.adapters.gmail_smtp import GmailSMTPAdapter
from app.config import Settings, get_settings
from app.models import Message

logger = logging.getLogger(__name__)

MAILBOXES_KEY = "extra_mailboxes"
HEALTH_KEY = "mailbox_health"
MAX_EXTRA_MAILBOXES = 4
_COUNTED_STATUSES = ("sent", "sending")
_BOUNCE_WINDOW_DAYS = 7


# --------------------------------------------------------------------------- storage helpers


def _rt_get(db: Session, key: str, default: Any = None) -> Any:
    from app.services.scheduler import get_runtime_setting

    return get_runtime_setting(db, key, default)


def _rt_set(db: Session, key: str, value: Any) -> None:
    from app.services.scheduler import set_runtime_setting

    set_runtime_setting(db, key, value)


def _norm(email: str | None) -> str:
    return (email or "").strip().lower()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_extra_mailboxes(db: Session) -> list[dict[str, Any]]:
    raw = _rt_get(db, MAILBOXES_KEY, [])
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict) and _norm(item.get("email")) and str(item.get("app_password") or "").strip():
            out.append(item)
    return out


def _save_extra_mailboxes(db: Session, rows: list[dict[str, Any]]) -> None:
    _rt_set(db, MAILBOXES_KEY, rows)


def mailbox_cap_ceiling(cfg: Settings, email: str) -> int:
    domain = _norm(email).split("@", 1)[-1]
    if domain in ("gmail.com", "googlemail.com"):
        return cfg.max_gmail_daily_cap
    return cfg.max_custom_domain_daily_cap


def add_or_update_mailbox(
    db: Session,
    cfg: Settings,
    *,
    email: str,
    app_password: str,
    label: str | None = None,
    daily_cap: int | None = None,
    enabled: bool = True,
    smtp_host: str | None = None,
    smtp_port: int | None = None,
    imap_host: str | None = None,
    imap_port: int | None = None,
) -> dict[str, Any]:
    clean = _norm(email)
    if "@" not in clean or " " in clean:
        raise ValueError("Enter a valid email address.")
    if clean == _norm(cfg.sender_email):
        raise ValueError("That is already your primary mailbox.")
    pw = (app_password or "").strip().replace(" ", "")
    if len(pw) < 8:
        raise ValueError("App Password looks too short (Google gives 16 characters).")

    rows = load_extra_mailboxes(db)
    existing = next((r for r in rows if _norm(r.get("email")) == clean), None)
    if existing is None and len(rows) >= MAX_EXTRA_MAILBOXES:
        raise ValueError(f"You can connect up to {MAX_EXTRA_MAILBOXES} extra mailboxes.")

    ceiling = mailbox_cap_ceiling(cfg, clean)
    cap = int(daily_cap) if daily_cap else min(15, ceiling)
    cap = max(1, min(cap, ceiling))

    record = {
        "email": clean,
        "app_password": pw,
        "label": (label or "").strip()[:40] or clean.split("@", 1)[0],
        "daily_cap": cap,
        "enabled": bool(enabled),
        "added_at": (existing or {}).get("added_at") or _utcnow().isoformat(),
        "smtp_host": (smtp_host or (existing or {}).get("smtp_host") or "").strip() or None,
        "smtp_port": smtp_port or (existing or {}).get("smtp_port"),
        "imap_host": (imap_host or (existing or {}).get("imap_host") or "").strip() or None,
        "imap_port": imap_port or (existing or {}).get("imap_port"),
    }
    rows = [r for r in rows if _norm(r.get("email")) != clean] + [record]
    rows.sort(key=lambda r: str(r.get("added_at") or ""))
    _save_extra_mailboxes(db, rows)
    return record


def remove_mailbox(db: Session, email: str) -> bool:
    clean = _norm(email)
    rows = load_extra_mailboxes(db)
    kept = [r for r in rows if _norm(r.get("email")) != clean]
    if len(kept) == len(rows):
        return False
    _save_extra_mailboxes(db, kept)
    return True


def set_mailbox_enabled(db: Session, email: str, enabled: bool) -> bool:
    clean = _norm(email)
    rows = load_extra_mailboxes(db)
    hit = False
    for r in rows:
        if _norm(r.get("email")) == clean:
            r["enabled"] = bool(enabled)
            hit = True
    if hit:
        _save_extra_mailboxes(db, [dict(r) for r in rows])
    return hit


def adapter_for_record(cfg: Settings, rec: dict[str, Any]) -> GmailSMTPAdapter:
    return GmailSMTPAdapter(
        cfg,
        username=_norm(rec.get("email")),
        password=str(rec.get("app_password") or ""),
        smtp_host=rec.get("smtp_host") or None,
        smtp_port=int(rec["smtp_port"]) if rec.get("smtp_port") else None,
        imap_host=rec.get("imap_host") or None,
        imap_port=int(rec["imap_port"]) if rec.get("imap_port") else None,
    )


# --------------------------------------------------------------------------- caps & usage


def warmup_cap(rec: dict[str, Any], cfg: Settings, now: datetime | None = None) -> int:
    """Daily cap for an extra mailbox: ramps 5 -> +2/day so new accounts are not flagged."""
    now = now or _utcnow()
    configured = max(1, min(int(rec.get("daily_cap") or 15), mailbox_cap_ceiling(cfg, str(rec.get("email")))))
    added = _parse_iso(rec.get("added_at")) or now
    age_days = max(0, (now - added).days)
    return min(configured, 5 + 2 * age_days)


def primary_daily_cap(db: Session, cfg: Settings) -> int:
    raw = _rt_get(db, "daily_cap", cfg.default_daily_cap)
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        parsed = cfg.default_daily_cap
    return cfg.effective_daily_cap(parsed)


def extras_capacity(db: Session, cfg: Settings, now: datetime | None = None) -> int:
    return sum(warmup_cap(r, cfg, now) for r in load_extra_mailboxes(db) if r.get("enabled", True))


def has_enabled_extras(db: Session) -> bool:
    return any(r.get("enabled", True) for r in load_extra_mailboxes(db))


def _tag_of(msg: Message) -> str | None:
    qr = msg.quality_report_json
    if isinstance(qr, dict):
        tag = _norm(qr.get("sender_mailbox"))
        return tag or None
    return None


def sent_today_by_mailbox(db: Session, cfg: Settings, now: datetime | None = None) -> Counter:
    now = now or _utcnow()
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db.execute(
        select(Message).where(
            Message.direction == "out",
            Message.status.in_(_COUNTED_STATUSES),
            Message.sent_at >= day_start,
            Message.sent_at < day_start + timedelta(days=1),
        )
    ).scalars().all()
    primary = _norm(cfg.sender_email)
    return Counter(_tag_of(m) or primary for m in rows)


def bounce_stats_by_mailbox(db: Session, cfg: Settings, now: datetime | None = None) -> dict[str, dict[str, Any]]:
    now = now or _utcnow()
    since = now - timedelta(days=_BOUNCE_WINDOW_DAYS)
    rows = db.execute(
        select(Message).where(
            Message.direction == "out",
            Message.dry_run.is_(False),
            Message.status.in_(("sent", "bounced", "delivered")),
            Message.sent_at >= since,
        )
    ).scalars().all()
    primary = _norm(cfg.sender_email)
    stats: dict[str, dict[str, Any]] = {}
    for m in rows:
        key = _tag_of(m) or primary
        s = stats.setdefault(key, {"sent": 0, "bounced": 0, "bounced_24h": 0})
        s["sent"] += 1
        if m.status == "bounced":
            s["bounced"] += 1
            sent_at = m.sent_at if (m.sent_at and m.sent_at.tzinfo) else (m.sent_at.replace(tzinfo=timezone.utc) if m.sent_at else None)
            if sent_at and sent_at >= now - timedelta(hours=24):
                s["bounced_24h"] += 1
    for s in stats.values():
        s["rate"] = (s["bounced"] / s["sent"]) if s["sent"] else 0.0
    return stats


def should_rest_for_bounces(stat: dict[str, Any] | None, cfg: Settings) -> tuple[bool, str | None]:
    """Strict rule used only while the global bounce breaker is tripped."""
    if not stat:
        return False, None
    thr = cfg.bounce_rate_pause_threshold / 2.0
    min_n = max(8, cfg.bounce_min_sent_sample // 2)
    if stat["sent"] >= min_n and stat["rate"] > thr:
        return True, f"bounce rate {stat['rate']:.0%} over {stat['sent']} sends (7d)"
    if stat["bounced_24h"] >= 3 and stat["rate"] > thr:
        return True, f"{stat['bounced_24h']} bounces in 24h"
    return False, None


# --------------------------------------------------------------------------- router


@dataclass
class _Slot:
    email: str
    label: str
    adapter: GmailSMTPAdapter
    cap: int
    used: int
    is_primary: bool
    rest_reason: str | None = None

    @property
    def remaining(self) -> int:
        return max(0, self.cap - self.used)

    @property
    def usable(self) -> bool:
        return self.rest_reason is None and self.remaining > 0


class MailboxRouter(MailerAdapter):
    """Drop-in MailerAdapter that spreads sends across mailboxes and fails over automatically."""

    name = "mailbox_router"

    def __init__(self, db: Session, cfg: Settings | None = None, now: datetime | None = None) -> None:
        self.db = db
        self.cfg = cfg or get_settings()
        self.now = now or _utcnow()
        self.strict = bool(_rt_get(db, "circuit_breaker_tripped", False))
        self.slots: list[_Slot] = []
        self._build()

    def _build(self) -> None:
        cfg = self.cfg
        counts = sent_today_by_mailbox(self.db, cfg, self.now)
        stats = bounce_stats_by_mailbox(self.db, cfg, self.now) if self.strict else {}
        health = _rt_get(self.db, HEALTH_KEY, {})
        health = health if isinstance(health, dict) else {}

        def _blocked(email: str) -> str | None:
            h = health.get(email)
            if isinstance(h, dict):
                until = _parse_iso(h.get("blocked_until"))
                if until and until > self.now:
                    return f"paused until {until.strftime('%H:%M')}Z ({h.get('reason') or 'error'})"
            return None

        primary_email = _norm(cfg.sender_email)
        primary = GmailSMTPAdapter(settings=cfg)
        if primary.is_configured:
            slot = _Slot(
                email=primary_email,
                label="Primary",
                adapter=primary,
                cap=primary_daily_cap(self.db, cfg),
                used=counts.get(primary_email, 0),
                is_primary=True,
            )
            rest, why = should_rest_for_bounces(stats.get(primary_email), cfg) if self.strict else (False, None)
            slot.rest_reason = (f"resting: {why}" if rest else None) or _blocked(primary_email)
            self.slots.append(slot)

        for rec in load_extra_mailboxes(self.db):
            if not rec.get("enabled", True):
                continue
            em = _norm(rec.get("email"))
            slot = _Slot(
                email=em,
                label=str(rec.get("label") or em),
                adapter=adapter_for_record(cfg, rec),
                cap=warmup_cap(rec, cfg, self.now),
                used=counts.get(em, 0),
                is_primary=False,
            )
            rest, why = should_rest_for_bounces(stats.get(em), cfg) if self.strict else (False, None)
            slot.rest_reason = (f"resting: {why}" if rest else None) or _blocked(em)
            self.slots.append(slot)

    # -- MailerAdapter -------------------------------------------------------------------

    @property
    def is_configured(self) -> bool:
        return bool(self.slots)

    def has_capacity(self, preferred: str | None = None) -> bool:
        return any(s.usable for s in self.slots)

    def remaining_capacity(self) -> int:
        """Exact sum of remaining sends across all usable (non-resting, non-paused) mailboxes."""
        return sum(s.remaining for s in self.slots if s.usable)

    def _ordered(self, preferred: str | None) -> list[_Slot]:
        pref = _norm(preferred)
        usable = [s for s in self.slots if s.usable]
        if pref:
            usable.sort(key=lambda s: 0 if s.email == pref else 1)  # stable: keeps primary-first otherwise
        return usable

    def _block(self, slot: _Slot, reason: str, until: datetime) -> None:
        slot.rest_reason = f"paused ({reason})"
        health = _rt_get(self.db, HEALTH_KEY, {})
        health = dict(health) if isinstance(health, dict) else {}
        health[slot.email] = {"blocked_until": until.isoformat(), "reason": reason}
        _rt_set(self.db, HEALTH_KEY, health)
        logger.warning("Mailbox %s paused (%s) until %s; failing over.", slot.email, reason, until.isoformat())

    def send(self, email: OutgoingEmail, *, dry_run: bool = True, **kwargs: Any) -> SendResult:  # type: ignore[override]
        order = self._ordered(email.preferred_mailbox)
        if not order:
            return SendResult(
                success=False,
                error="no_mailbox_available: every mailbox is at its daily cap or resting",
                dry_run=dry_run,
            )
        last: SendResult | None = None
        # Re-read live DB count for each slot right before sending so overlapping
        # cloud runners never exceed a warming-up mailbox's daily cap.
        if not dry_run:
            live_counts = sent_today_by_mailbox(self.db, self.cfg, self.now)
            for s in self.slots:
                s.used = max(s.used, live_counts.get(s.email, 0))
            order = self._ordered(email.preferred_mailbox)
            if not order:
                return SendResult(
                    success=False,
                    error="no_mailbox_available: every mailbox is at its daily cap or resting",
                    dry_run=dry_run,
                )
        for slot in order:
            payload = replace(email, from_email=slot.email, from_name=email.from_name or self.cfg.sender_name)
            result = slot.adapter.send(payload, dry_run=dry_run, **kwargs)
            result.sender_mailbox = slot.email
            if result.success:
                if not dry_run:
                    slot.used += 1
                return result
            last = result
            err = (result.error or "").lower()
            if err.startswith("mailbox_limit"):
                tomorrow = (self.now + timedelta(days=1)).replace(hour=0, minute=5, second=0, microsecond=0)
                self._block(slot, "Google daily sending limit", tomorrow)
                continue
            if err.startswith("auth_error"):
                self._block(slot, "authentication failed — re-enter App Password", self.now + timedelta(hours=12))
                continue
            return result  # recipient/network problems would hit every mailbox the same way
        return last or SendResult(success=False, error="no_mailbox_available", dry_run=dry_run)

    def fetch_recent_inbound(self, *, since: datetime | None = None, limit: int = 50) -> list[IncomingEmail]:  # type: ignore[override]
        merged: list[IncomingEmail] = []
        for slot in self.slots:
            try:
                merged.extend(slot.adapter.fetch_recent_inbound(since=since, limit=limit))
            except Exception as exc:  # one broken mailbox must never stop the others
                logger.warning("Inbox poll failed for %s: %s", slot.email, exc)
        return merged


def build_mailer(db: Session, cfg: Settings | None = None) -> MailerAdapter:
    """Router when extra mailboxes are connected, otherwise the plain primary adapter."""
    cfg = cfg or get_settings()
    if has_enabled_extras(db):
        return MailboxRouter(db, cfg)
    return GmailSMTPAdapter(settings=cfg)


# --------------------------------------------------------------------------- status for the UI


def mailbox_status(db: Session, cfg: Settings | None = None) -> list[dict[str, Any]]:
    """Safe-to-expose mailbox list (never includes passwords)."""
    cfg = cfg or get_settings()
    now = _utcnow()
    counts = sent_today_by_mailbox(db, cfg, now)
    stats = bounce_stats_by_mailbox(db, cfg, now)
    health = _rt_get(db, HEALTH_KEY, {})
    health = health if isinstance(health, dict) else {}
    strict = bool(_rt_get(db, "circuit_breaker_tripped", False))

    def _row(email: str, label: str, primary: bool, enabled: bool, cap_cfg: int, cap_eff: int, rec: dict[str, Any] | None) -> dict[str, Any]:
        st = stats.get(email) or {"sent": 0, "bounced": 0, "rate": 0.0, "bounced_24h": 0}
        h = health.get(email) if isinstance(health.get(email), dict) else None
        until = _parse_iso(h.get("blocked_until")) if h else None
        paused = bool(until and until > now)
        rest, why = should_rest_for_bounces(st, cfg) if strict else (False, None)
        used = counts.get(email, 0)
        status = "paused" if paused else ("resting" if rest else ("off" if not enabled else ("full" if used >= cap_eff else "active")))
        return {
            "email": email,
            "label": label,
            "is_primary": primary,
            "enabled": enabled,
            "daily_cap": cap_cfg,
            "effective_cap": cap_eff,
            "warming_up": (not primary) and cap_eff < cap_cfg,
            "sent_today": used,
            "remaining": max(0, cap_eff - used),
            "sent_7d": st["sent"],
            "bounced_7d": st["bounced"],
            "bounce_rate_7d": round(float(st["rate"]), 4),
            "status": status,
            "status_note": (h.get("reason") if (paused and h) else why),
            "added_at": (rec or {}).get("added_at"),
        }

    out: list[dict[str, Any]] = []
    primary_email = _norm(cfg.sender_email)
    if primary_email:
        cap = primary_daily_cap(db, cfg)
        out.append(_row(primary_email, "Primary", True, True, cap, cap, None))
    for rec in load_extra_mailboxes(db):
        em = _norm(rec.get("email"))
        cap_cfg = int(rec.get("daily_cap") or 15)
        out.append(_row(em, str(rec.get("label") or em), False, bool(rec.get("enabled", True)), cap_cfg, warmup_cap(rec, cfg, now), rec))
    return out
