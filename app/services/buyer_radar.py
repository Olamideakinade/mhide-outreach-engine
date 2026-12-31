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

_EXPANSION_RADAR_STREAMS: tuple[tuple[str, str, str], ...] = (
    (
        "web3_builder",
        "ETHGlobal & Devfolio Hackathon Winners",
        '(site:ethglobal.com/showcase OR site:devfolio.co/projects OR site:dorahacks.io/buidl) ("winner" OR "finalist" OR "grant" OR "DeFi" OR "protocol" OR "wallet" OR "onchain")',
    ),
    (
        "web3_builder",
        "Web3 Protocols on Linktree / Notion Only",
        '(site:linktr.ee OR site:notion.site) ("DeFi" OR "Web3" OR "DAO" OR "onchain" OR "dApp" OR "smart contract") ("Discord" OR "Telegram" OR "Docs")',
    ),
    (
        "linktree_brand",
        "High-Ticket Brands Running on Linktree / Beacons",
        '(site:linktr.ee OR site:beacons.ai OR site:bio.site) ("Book Appointment" OR "Price List" OR "Bridal" OR "Med Spa" OR "Auto Detailing" OR "Pilates" OR "Catering" OR "Interior Design") ("WhatsApp" OR "Booking")',
    ),
    (
        "linktree_brand",
        "Instagram / Etsy Shops Outgrowing Bio Links",
        '(site:linktr.ee OR site:beacons.ai) ("Custom Orders" OR "Shop on Etsy" OR "DM to order" OR "Book via WhatsApp") ("Studio" OR "Salon" OR "Boutique" OR "Bakery" OR "Decor")',
    ),
    (
        "indie_mvp",
        "Show HN & Indie Founders Shipping MVPs",
        '(site:news.ycombinator.com "Show HN:" OR site:indiehackers.com/product) ("waitlist" OR "beta" OR "MVP" OR "feedback" OR "landing page" OR "iOS app coming soon")',
    ),
)

