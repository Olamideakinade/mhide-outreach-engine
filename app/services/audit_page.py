"""Auto-hosted personalized 1-page Website Audit & Teardown pages (/audit/{lead_id})."""

from __future__ import annotations

import html
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.models import Lead, SendLog, WebsiteAudit
from app.services.telegram_notifier import send_telegram_message


def build_public_audit_url(lead_id: int, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    base = (cfg.public_base_url or cfg.cloud_sync_url or "https://mhide-outreach-engine.onrender.com").strip().rstrip("/")
    return f"{base}/audit/{lead_id}"


def _derive_findings_and_fixes(lead: Lead, audit: WebsiteAudit | None) -> tuple[list[str], list[tuple[str, str]]]:
    findings: list[str] = []
    meta = lead.metadata_json or {}

    if audit and audit.reasons_json:
        for r in audit.reasons_json[:4]:
            text = str(r).strip()
            if text and "verify speed" not in text.lower() and "automated" not in text.lower():
                findings.append(text)

    pain_signals = meta.get("review_pain_signals") or []
    for p in pain_signals[:2]:
        if str(p) not in findings:
            findings.append(str(p))

    if not findings:
        if not lead.website_url:
            findings = [
                f"No dedicated standalone website found for {lead.business_name} in {lead.city}.",
                "Local searchers comparing options have no single place to view services, trust signals, and pricing.",
                "Adding a fast mobile-first site with direct enquiry/WhatsApp booking captures high-intent visitors.",
            ]
        else:
            findings = [
                "First-impression clarity and mobile call-to-action hierarchy can be sharpened for faster enquiries.",
                "Service details and direct booking/quote paths can be streamlined so visitors take action in 1 tap.",
                "Page speed and modern visual trust signals can be upgraded to match top local competitors.",
            ]

    niche_label = (lead.niche_key or "local business").replace("_", " ")
    if not lead.website_url:
        fixes = [
            ("Custom Mobile-First Business Website", f"Built specifically for {lead.business_name} to showcase your {niche_label} services clearly on phones and desktop."),
            ("1-Tap Enquiry & WhatsApp / Call Flow", "Make it effortless for new clients in " + lead.city + " to request a quote or book without friction."),
            ("Local Google Visibility & Trust Signals", "Fast-loading architecture, clean service pages, and prominent customer reviews ready for Google Search."),
        ]
    else:
        fixes = [
            ("Sharper Hero & Instant Credibility", "Clear headline, services overview, and trust proof visible immediately above the fold on mobile."),
            ("Frictionless Quote & Booking Path", "Streamlined contact/booking flow so visitors never bounce trying to figure out how to reach you."),
            ("Optional Branded iOS / Mobile Client App", f"For repeat clients in {lead.city}, I also build lightweight branded mobile booking & loyalty apps alongside your website."),
        ]

    return findings[:4], fixes


def record_audit_page_view(db: Session, lead: Lead, *, settings: Settings | None = None) -> int:
    """Increment real prospect view count and fire an instant Telegram alert on first/repeat views."""
    cfg = settings or get_settings()
    meta = dict(lead.metadata_json or {})
    views = int(meta.get("audit_page_views") or 0) + 1
    meta["audit_page_views"] = views
    meta["last_audit_view_at"] = datetime.now(timezone.utc).isoformat()
    lead.metadata_json = meta

    db.add(
        SendLog(
            lead_id=lead.id,
            log_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            event_type="audit_view",
            detail=f"{lead.business_name} ({lead.city}) viewed live Audit Page (#{views})",
        )
    )
    db.commit()

    if cfg.app_env != "test" and cfg.telegram_bot_token.strip() and views <= 3:
        try:
            send_telegram_message(
                db,
                (
                    f"🔥 HOT SIGNAL: {lead.business_name} ({lead.city}) just opened their Live Audit Page! "
                    f"(View #{views})\n"
                    f"Follow up right now while you're top of mind!"
                ),
                settings=cfg,
            )
        except Exception:
            pass
    return views


def render_public_audit_html(db: Session, lead: Lead, *, settings: Settings | None = None) -> str:
    """Render a sleek, dark obsidian + electric cobalt 1-page personalized audit report."""
    cfg = settings or get_settings()
    audit = db.execute(
        select(WebsiteAudit).where(WebsiteAudit.lead_id == lead.id)
    ).scalar_one_or_none()
    findings, fixes = _derive_findings_and_fixes(lead, audit)
    meta = lead.metadata_json or {}

    biz = html.escape(lead.business_name)
    city = html.escape(f"{lead.city}, {lead.countryCode}" if hasattr(lead, "countryCode") else f"{lead.city}, {lead.country_code}")
    niche = html.escape((lead.niche_key or "Business").replace("_", " ").title())
    site_label = html.escape(lead.website_url or "No standalone website detected")
    rating = meta.get("google_rating")
    reviews = meta.get("google_review_count")
    rating_badge = (
        f'<span class="pill pill-amber">★ {rating:.1f} ({reviews} reviews)</span>'
        if isinstance(rating, (int, float)) and reviews
        else ""
    )

    findings_html = "".join(
        f'<li><span class="dot"></span><span>{html.escape(f)}</span></li>'
        for f in findings
    )
    fixes_html = "".join(
        f'<div class="fix-card"><div class="fix-num">0{i+1}</div><div><h4>{html.escape(title)}</h4><p>{html.escape(desc)}</p></div></div>'
        for i, (title, desc) in enumerate(fixes)
    )

    sender_email = html.escape(cfg.sender_email or "mhide.dev@gmail.com")
    mailto_subject = quote(f"Quick chat about {lead.business_name}'s website")
    mailto_url = f"mailto:{sender_email}?subject={mailto_subject}"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Website Audit for {biz} — Prepared by Mhide</title>
  <style>
    :root {{
      --bg: #08090d;
      --surface: #12151e;
      --surface2: #1a1e2b;
      --cobalt: #2f7bff;
      --ice: #38bdf8;
      --emerald: #10b981;
      --amber: #f59e0b;
      --text: #f8fafc;
      --muted: #8e96a8;
      --border: rgba(255,255,255,0.09);
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Segoe UI", Roboto, sans-serif;
      background: radial-gradient(circle at top, rgba(47,123,255,0.16), transparent 45%), var(--bg);
      color: var(--text);
      line-height: 1.55;
      padding: 28px 16px 64px;
    }}
    .wrap {{ max-width: 740px; margin: 0 auto; display: flex; flex-direction: column; gap: 20px; }}
    .topbar {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; }}
    .brand {{ font-weight: 800; letter-spacing: 0.14em; font-size: 13px; color: var(--ice); text-transform: uppercase; }}
    .hero {{
      background: linear-gradient(145deg, rgba(47,123,255,0.14), rgba(18,21,30,0.96));
      border: 1px solid rgba(56,189,248,0.25);
      border-radius: 24px;
      padding: 28px;
      box-shadow: 0 20px 50px rgba(0,0,0,0.45);
    }}
    .pills {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }}
    .pill {{
      font-size: 11px; font-weight: 700; letter-spacing: 0.04em;
      padding: 5px 11px; border-radius: 999px;
      background: rgba(47,123,255,0.16); color: var(--ice); border: 1px solid rgba(56,189,248,0.28);
    }}
    .pill-amber {{ background: rgba(245,158,11,0.14); color: var(--amber); border-color: rgba(245,158,11,0.3); }}
    h1 {{ font-size: clamp(24px, 4.5vw, 34px); font-weight: 800; letter-spacing: -0.02em; margin-bottom: 8px; }}
    .sub {{ color: var(--muted); font-size: 14.5px; }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 22px;
      padding: 24px;
    }}
    h2 {{ font-size: 17px; font-weight: 700; margin-bottom: 14px; }}
    ul.findings {{ list-style: none; display: flex; flex-direction: column; gap: 11px; }}
    ul.findings li {{ display: flex; align-items: flex-start; gap: 10px; font-size: 14.5px; color: #e2e8f0; }}
    .dot {{ width: 8px; height: 8px; border-radius: 50%; background: var(--cobalt); margin-top: 8px; flex-shrink: 0; }}
    .fixes {{ display: flex; flex-direction: column; gap: 12px; }}
    .fix-card {{
      display: flex; gap: 14px; align-items: flex-start;
      background: var(--surface2); border: 1px solid var(--border);
      border-radius: 16px; padding: 15px;
    }}
    .fix-num {{
      font-weight: 800; font-size: 13px; color: var(--ice);
      background: rgba(47,123,255,0.18); padding: 6px 10px; border-radius: 10px;
    }}
    .fix-card h4 {{ font-size: 15px; font-weight: 700; margin-bottom: 3px; }}
    .fix-card p {{ font-size: 13.5px; color: var(--muted); }}
    .portfolio {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }}
    .port-link {{
      display: block; text-decoration: none; color: var(--text);
      background: var(--surface2); border: 1px solid var(--border);
      border-radius: 14px; padding: 12px 14px; font-size: 13px; font-weight: 600;
    }}
    .port-link span {{ display: block; font-size: 11.5px; color: var(--muted); font-weight: 500; margin-top: 2px; }}
    .cta-box {{
      background: linear-gradient(135deg, rgba(16,185,129,0.14), rgba(47,123,255,0.14));
      border: 1px solid rgba(16,185,129,0.3);
      border-radius: 22px; padding: 24px; text-align: center;
    }}
    .cta-row {{ display: flex; flex-wrap: wrap; gap: 10px; justify-content: center; margin-top: 16px; }}
    .btn {{
      display: inline-block; text-decoration: none; font-weight: 700; font-size: 14px;
      padding: 13px 22px; border-radius: 999px;
    }}
    .btn-primary {{ background: linear-gradient(90deg, var(--cobalt), var(--ice)); color: #fff; }}
    .btn-ghost {{ background: rgba(255,255,255,0.08); color: #fff; border: 1px solid var(--border); }}
    .foot {{ text-align: center; font-size: 12px; color: var(--muted); margin-top: 6px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="topbar">
      <div class="brand">WEB &amp; APP AUDIT · PREPARED BY MHIDE</div>
      <div class="pill">Websites · iOS · Android</div>
    </div>

    <div class="hero">
      <div class="pills">
        <span class="pill">{niche}</span>
        <span class="pill">{city}</span>
        {rating_badge}
      </div>
      <h1>Quick Website Review for {biz}</h1>
      <p class="sub">Current web presence reviewed: <strong>{site_label}</strong></p>
    </div>

    <div class="card">
      <h2>What Stood Out</h2>
      <ul class="findings">{findings_html}</ul>
    </div>

    <div class="card">
      <h2>3 Practical Upgrades I Can Build for You</h2>
      <div class="fixes">{fixes_html}</div>
    </div>

    <div class="card">
      <h2>Recent Live Client Builds</h2>
      <div class="portfolio">
        <a class="port-link" href="https://thusessentials.com/" target="_blank" rel="noopener">Thus Essentials <span>eCommerce Store</span></a>
        <a class="port-link" href="https://olaverve.co.za/" target="_blank" rel="noopener">Olaverve <span>Brand Storefront</span></a>
        <a class="port-link" href="https://limogroup.ng/" target="_blank" rel="noopener">Limo Group <span>Booking &amp; Fleet</span></a>
        <a class="port-link" href="https://famdesignsllc.com/" target="_blank" rel="noopener">Fam Designs LLC <span>Business Website</span></a>
      </div>
    </div>

    <div class="cta-box">
      <h2>Want to see how this could look for {biz}?</h2>
      <p class="sub">No pushy agency retainers — direct work with an independent web &amp; mobile app developer.</p>
      <div class="cta-row">
        <a class="btn btn-primary" href="{mailto_url}">Email Mhide Directly</a>
        <a class="btn btn-ghost" href="https://mhidedev.netlify.app/" target="_blank" rel="noopener">View Full Portfolio</a>
      </div>
    </div>

    <div class="foot">Prepared specifically for {biz} · Mhide (Web &amp; Mobile App Developer) · {sender_email}</div>
  </div>
</body>
</html>"""
