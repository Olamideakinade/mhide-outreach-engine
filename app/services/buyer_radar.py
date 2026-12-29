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
        "Reddit r/forhire & r/hireaprogrammer",
        '(site:reddit.com/r/forhire OR site:reddit.com/r/hireaprogrammer) "[Hiring]" ("web developer" OR "website" OR "web designer" OR "iOS developer" OR "SwiftUI" OR "React Native" OR "Flutter" OR "mobile app")',
    ),
    (
        "Reddit Business & Startups",
        '(site:reddit.com/r/smallbusiness OR site:reddit.com/r/Entrepreneur OR site:reddit.com/r/startups) ("looking for a web developer" OR "need a website" OR "redesign my website" OR "need an app developer" OR "looking for an app developer")',
    ),
    (
        "Mobile App & SaaS Founders",
        '(site:reddit.com/r/shopify OR site:indiehackers.com OR site:reddit.com/r/iOSProgramming OR site:reddit.com/r/reactnative OR site:reddit.com/r/FlutterDev) ("looking for a developer" OR "hire a web developer" OR "hire an iOS developer" OR "build a mobile app" OR "booking app")',
    ),
    (
        "Shopify / WordPress / Webflow Rescue",
        '(site:reddit.com/r/shopify OR site:reddit.com/r/wordpress OR site:reddit.com/r/webflow OR site:reddit.com/r/webdev) ("need help with my website" OR "hire a developer" OR "looking to hire" OR "developer ghosted")',
    ),
    (
        "Founders & Contractors Radar",
        '(site:news.ycombinator.com OR site:indiehackers.com) ("freelance web developer" OR "contract iOS developer" OR "looking for a freelance developer" OR "MVP developer")',
    ),
)

_RADAR_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24})\b")

_FOR_HIRE_RE = re.compile(
    r"\[\s*for\s+hire\s*\]|\bfor\s+hire\b|\bi\s+am\s+an?\s+(?:web|ios|mobile|app|full[- ]?stack)\s+developer\b"
    r"|\bhire\s+freelance\s+(?:web|app|mobile|ios)\s+developer\s+in\b"
    r"|\b(?:ask|show|tell)\s+hn\s*:"
    r"|\btop\s+\d+\s+(?:web|app|mobile)\s+developers\b",
    re.I,
)
_BUYER_HIRING_INTENT_RE = re.compile(
    r"\[\s*hiring\s*\]|\bhiring\s+(?:a|an|freelance|remote|contract|part[- ]time|full[- ]time|web|ios|mobile|app)\b"
    r"|\blooking\s+(?:for|to\s+hire)\s+(?:a|an|some|freelance)?\s*(?:web|website|shopify|wordpress|webflow|ios|swift|swiftui|react\s+native|flutter|mobile|app|frontend|full[- ]?stack|software|mvp)?\s*(?:developer|designer|engineer|agency|freelancer|contractor|builder)\b"
    r"|\bneed\s+(?:a|an|help\s+with\s+my)\s+(?:website|web\s+developer|web\s+designer|mobile\s+app|ios\s+app|app\s+developer|shopify|wordpress|redesign)\b"
    r"|\b(?:redesign|rebuild|build)\s+(?:my|our)\s+(?:website|site|app|mobile\s+app|store)\b"
    r"|\b(?:developer|web\s+designer)\s+(?:needed|wanted|ghosted)\b"
    r"|\bseeking\s+(?:a|an|freelance)\s+(?:web|ios|mobile|app|full[- ]?stack)?\s*developer\b",
    re.I,
)
_ALLOWED_RADAR_HOSTS: tuple[str, ...] = (
    "reddit.com",
    "indiehackers.com",
    "news.ycombinator.com",
    "x.com",
    "twitter.com",
    "threads.net",
    "linkedin.com",
    "wellfound.com",
    "weworkremotely.com",
    "remotive.com",
    "github.com",
)


def is_genuine_buyer_hiring_post(url: str, title: str, snippet: str) -> bool:
    """Ensure radar items are genuine buyer hiring posts on real community/job boards (never agency SEO spam or Ask HN chatter)."""
    from urllib.parse import urlparse

    u = (url or "").strip()
    if not u:
        return False
    try:
        host = (urlparse(u).hostname or "").lower().removeprefix("www.")
    except Exception:
        return False
    if not any(host == d or host.endswith(f".{d}") for d in _ALLOWED_RADAR_HOSTS):
        return False
    combined = f"{title or ''} {snippet or ''}"
    if _FOR_HIRE_RE.search(combined):
        return False
    if not _BUYER_HIRING_INTENT_RE.search(combined):
        return False
    return True