_WEB3_SPAM_RE = re.compile(
    r"\b(?:free\s+airdrop|claim\s+now|100x|1000x|pump\.fun|memecoin|presale\s+live|giveaway|seed\s+phrase)\b",
    re.I,
)
_LINKTREE_CREATOR_SKIP_RE = re.compile(
    r"\b(?:onlyfans|fansly|patreon|twitch\.tv|gamer|streamer|cosplay|nsfw|18\+|affiliate\s+links|my\s+amazon)\b",
    re.I,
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
    category: str = "WEB"  # WEB | MOBILE APP | NEW COMPANY | WEB3 | LINKTREE / BIO | STARTUP MVP
    signal_type: str = "hiring_post"  # hiring_post | new_company | web3_builder | linktree_brand | indie_mvp
    country_code: str = "GLOBAL"
    preferred_channel: str = "Direct Reply"
    founder_name: str | None = None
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


def is_valid_expansion_radar_item(signal_type: str, url: str, title: str, snippet: str) -> bool:
    """Validate non-spam Web3 builder, Linktree-only brand, Indie MVP, and New Company items."""
    from urllib.parse import urlparse

    u = (url or "").strip()
    if not u or not (title or "").strip():
        return False
    combined = f"{title or ''} {snippet or ''}"
    try:
        host = (urlparse(u).hostname or "").lower().removeprefix("www.")
    except Exception:
        return False

    if signal_type == "new_company":
        return True
    if signal_type == "web3_builder":
        if _WEB3_SPAM_RE.search(combined):
            return False
        allowed = ("ethglobal.com", "devfolio.co", "dorahacks.io", "linktr.ee", "notion.site", "github.com", "x.com")
        return any(host == d or host.endswith(f".{d}") for d in allowed)
    if signal_type == "linktree_brand":
        if _LINKTREE_CREATOR_SKIP_RE.search(combined):
            return False
        allowed = ("linktr.ee", "beacons.ai", "bio.site", "carrd.co")
        if not any(host == d or host.endswith(f".{d}") for d in allowed):
            return False
        return bool(
            re.search(
                r"\b(?:book|appointment|price|salon|spa|clinic|detailing|pilates|bridal|wedding|catering|studio|design|order|whatsapp|shop|boutique)\b",
                combined,
                re.I,
            )
        )
    if signal_type == "indie_mvp":
        if _FOR_HIRE_RE.search(combined) and "show hn" not in combined.lower():
            return False
        allowed = ("news.ycombinator.com", "indiehackers.com", "producthunt.com", "betalist.com")
        return any(host == d or host.endswith(f".{d}") for d in allowed)
    return False


def build_expansion_radar_pitch(signal_type: str, title: str, snippet: str) -> tuple[str, str, str, str, str]:
    """Return (category, preferred_channel, matched_project_name, matched_project_url, pitch)."""
    clean_title = re.split(r"\s+[-|–—:]\s+", (title or "").strip(), maxsplit=1)[0].strip()[:68] or "your project"
    proj_name, proj_url = pick_best_portfolio_match(f"{title} {snippet}")

    if signal_type == "web3_builder":
        pitch = (
            f"Hey — checked out {clean_title}. Strong concept on the protocol/product side.\n\n"
            f"I'm Mhide, an independent web & native iOS (SwiftUI) developer — I help Web3/hackathon teams turn rough docs, Notion/Linktree hubs, or MVP UIs into a crisp launch site, dApp frontend, or mobile companion app fast.\n\n"
            f"Open to me sketching 2 quick UI/landing-page ideas for {clean_title} before your next milestone?"
        )
        return "WEB3", "X / Telegram / Discord", proj_name, proj_url, pitch

    if signal_type == "linktree_brand":
        clean_brand = re.sub(r"^@", "", clean_title).replace("Linktree", "").strip(" -|·") or "your brand"
        pitch = (
            f"Hi {clean_brand} team — saw you're running bookings and links through a bio page right now.\n\n"
            f"A dedicated branded site lets clients browse your services, pricing, and work in one clean place (and convert paid/social clicks way better) while keeping your existing WhatsApp or booking link.\n\n"
            f"I'm Mhide, an independent web developer. I could put together a quick homepage concept tailored to {clean_brand} — open to taking a look?"
        )
        return "LINKTREE / BIO", "Instagram / WhatsApp DM", proj_name, proj_url, pitch

    # indie_mvp
    clean_prod = re.sub(r"^show\s+hn\s*:\s*", "", clean_title, flags=re.I).strip() or clean_title
    pitch = (
        f"Hey — saw your launch of {clean_prod}. Really practical problem to tackle.\n\n"
        f"I'm Mhide, an independent web & native iOS (SwiftUI) developer. If you want an extra pair of hands polishing conversion flow on the landing page or shipping a clean native iOS companion app alongside your web MVP, I'd be glad to share 2 concrete ideas.\n\n"
        f"Worth sending over a quick note?"
    )
    return "STARTUP MVP", "Founder DM / Email", proj_name, proj_url, pitch


def _is_stored_radar_item_valid(item: dict[str, Any]) -> bool:
    sig = str(item.get("signal_type") or "hiring_post").strip().lower()
    u = str(item.get("url") or "")
    t = str(item.get("title") or "")
    s = str(item.get("snippet") or "")
    if sig == "hiring_post":
        return is_genuine_buyer_hiring_post(u, t, s)
    return is_valid_expansion_radar_item(sig, u, t, s)


def list_radar_opportunities(
    db: Session,
    *,
    include_dismissed: bool = False,
    signal_type: str | None = None,
) -> list[dict[str, Any]]:
    raw = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    if not isinstance(raw, list):
        return []
    items = [
        item
        for item in raw
        if isinstance(item, dict)
        and item.get("url")
        and _is_stored_radar_item_valid(item)
    ]
    if signal_type and signal_type.strip().lower() not in ("", "all"):
        target = signal_type.strip().lower()
        items = [item for item in items if str(item.get("signal_type") or "hiring_post").lower() == target]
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
        if isinstance(x, dict) and _is_stored_radar_item_valid(x)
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
                    signal_type="hiring_post",
                    country_code="GLOBAL",
                    preferred_channel="Reddit / Forum Reply",
                    contact_email=contact_email,
                ).to_dict()
                new_items.append(opp)
                seen_urls.add(url.lower())

        # Global Outside-the-Box Streams: Web3 Builders, Linktree/Ad Brands, Indie MVPs & Worldwide New Companies
        run_global_expansion = (transport is None and cfg.app_env != "test")
        if run_global_expansion:
            for sig_type, source_label, query in _EXPANSION_RADAR_STREAMS:
                exp_results: list[dict[str, Any]] = []
                if use_brave and not brave_blocked:
                    try:
                        resp = await client.get(
                            "https://api.search.brave.com/res/v1/web/search",
                            headers=headers,
                            params={"q": query, "count": 6},
                        )
                        if resp.status_code == 200:
                            exp_results.extend(((resp.json().get("web") or {}).get("results")) or [])
                        elif resp.status_code in (401, 402, 403, 429):
                            brave_blocked = True
                    except Exception:
                        pass
                if not exp_results:
                    exp_results = await asyncio.to_thread(_search_via_ddgs_sync, query, 6)

                for item in exp_results:
                    scanned += 1
                    url = str(item.get("url") or "").strip()
                    title = str(item.get("title") or "").strip()
                    snippet = str(item.get("description") or "").strip()
                    if not url or not title or url.lower() in seen_urls:
                        continue
                    if not is_valid_expansion_radar_item(sig_type, url, title, snippet):
                        continue
                    em_hits = _RADAR_EMAIL_RE.findall(f"{title} {snippet}")
                    contact_email = em_hits[0].strip().lower() if em_hits else None
                    cat, pref_ch, p_name, p_url, pitch = build_expansion_radar_pitch(sig_type, title, snippet)
                    opp_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
                    new_items.append(
                        RadarOpportunity(
                            id=opp_id,
                            title=title[:140],
                            url=url,
                            source=source_label,
                            snippet=snippet[:280],
                            budget_hint=None,
                            matched_project_name=p_name,
                            matched_project_url=p_url,
                            suggested_pitch=pitch,
                            discovered_at=now_iso,
                            category=cat,
                            signal_type=sig_type,
                            country_code="GLOBAL",
                            preferred_channel=pref_ch,
                            contact_email=contact_email,
                        ).to_dict()
                    )
                    seen_urls.add(url.lower())

            # Worldwide Newly-Registered Companies (UK, France, Norway, Germany, US, UAE, Australia, Singapore, etc.)
            try:
                from app.services.new_company_radar import scan_worldwide_new_companies

                nc_res = await scan_worldwide_new_companies(
                    db,
                    settings=cfg,
                    verify_websites=True,
                    import_to_leads=True,
                    max_candidates=8,
                )
                for nc_item in nc_res.get("radar_entries") or []:
                    u_low = str(nc_item.get("url") or "").strip().lower()
                    if u_low and u_low not in seen_urls:
                        new_items.append(nc_item)
                        seen_urls.add(u_low)
            except Exception as exc:
                logger.warning("Worldwide new-company radar scan warning: %s", exc)

    if new_items:
        merged = (new_items + existing)[:80]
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


