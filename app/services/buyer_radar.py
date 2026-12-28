"""Live Buyer-Intent Radar: finds people actively hiring a web developer right now."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.services.scheduler import get_runtime_setting, set_runtime_setting
from app.services.telegram_notifier import send_telegram_message

logger = logging.getLogger(__name__)

RADAR_SETTING_KEY = "buyer_radar_opportunities"

_RADAR_QUERIES: tuple[tuple[str, str], ...] = (
    (
        "Reddit r/forhire",
        'site:reddit.com/r/forhire "[Hiring]" ("web developer" OR "website" OR "web designer" OR "iOS developer" OR "mobile app")',
    ),
    (
        "Reddit Business",
        '(site:reddit.com/r/smallbusiness OR site:reddit.com/r/Entrepreneur) ("looking for a web developer" OR "need a website" OR "redesign my website" OR "need an app developer")',
    ),
    (
        "App & Founders",
        '(site:reddit.com/r/shopify OR site:indiehackers.com OR site:reddit.com/r/iOSProgramming) ("looking for a developer" OR "hire a web developer" OR "hire an iOS developer" OR "build a mobile app")',
    ),
)

_FOR_HIRE_RE = re.compile(r"\[\s*for\s+hire\s*\]|\bfor\s+hire\b|\bi\s+am\s+a\s+web\s+developer\b", re.I)
_BUDGET_RE = re.compile(r"(?:[$£€]\s?\d[\d,]*(?:\s*[-–]\s*[$£€]?\d[\d,]*)?k?|\b\d{3,5}\s*(?:usd|gbp|eur)\b)", re.I)


@dataclass
class RadarOpportunity:
    id: str
    title: str
    url: str
    source: str
    snippet: str
    budget_hint: str | None
    matched_project_name: str
    matched_project_url: str
    suggested_pitch: str
    discovered_at: str
    status: str = "new"  # new | replied | dismissed

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def pick_best_portfolio_match(text: str) -> tuple[str, str]:
    """Select Mhide's most relevant live client project for a buyer's request."""
    low = (text or "").lower()
    if any(k in low for k in ("shop", "shopify", "ecom", "store", "product", "checkout", "cart")):
        return "Thus Essentials (eCommerce)", "https://thusessentials.com/"
    if any(k in low for k in ("book", "booking", "transport", "fleet", "hotel", "service", "appointment")):
        return "Limo Group (Booking & Services)", "https://limogroup.ng/"
    if any(k in low for k in ("beauty", "fashion", "brand", "luxury", "salon", "spa", "lifestyle")):
        return "Olaverve (Brand Storefront)", "https://olaverve.co.za/"
    return "Fam Designs LLC (Business Site)", "https://famdesignsllc.com/"


def build_radar_pitch(title: str, snippet: str) -> tuple[str, str, str]:
    """Generate a concise, human, non-spammy first reply for a live hiring post."""
    combined = f"{title} {snippet}"
    proj_name, proj_url = pick_best_portfolio_match(combined)
    clean_title = re.sub(r"^\s*\[hiring\]\s*", "", (title or "").strip(), flags=re.I)
    clean_title = re.sub(r"\s*:\s*r/\w+.*$", "", clean_title, flags=re.I).strip()
    short_topic = clean_title[:72] if clean_title else "your website project"

    is_app_req = any(k in combined.lower() for k in ("ios", "swift", "mobile app", "iphone app", "android app", "app developer"))
    role_line = (
        "I'm Mhide, an independent web & native iOS/mobile app developer (SwiftUI + full-stack web)"
        if is_app_req
        else "I'm Mhide, an independent web & mobile app developer and I build fast, custom sites end-to-end (design + build + mobile)"
    )
    pitch = (
        f"Hey — saw your post about {short_topic}. {role_line}.\n\n"
        f"Here's a recent live build closest to what you need: {proj_url} ({proj_name}), "
        f"plus my full portfolio at https://mhidedev.netlify.app/.\n\n"
        f"Happy to share a quick scope, timeline, and flat price if you want to send over a few details."
    )
    return proj_name, proj_url, pitch


def list_radar_opportunities(db: Session, *, include_dismissed: bool = False) -> list[dict[str, Any]]:
    raw = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    if not isinstance(raw, list):
        return []
    items = [item for item in raw if isinstance(item, dict) and item.get("url")]
    if not include_dismissed:
        items = [item for item in items if item.get("status") != "dismissed"]
    return items


def update_radar_opportunity_status(db: Session, opp_id: str, status: str) -> bool:
    raw = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    if not isinstance(raw, list):
        return False
    updated = False
    for item in raw:
        if isinstance(item, dict) and item.get("id") == opp_id:
            item["status"] = status
            updated = True
            break
    if updated:
        set_runtime_setting(db, RADAR_SETTING_KEY, raw)
    return updated


async def run_buyer_radar_scan(
    db: Session,
    *,
    settings: Settings | None = None,
    notify_telegram: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Scan Brave Search for fresh posts from buyers actively hiring a web developer."""
    cfg = settings or get_settings()
    api_key = (cfg.search_api_key or "").strip()
    if not api_key or cfg.search_api_provider != "brave":
        return {"scanned": 0, "new_found": 0, "total_stored": len(list_radar_opportunities(db)), "note": "Brave key not configured"}

    existing = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    if not isinstance(existing, list):
        existing = []
    seen_urls = {str(x.get("url") or "").strip().lower() for x in existing if isinstance(x, dict)}

    headers = {
        "Accept": "application/json",
        "X-Subscription-Token": api_key,
    }
    now_iso = datetime.now(timezone.utc).isoformat()
    new_items: list[dict[str, Any]] = []
    scanned = 0

    async with httpx.AsyncClient(timeout=12.0, transport=transport) as client:
        for source_label, query in _RADAR_QUERIES:
            try:
                resp = await client.get(
                    "https://api.search.brave.com/res/v1/web/search",
                    headers=headers,
                    params={"q": query, "count": 8, "freshness": "pw"},
                )
                if resp.status_code != 200:
                    continue
                data = resp.json()
            except Exception as exc:
                logger.debug("Buyer radar query failed (%s): %s", source_label, exc)
                continue

            results = ((data.get("web") or {}).get("results")) or []
            for item in results:
                scanned += 1
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("description") or "").strip()
                if not url or not title:
                    continue
                if url.lower() in seen_urls:
                    continue
                # Filter out other freelancers advertising themselves
                if _FOR_HIRE_RE.search(f"{title} {snippet}"):
                    continue

                budget_match = _BUDGET_RE.search(f"{title} {snippet}")
                budget_hint = budget_match.group(0).strip() if budget_match else None
                proj_name, proj_url, pitch = build_radar_pitch(title, snippet)
                opp_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]

                opp = RadarOpportunity(
                    id=opp_id,
                    title=title[:140],
                    url=url,
                    source=source_label,
                    snippet=snippet[:280],
                    budget_hint=budget_hint,
                    matched_project_name=proj_name,
                    matched_project_url=proj_url,
                    suggested_pitch=pitch,
                    discovered_at=now_iso,
                ).to_dict()
                new_items.append(opp)
                seen_urls.add(url.lower())

    if new_items:
        merged = (new_items + existing)[:40]
        set_runtime_setting(db, RADAR_SETTING_KEY, merged)

        if notify_telegram and cfg.app_env != "test" and cfg.telegram_bot_token.strip():
            top = new_items[0]
            budget_line = f"💰 Budget hint: {top['budget_hint']}\n" if top.get("budget_hint") else ""
            msg = (
                f"🎯 LIVE BUYER HIRING NOW ({len(new_items)} new)\n"
                f"📌 {top['title']}\n"
                f"🌐 {top['source']}\n"
                f"{budget_line}"
                f"🔗 {top['url']}\n\n"
                f"Tap Prospectra iOS → Radar to copy your tailored pitch & reply first!"
            )
            try:
                send_telegram_message(db, msg, settings=cfg)
            except Exception:
                pass

    return {
        "scanned": scanned,
        "new_found": len(new_items),
        "total_stored": len(list_radar_opportunities(db)),
    }