_BUDGET_RE = re.compile(r"(?:[$£€]\s?\d[\d,]*(?:\s*[-–]\s*[$£€]?\d[\d,]*)?k?|\b\d{3,5}\s*(?:usd|gbp|eur)\b)", re.I)
_APP_INTENT_KEYWORDS: tuple[str, ...] = (
    "ios",
    "swift",
    "swiftui",
    "react native",
    "flutter",
    "mobile app",
    "iphone app",
    "android app",
    "app developer",
    "booking app",
    "app store",
)


def classify_radar_category(text: str) -> str:
    """Return 'MOBILE APP' when buyer asks for iOS/Android/mobile app work, else 'WEB'."""
    low = (text or "").lower()
    if any(k in low for k in _APP_INTENT_KEYWORDS):
        return "MOBILE APP"
    return "WEB"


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
    category: str = "WEB"  # WEB | MOBILE APP
    contact_email: str | None = None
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
    """Generate a concise, human, non-spammy first reply for a live web or mobile app hiring post."""
    combined = f"{title} {snippet}"
    proj_name, proj_url = pick_best_portfolio_match(combined)
    clean_title = re.sub(r"^\s*\[hiring\]\s*", "", (title or "").strip(), flags=re.I)
    clean_title = re.sub(r"\s*:\s*r/\w+.*$", "", clean_title, flags=re.I).strip()
    category = classify_radar_category(combined)
    default_topic = "your mobile app build" if category == "MOBILE APP" else "your website project"
    short_topic = clean_title[:74] if clean_title else default_topic

    if category == "MOBILE APP":
        role_line = (
            "I'm Mhide, an independent native iOS (SwiftUI) & full-stack mobile/web app developer "
            "— I handle UI, smooth 60fps animations, backend APIs, and App Store shipping end-to-end"
        )
    else:
        role_line = (
            "I'm Mhide, an independent web & mobile app developer and I design and build fast, "
            "clean custom sites and booking flows end-to-end"
        )
    pitch = (
        f"Hey — saw your post about {short_topic}. {role_line}.\n\n"
        f"Here's a live client build closest to what you're describing: {proj_url} ({proj_name}), "
        f"and my full portfolio is at https://mhidedev.netlify.app/.\n\n"
        f"If you share your core screens/features, I can send back a clear milestone plan, timeline, and flat quote today."
    )
    return proj_name, proj_url, pitch


def list_radar_opportunities(db: Session, *, include_dismissed: bool = False) -> list[dict[str, Any]]:
    raw = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    if not isinstance(raw, list):
        return []
    items = [
        item
        for item in raw
        if isinstance(item, dict)
        and item.get("url")
        and is_genuine_buyer_hiring_post(
            str(item.get("url") or ""),
            str(item.get("title") or ""),
            str(item.get("snippet") or ""),
        )
    ]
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


def _search_via_ddgs_sync(query: str, max_results: int = 8) -> list[dict[str, Any]]:
    """Zero-cost fallback search using deedy5/ddgs (no API key or credit card needed)."""
    try:
        from ddgs import DDGS

        raw = DDGS().text(query, max_results=max_results) or []
        out: list[dict[str, Any]] = []
        for r in raw:
            href = str(r.get("href") or r.get("url") or "").strip()
            title = str(r.get("title") or "").strip()
            desc = str(r.get("body") or r.get("description") or "").strip()
            if href and title:
                out.append({"url": href, "title": title, "description": desc})
        return out
    except Exception as exc:
        logger.debug("DDGS fallback failed: %s", exc)
        return []