async def scan_stream_to_campaign(
    db: Session,
    *,
    signal_type: str,
    campaign_id: int,
    settings: Settings | None = None,
    max_items: int = 16,
    search_fn: Any | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Run one radar stream (web3_builder | linktree_brand | indie_mvp) directly into a Campaign's Leads."""
    import asyncio
    from sqlalchemy import select
    from app.models import DeletedLead, Lead
    from app.services.normalization import normalize_business_name
    from app.services.qualification import apply_unified_qualification

    cfg = settings or get_settings()
    sig = signal_type.strip().lower()
    matching_queries = [q for q in _EXPANSION_RADAR_STREAMS if q[0] == sig]
    if not matching_queries:
        return {"fetched": 0, "inserted": 0, "duplicates_skipped": 0, "radar_added": 0}

    brave_key = str(get_runtime_setting(db, "brave_api_key", "") or cfg.search_api_key or "").strip()
    headers = {"Accept": "application/json", "X-Subscription-Token": brave_key}
    now_iso = datetime.now(timezone.utc).isoformat()
    existing_raw = get_runtime_setting(db, RADAR_SETTING_KEY, [])
    existing = [x for x in existing_raw if isinstance(x, dict)] if isinstance(existing_raw, list) else []
    seen_radar_urls = {str(x.get("url") or "").strip().lower() for x in existing}

    fetched = 0
    inserted = 0
    dupes = 0
    new_radar: list[dict[str, Any]] = []
    brave_blocked = False

    async with httpx.AsyncClient(timeout=12.0, transport=transport) as client:
        for _sig, source_label, query in matching_queries:
            rows: list[dict[str, Any]] = []
            if search_fn is not None:
                rows = await search_fn(query)
            else:
                if brave_key and not brave_blocked:
                    try:
                        resp = await client.get(
                            "https://api.search.brave.com/res/v1/web/search",
                            headers=headers,
                            params={"q": query, "count": 10},
                        )
                        if resp.status_code == 200:
                            rows.extend(((resp.json().get("web") or {}).get("results")) or [])
                        elif resp.status_code in (401, 402, 403, 429):
                            brave_blocked = True
                    except Exception:
                        pass
                if not rows and transport is None and cfg.app_env != "test":
                    rows = await asyncio.to_thread(_search_via_ddgs_sync, query, 10)

            for item in rows:
                if inserted >= max_items:
                    break
                fetched += 1
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("description") or "").strip()
                if not is_valid_expansion_radar_item(sig, url, title, snippet):
                    continue

                opp_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
                src_ref = f"{sig}:{opp_id}"
                clean_title = re.split(r"\s+[-|–—]\s+", title, maxsplit=1)[0].strip()[:110] or title[:110]
                norm = normalize_business_name(clean_title) or clean_title.lower()
                cat, pref_ch, p_name, p_url, pitch = build_expansion_radar_pitch(sig, title, snippet)
                em_hits = _RADAR_EMAIL_RE.findall(f"{title} {snippet}")
                contact_email = em_hits[0].strip().lower() if em_hits else None

                if url.lower() not in seen_radar_urls:
                    new_radar.append(
                        RadarOpportunity(
                            id=opp_id,
                            title=title[:140],
                            url=url,
                            source=source_label,
                            snippet=snippet[:280],
                            budget_hint=None,
                            matched_project_name=p_name,
                            matched_project_url=p_url,
                            suggested_pitch=pitch,
                            discovered_at=now_iso,
                            category=cat,
                            signal_type=sig,
                            country_code="GLOBAL",
                            preferred_channel=pref_ch,
                            contact_email=contact_email,
                        ).to_dict()
                    )
                    seen_radar_urls.add(url.lower())

                del_hit = db.execute(
                    select(DeletedLead.id).where(
                        DeletedLead.source == sig, DeletedLead.source_ref == src_ref
                    ).limit(1)
                ).scalar_one_or_none()
                if del_hit is not None:
                    dupes += 1
                    continue
                exist_lead = db.execute(
                    select(Lead.id).where(
                        Lead.source == sig, Lead.source_ref == src_ref
                    ).limit(1)
                ).scalar_one_or_none()
                if exist_lead is not None:
                    dupes += 1
                    continue

                lead = Lead(
                    campaign_id=campaign_id,
                    business_name=clean_title,
                    normalized_name=norm,
                    niche_key=sig,
                    city="Global",
                    country_code="GL",
                    timezone="UTC",
                    website_url=None,
                    social_url=url,
                    brand_summary=f"{source_label}: {snippet[:220]}",
                    opportunity_type="NO_WEBSITE",
                    identity_status="LIKELY_MATCH",
                    identity_confidence=72,
                    source=sig,
                    source_ref=src_ref,
                    status="new",
                    metadata_json={
                        "signal_type": sig,
                        "preferred_channel": pref_ch,
                        "radar_source": source_label,
                        "radar_url": url,
                        "suggested_pitch": pitch,
                        "website_status": "NO_WEBSITE_FOUND",
                        "website_double_checked": False,
                    },
                )
                db.add(lead)
                db.flush()
                apply_unified_qualification(db, lead)
                inserted += 1

    if new_radar:
        set_runtime_setting(db, RADAR_SETTING_KEY, (new_radar + existing)[:80])
    if inserted:
        db.commit()
    return {
        "fetched": fetched,
        "inserted": inserted,
        "duplicates_skipped": dupes,
        "radar_added": len(new_radar),
    }