async def run_buyer_radar_scan(
    db: Session,
    *,
    settings: Settings | None = None,
    notify_telegram: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Scan Brave Search (with automatic free DDGS fallback) for live web & mobile app buyers."""
    import asyncio

    cfg = settings or get_settings()
    rt_provider = str(get_runtime_setting(db, "search_api_provider", "") or cfg.search_api_provider or "ddgs").strip().lower()
    brave_key = str(get_runtime_setting(db, "brave_api_key", "") or cfg.search_api_key or "").strip()
    yep_key = str(get_runtime_setting(db, "yep_api_key", "") or cfg.yep_api_key or "").strip()
    # Try whichever key is selected first, then automatically fail over to the other saved key, then free DDGS!
    use_yep = bool(yep_key) and (transport is None)
    use_brave = bool(brave_key)
    prefer_yep_first = (rt_provider == "yep" and use_yep) or (use_yep and not use_brave)

    existing_raw = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    if not isinstance(existing_raw, list):
        existing_raw = []
    # Automatically purge any legacy non-buyer junk entries
    existing = [
        x
        for x in existing_raw
        if isinstance(x, dict)
        and is_genuine_buyer_hiring_post(
            str(x.get("url") or ""),
            str(x.get("title") or ""),
            str(x.get("snippet") or ""),
        )
    ]
    if len(existing) != len(existing_raw):
        set_runtime_setting(db, RADAR_SETTING_KEY, existing)
    seen_urls = {str(x.get("url") or "").strip().lower() for x in existing if isinstance(x, dict)}

    headers = {
        "Accept": "application/json",
        "X-Subscription-Token": brave_key,
    }
    now_iso = datetime.now(timezone.utc).isoformat()
    new_items: list[dict[str, Any]] = []
    scanned = 0
    brave_blocked = False

    async with httpx.AsyncClient(timeout=12.0, transport=transport) as client:
        for source_label, query in _RADAR_QUERIES:
            combined_results: list[dict[str, Any]] = []

            async def _try_yep() -> None:
                if not use_yep or transport is not None:
                    return
                try:
                    y_resp = await client.post(
                        "https://platform.yep.com/api/search",
                        headers={"Authorization": f"Bearer {yep_key}", "Content-Type": "application/json"},
                        json={"query": query, "limit": 8},
                    )
                    if y_resp.status_code == 200:
                        y_data = y_resp.json()
                        for r in (y_data.get("results") or y_data.get("data") or []):
                            u = str(r.get("url") or r.get("href") or "").strip()
                            t = str(r.get("title") or "").strip()
                            d = str(r.get("snippet") or r.get("description") or "").strip()
                            if u and t:
                                combined_results.append({"url": u, "title": t, "description": d})
                except Exception as exc:
                    logger.debug("Yep radar query failed: %s", exc)

            async def _try_brave() -> None:
                nonlocal brave_blocked
                if not use_brave or brave_blocked:
                    return
                for freshness in ("pd", "pw"):
                    try:
                        resp = await client.get(
                            "https://api.search.brave.com/res/v1/web/search",
                            headers=headers,
                            params={"q": query, "count": 8, "freshness": freshness},
                        )
                        if resp.status_code in (401, 402, 403, 429):
                            brave_blocked = True
                            break
                        if resp.status_code != 200:
                            continue
                        data = resp.json()
                        batch = ((data.get("web") or {}).get("results")) or []
                        combined_results.extend(batch)
                        if freshness == "pd" and len(batch) >= 3:
                            break
                    except Exception as exc:
                        logger.debug("Buyer radar query failed (%s / %s): %s", source_label, freshness, exc)
                        continue

            if prefer_yep_first:
                await _try_yep()
                if not combined_results:
                    await _try_brave()
            else:
                await _try_brave()
                if not combined_results:
                    await _try_yep()

            # Free zero-cost fallback via DDGS whenever Brave has no credits/key (skipped in mock transport tests)
            if not combined_results and transport is None and cfg.app_env != "test":
                combined_results = await asyncio.to_thread(_search_via_ddgs_sync, query, 8)

            for item in combined_results:
                scanned += 1
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("description") or "").strip()
                if not url or not title:
                    continue
                if url.lower() in seen_urls:
                    continue
                # Strict buyer hiring filter (blocks freelancer SEO sites, Ask HN chatter, and [For Hire] posts)
                if not is_genuine_buyer_hiring_post(url, title, snippet):
                    continue

                budget_match = _BUDGET_RE.search(f"{title} {snippet}")
                budget_hint = budget_match.group(0).strip() if budget_match else None
                em_hits = _RADAR_EMAIL_RE.findall(f"{title} {snippet}")
                contact_email = em_hits[0].strip().lower() if em_hits else None
                category = classify_radar_category(f"{title} {snippet}")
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
                    category=category,
                    contact_email=contact_email,
                ).to_dict()
                new_items.append(opp)
                seen_urls.add(url.lower())

    if new_items:
        merged = (new_items + existing)[:50]
        set_runtime_setting(db, RADAR_SETTING_KEY, merged)

        if notify_telegram and cfg.app_env != "test" and cfg.telegram_bot_token.strip():
            top = new_items[0]
            cat_badge = "📱 MOBILE APP" if top.get("category") == "MOBILE APP" else "🌐 WEBSITE"
            budget_line = f"💰 Budget hint: {top['budget_hint']}\n" if top.get("budget_hint") else ""
            msg = (
                f"🎯 LIVE BUYER HIRING NOW ({len(new_items)} new · {cat_badge})\n"
                f"📌 {top['title']}\n"
                f"🔎 {top['source']}\n"
                f"{budget_line}"
                f"🔗 {top['url']}\n\n"
                f"Open Prospectra iOS → Radar to copy your tailored pitch & reply first!"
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
