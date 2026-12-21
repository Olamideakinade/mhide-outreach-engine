"""Convincing, industry-tailored live homepage mockup generator & view tracker."""

from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

import httpx

from app.config import Settings, get_settings
from app.models import Lead
from app.presets import get_niche_preset
from app.services.copywriter import infer_business_specialty

logger = logging.getLogger(__name__)


def build_lead_preview_slug(lead: Lead) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (lead.business_name or "business").lower()).strip("-")
    slug = slug[:44] or "preview"
    return f"{lead.id}-{slug}"


def build_lead_preview_url(lead: Lead, settings: Settings | None = None) -> str:
    cfg = settings or get_settings()
    base = (cfg.public_base_url or "https://mhide-outreach-engine.onrender.com").strip().rstrip("/")
    return f"{base}/p/{build_lead_preview_slug(lead)}"


# Curated agency-grade visual design themes matched to each real business specialty
_THEMES: dict[str, dict[str, str]] = {
    "medical_dental": {
        "bg": "#f8fafb",
        "surface": "#ffffff",
        "ink": "#0f2430",
        "muted": "#526673",
        "accent": "#0e6b73",
        "accent_soft": "#e6f4f5",
        "hero_bg": "linear-gradient(135deg, #0b3942 0%, #125c68 55%, #1c7c85 100%)",
        "hero_ink": "#ffffff",
        "font_display": "'Playfair Display', Georgia, serif",
        "cta_label": "Book an Appointment",
        "badge": "Accepting New Patients",
    },
    "beauty_spa": {
        "bg": "#fbf8f5",
        "surface": "#ffffff",
        "ink": "#241918",
        "muted": "#6d5b57",
        "accent": "#9f6b43",
        "accent_soft": "#f6ece3",
        "hero_bg": "linear-gradient(135deg, #2d1e1c 0%, #4d322b 58%, #7a523e 100%)",
        "hero_ink": "#fffaf5",
        "font_display": "'Playfair Display', Georgia, serif",
        "cta_label": "Book Your Visit",
        "badge": "Luxury Care & Treatments",
    },
    "barber": {
        "bg": "#111214",
        "surface": "#1a1c20",
        "ink": "#f4f4f5",
        "muted": "#a1a1aa",
        "accent": "#d4a359",
        "accent_soft": "rgba(212,163,89,0.14)",
        "hero_bg": "linear-gradient(135deg, #0c0d0f 0%, #1d1a16 60%, #2d2418 100%)",
        "hero_ink": "#fafafa",
        "font_display": "'Plus Jakarta Sans', -apple-system, sans-serif",
        "cta_label": "Book a Chair",
        "badge": "Precision Cuts & Grooming",
    },
    "fitness": {
        "bg": "#0b0f17",
        "surface": "#131a27",
        "ink": "#f8fafc",
        "muted": "#94a3b8",
        "accent": "#f97316",
        "accent_soft": "rgba(249,115,22,0.15)",
        "hero_bg": "linear-gradient(135deg, #0f172a 0%, #1e1b2e 55%, #3b1c14 100%)",
        "hero_ink": "#ffffff",
        "font_display": "'Plus Jakarta Sans', -apple-system, sans-serif",
        "cta_label": "Claim First Trial Session",
        "badge": "Coach-Led Local Training",
    },
    "professional": {
        "bg": "#f8f9fb",
        "surface": "#ffffff",
        "ink": "#101b2d",
        "muted": "#526074",
        "accent": "#1e40af",
        "accent_soft": "#e8eeff",
        "hero_bg": "linear-gradient(135deg, #0c182c 0%, #162b4d 58%, #1e3a6e 100%)",
        "hero_ink": "#ffffff",
        "font_display": "'Playfair Display', Georgia, serif",
        "cta_label": "Schedule a Consultation",
        "badge": "Trusted Local Advisors",
    },
    "trades": {
        "bg": "#f7f8fa",
        "surface": "#ffffff",
        "ink": "#131b26",
        "muted": "#546172",
        "accent": "#d97706",
        "accent_soft": "#fef3c7",
        "hero_bg": "linear-gradient(135deg, #111827 0%, #1f2937 60%, #374151 100%)",
        "hero_ink": "#ffffff",
        "font_display": "'Plus Jakarta Sans', -apple-system, sans-serif",
        "cta_label": "Request a Free Estimate",
        "badge": "Licensed & Insured Local Pros",
    },
    "design_hospitality": {
        "bg": "#f5f2ed",
        "surface": "#ffffff",
        "ink": "#1c1917",
        "muted": "#665e57",
        "accent": "#7c5836",
        "accent_soft": "#ede6dc",
        "hero_bg": "linear-gradient(135deg, #1c1917 0%, #342c26 60%, #524236 100%)",
        "hero_ink": "#faf8f5",
        "font_display": "'Playfair Display', Georgia, serif",
        "cta_label": "Start an Inquiry",
        "badge": "Tailored Local Experience",
    },
}


def _pick_theme_key(specialty: str, niche_key: str) -> str:
    low = f"{specialty} {niche_key}".lower()
    if any(k in low for k in ("barber", "kutting", "fade")):
        return "barber"
    if any(k in low for k in ("dent", "orthodont", "allergy", "asthma", "medical", "clinic", "physio", "polyclinic")):
        return "medical_dental"
    if any(k in low for k in ("nail", "tan", "salon", "spa", "beauty", "aesthetic", "hair")):
        return "beauty_spa"
    if any(k in low for k in ("gym", "fitness", "boot camp", "pilates", "yoga", "weightlift")):
        return "fitness"
    if any(k in low for k in ("roof", "plumb", "hvac", "contract", "builder", "heating")):
        return "trades"
    if any(k in low for k in ("interior", "architect", "hotel", "restaurant")):
        return "design_hospitality"
    return "professional"


def _default_spec_for_lead(lead: Lead, specialty: str, theme: dict[str, str]) -> dict[str, Any]:
    brand = lead.business_name.strip()
    city = lead.city.strip()
    low = f"{specialty} {lead.niche_key}".lower()

    if "barber" in low:
        services = [
            ("Signature Haircuts & Fades", "Sharp, tailored cuts styled to match your hair texture and personal look."),
            ("Beard Shaping & Hot Towel", "Clean razor lineups, steam towel finish, and conditioning beard care."),
            ("Salon Styling & Treatments", "Full wash, precision styling, and restorative scalp care for every client."),
            ("Easy Walk-In & Appointment Booking", "Check live availability and reserve your preferred barber in seconds."),
        ]
        headline = f"Sharp Cuts & Classic Grooming in {city}"
        sub = f"{brand} brings precision barbering, styling, and relaxed neighborhood hospitality together under one roof in {city}."
        faqs = [
            ("Do I need to book ahead or do you take walk-ins?", f"Both are welcome at {brand} — online booking simply guarantees your preferred time slot with zero wait."),
            ("Where are you located in " + city + "?", f"We're conveniently located in {city}" + (f" at {lead.address}." if lead.address else " with easy nearby parking.")),
        ]
    elif "allergy" in low or "asthma" in low or "medical" in low or "clinic" in low:
        services = [
            ("Comprehensive Diagnostic Testing", "Accurate evaluations to identify root triggers and build a clear care plan."),
            ("Personalized Treatment Plans", "Evidence-based ongoing care tailored for both adults and children."),
            ("Preventive & Seasonal Relief", "Proactive symptom management so you stay comfortable year-round."),
            ("Fast Online Patient Check-In", "Simple mobile appointment requests and clear pre-visit guidance."),
        ]
        headline = f"Compassionate, Thorough Medical Care in {city}"
        sub = f"At {brand}, patients in {city} get attentive specialists, clear answers, and effortless online appointment scheduling."
        faqs = [
            ("How do I schedule a first visit?", f"Use the quick appointment request form below and our {brand} care coordinator will confirm your time."),
            ("Do you see both new and returning patients?", "Yes — new patients can request an initial consultation directly online in under a minute."),
        ]
    elif "dent" in low or "orthodont" in low:
        services = [
            ("Preventive Exams & Cleanings", "Gentle checkups, digital imaging, and thorough hygiene visits for every age."),
            ("Cosmetic Dentistry & Whitening", "Natural-looking smile enhancements designed around your goals and comfort."),
            ("Restorative Care & Implants", "Durable crowns, fillings, and tooth replacement built to feel completely natural."),
            ("Same-Week Appointments", "Clear scheduling and fast support when urgent dental concerns come up."),
        ]
        headline = f"Modern, Gentle Dental Care for {city} Families"
        sub = f"{brand} combines attentive clinical care with a calm, transparent patient experience right here in {city}."
        faqs = [
            ("Are you accepting new patients?", f"Yes! {brand} welcomes new patients of all ages with straightforward online booking."),
            ("How long does a first visit take?", "Most initial exams and cleanings take about 60 minutes with full time to answer your questions."),
        ]
    elif "tan" in low:
        services = [
            ("Custom UV & Sunless Tanning", "Even, natural-looking bronze tones calibrated to your exact skin type."),
            ("Organic Airbrush Spray Tans", "Streak-free, quick-dry formulas for weddings, vacations, and everyday glow."),
            ("Flexible Memberships & Packages", "Transparent session pricing with no confusing fine print."),
            ("Skin Prep & Aftercare Essentials", "Curated moisturizers and extenders to keep your color radiant longer."),
        ]
        headline = f"Effortless, Natural-Looking Glow in {city}"
        sub = f"{brand} delivers clean equipment, custom spray tans, and quick online session booking in {city}."
        faqs = [
            ("How should I prep before a spray tan?", "Exfoliate gently the evening before and arrive with clean, lotion-free skin for the smoothest finish."),
            ("Can I reserve a session online?", f"Yes — book your preferred package or walk in at {brand} in {city}."),
        ]
    elif "nail" in low or "salon" in low or "spa" in low or "beauty" in low:
        services = [
            ("Signature Manicures & Pedicures", "Clean, long-lasting polish, gel, and restorative cuticle care."),
            ("Organic & Non-Toxic Treatments", "Gentle, skin-friendly products chosen for comfort and lasting beauty."),
            ("Rejuvenating Spa Add-Ons", "Aromatherapy, exfoliating scrubs, and relaxing massage upgrades."),
            ("Instant Online Slot Booking", "Pick your service and preferred time straight from your phone."),
        ]
        headline = f"Unwind With Clean, Elevated Beauty Care in {city}"
        sub = f"{brand} offers thoughtful treatments, spotless care standards, and effortless booking for clients across {city}."
        faqs = [
            ("How far in advance should I book?", "Weekend slots fill quickly — booking online takes 30 seconds and locks in your time."),
            ("Do you host group or special-occasion bookings?", f"Yes, reach out through the form below and our {brand} team will coordinate your group visit."),
        ]
    elif "fitness" in low or "gym" in low or "boot camp" in low or "pilates" in low:
        services = [
            ("Coach-Led Group Training", "Structured strength and conditioning sessions built for real, measurable progress."),
            ("Scalable For Every Fitness Level", "Smart modifications so beginners feel confident and experienced athletes stay challenged."),
            ("Accountability & Community", "Supportive local coaches and teammates who keep you showing up every week."),
            ("Clear Weekly Class Schedule", "View upcoming sessions and reserve your first intro workout in one tap."),
        ]
        headline = f"Build Real Strength & Momentum in {city}"
        sub = f"Join {brand} in {city} for energetic coach-led workouts, real accountability, and a welcoming local training community."
        faqs = [
            ("I'm just getting back into working out — is this beginner friendly?", f"100%. Every workout at {brand} is coached and scaled to your pace from day one."),
            ("How do I try a first session?", "Drop your details below to grab a quick intro pass and see the schedule."),
        ]
    elif "roof" in low or "plumb" in low or "hvac" in low or "contract" in low:
        services = [
            ("Detailed Inspections & Repairs", "Honest assessments and durable workmanship that solves the problem right the first time."),
            ("Full Replacements & Upgrades", "Quality materials, clean job sites, and clear timelines from start to finish."),
            ("Transparent Written Estimates", "Upfront pricing with zero surprise add-ons before any work begins."),
            ("Fast Local Response", f"Prompt scheduling for homeowners and businesses throughout {city}."),
        ]
        headline = f"Dependable Local Craftsmanship Across {city}"
        sub = f"{brand} delivers reliable repairs, clean installations, and straightforward written quotes for {city} property owners."
        faqs = [
            ("How quickly can I get an estimate?", f"Submit the quick form below and our {brand} team will follow up promptly to schedule a look."),
            ("What areas around " + city + " do you serve?", f"We cover {city} and surrounding neighborhoods — share your postcode in the form to confirm."),
        ]
    else:
        services = [
            ("Tailored Client Services", f"Clear, reliable solutions designed around what {city} clients actually need."),
            ("Transparent Scope & Pricing", "Straightforward communication so you always know next steps and timelines."),
            ("Dedicated Local Expertise", f"Personal attention from an experienced team serving {city}."),
            ("Fast Online Inquiries", "Reach the team directly from your phone without hunting through directories."),
        ]
        headline = f"Clear, Modern Services Built Around {city} Clients"
        sub = f"{brand} makes it effortless to explore services, ask questions, and connect directly with our {city} team."
        faqs = [
            ("How do I get started?", f"Send a quick note through the inquiry form below and someone from {brand} will get right back to you."),
            ("Do you offer initial consultations?", "Yes — share a brief summary of what you need and we'll recommend the best next step."),
        ]

    pillars = [
        ("Fast & Mobile-Ready", "Loads cleanly on every phone with clear services and tap-to-book buttons."),
        ("Built for Local Trust", f"Showcases {brand}'s real reputation, {city} location, and hours up front."),
        ("Direct Inquiries", "Turns local Google & social visitors straight into confirmed requests."),
    ]
    return {
        "headline": headline,
        "subheadline": sub,
        "cta_label": theme["cta_label"],
        "badge": theme["badge"],
        "services": [{"title": t, "desc": d} for t, d in services],
        "pillars": [{"title": t, "desc": d} for t, d in pillars],
        "faqs": [{"q": q, "a": a} for q, a in faqs],
    }


async def generate_mockup_spec(
    lead: Lead,
    *,
    settings: Settings | None = None,
    force_regenerate: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Generate (or return cached) bespoke homepage mockup copy using Gemini with fallback."""
    meta = dict(lead.metadata_json or {})
    if not force_regenerate and isinstance(meta.get("mockup_spec"), dict):
        return meta["mockup_spec"]

    cfg = settings or get_settings()
    niche = get_niche_preset(lead.niche_key)
    niche_label = niche.label if niche else lead.niche_key.replace("_", " ").title()
    specialty = infer_business_specialty(lead, niche_label)
    theme_key = _pick_theme_key(specialty, lead.niche_key)
    theme = _THEMES[theme_key]
    spec = _default_spec_for_lead(lead, specialty, theme)
    spec["theme_key"] = theme_key
    spec["specialty"] = specialty

    if cfg.llm_provider == "gemini" and cfg.gemini_api_key.strip() and cfg.app_env != "test":
        excerpt = (lead.audit.raw_excerpt[:700] if (lead.audit and lead.audit.raw_excerpt) else "")
        prompt = (
            "You are a senior conversion web designer crafting realistic homepage copy for a live "
            "website concept preview shown to a real business owner.\n\n"
            f"Business Name: {lead.business_name}\n"
            f"Actual Business Type: {specialty}\n"
            f"City: {lead.city}, {lead.country_code}\n"
            f"Address: {lead.address or 'Local area'}\n"
            f"Google Rating: {meta.get('google_rating') or 'N/A'} ({meta.get('google_review_count') or 0} reviews)\n"
            f"Existing Website Excerpt: {excerpt or 'None'}\n\n"
            "Write natural, authentic, non-cheesy homepage copy tailored specifically to THIS business "
            "(never invent fake doctor names, fake awards, or fake testimonials). Return VALID JSON ONLY:\n"
            "{\n"
            '  "headline": "5-9 word strong hero headline",\n'
            '  "subheadline": "1 concise convincing sentence mentioning their city",\n'
            '  "badge": "2-4 word eyebrow badge",\n'
            '  "cta_label": "2-4 word button label",\n'
            '  "services": [{"title": "...", "desc": "1 short sentence"} x 4],\n'
            '  "pillars": [{"title": "...", "desc": "1 short sentence"} x 3],\n'
            '  "faqs": [{"q": "...", "a": "1-2 short sentences"} x 2]\n'
            "}"
        )
        model = cfg.llm_model.strip() or "gemini-3-flash-preview"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            async with httpx.AsyncClient(timeout=18.0, transport=transport) as client:
                resp = await client.post(
                    url,
                    params={"key": cfg.gemini_api_key.strip()},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": 0.55,
                            "responseMimeType": "application/json",
                            "thinkingConfig": {"thinkingBudget": 256},
                        },
                    },
                )
                if resp.status_code == 200:
                    parts = resp.json()["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
                    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
                    parsed = json.loads(text)
                    if (
                        isinstance(parsed, dict)
                        and parsed.get("headline")
                        and isinstance(parsed.get("services"), list)
                        and len(parsed["services"]) >= 3
                    ):
                        spec["headline"] = str(parsed["headline"]).strip()
                        spec["subheadline"] = str(parsed.get("subheadline") or spec["subheadline"]).strip()
                        spec["badge"] = str(parsed.get("badge") or spec["badge"]).strip()
                        spec["cta_label"] = str(parsed.get("cta_label") or spec["cta_label"]).strip()
                        spec["services"] = [
                            {"title": str(s.get("title") or "").strip(), "desc": str(s.get("desc") or "").strip()}
                            for s in parsed["services"][:4]
                            if isinstance(s, dict) and s.get("title")
                        ]
                        if isinstance(parsed.get("pillars"), list) and len(parsed["pillars"]) >= 3:
                            spec["pillars"] = [
                                {"title": str(p.get("title") or "").strip(), "desc": str(p.get("desc") or "").strip()}
                                for p in parsed["pillars"][:3]
                                if isinstance(p, dict) and p.get("title")
                            ]
                        if isinstance(parsed.get("faqs"), list) and len(parsed["faqs"]) >= 2:
                            spec["faqs"] = [
                                {"q": str(f.get("q") or "").strip(), "a": str(f.get("a") or "").strip()}
                                for f in parsed["faqs"][:2]
                                if isinstance(f, dict) and f.get("q")
                            ]
                        spec["ai_generated"] = True
        except Exception as exc:
            logger.debug("Gemini mockup spec skipped (%s); using tailored preset.", exc)

    meta["mockup_spec"] = spec
    lead.metadata_json = meta
    return spec


def render_mockup_html(
    lead: Lead,
    spec: dict[str, Any],
    *,
    settings: Settings | None = None,
) -> str:
    """Render a polished, responsive, interactive standalone HTML homepage concept."""
    cfg = settings or get_settings()
    theme_key = str(spec.get("theme_key") or _pick_theme_key(str(spec.get("specialty") or ""), lead.niche_key))
    t = _THEMES.get(theme_key, _THEMES["professional"])
    e = html.escape

    brand = lead.business_name.strip()
    city = lead.city.strip()
    meta = lead.metadata_json or {}
    rating = meta.get("google_rating")
    reviews = meta.get("google_review_count")
    rating_pill = (
        f'<span class="trust-pill">★ {e(str(rating))} ({e(str(reviews))} Google Reviews)</span>'
        if rating
        else f'<span class="trust-pill">Serving {e(city)}</span>'
    )
    address_text = lead.address or f"{city}, {lead.country_code}"
    hours_text = str(meta.get("opening_hours") or "Mon–Sat · Flexible Local Hours")
    is_dark = theme_key in ("barber", "fitness")
    border_col = "rgba(255,255,255,0.11)" if is_dark else "rgba(15,23,42,0.09)"
    input_bg = "rgba(255,255,255,0.06)" if is_dark else "#f8fafc"

    services_html = "\n".join(
        f"""<div class="svc-card">
          <div class="svc-num">0{idx}</div>
          <h3>{e(s['title'])}</h3>
          <p>{e(s['desc'])}</p>
        </div>"""
        for idx, s in enumerate(spec.get("services") or [], start=1)
    )
    pillars_html = "\n".join(
        f"""<div class="pillar">
          <div class="pillar-dot"></div>
          <div><strong>{e(p['title'])}</strong><p>{e(p['desc'])}</p></div>
        </div>"""
        for p in spec.get("pillars") or []
    )
    faqs_html = "\n".join(
        f"""<details class="faq-item" {'open' if idx == 1 else ''}>
          <summary>{e(f['q'])}</summary>
          <p>{e(f['a'])}</p>
        </details>"""
        for idx, f in enumerate(spec.get("faqs") or [], start=1)
    )

    port_url = (cfg.sender_portfolio_url or "https://mhidedev.netlify.app/").strip()
    project_links = cfg.project_links or [
        "https://thusessentials.com/",
        "https://olaverve.co.za/",
        "https://limogroup.ng/",
        "https://famdesignsllc.com/",
    ]
    projects_html = " · ".join(
        f'<a href="{e(u)}" target="_blank" rel="noopener">{e(u.replace("https://", "").rstrip("/"))}</a>'
        for u in project_links[:4]
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{e(brand)} — Homepage Concept Preview</title>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Playfair+Display:wght@600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap" rel="stylesheet" />
  <style>
    :root {{
      --bg: {t['bg']};
      --surface: {t['surface']};
      --ink: {t['ink']};
      --muted: {t['muted']};
      --accent: {t['accent']};
      --accent-soft: {t['accent_soft']};
      --border: {border_col};
      --input-bg: {input_bg};
    }}
    * {{ box-sizing: border-box; }}
    html {{ scroll-behavior: smooth; }}
    body {{
      margin: 0;
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.6;
      padding-bottom: 76px;
    }}
    .wrap {{ max-width: 1120px; margin: 0 auto; padding: 0 22px; }}
    header.nav {{
      position: sticky; top: 0; z-index: 30;
      background: {'rgba(17,18,20,0.9)' if is_dark else 'rgba(255,255,255,0.92)'};
      backdrop-filter: blur(14px);
      border-bottom: 1px solid var(--border);
    }}
    .nav-inner {{
      display: flex; align-items: center; justify-content: space-between;
      gap: 16px; min-height: 68px;
    }}
    .logo {{
      font-family: {t['font_display']};
      font-weight: 700; font-size: 20px; letter-spacing: -0.02em;
      color: var(--ink); text-decoration: none;
    }}
    .nav-links {{ display: flex; align-items: center; gap: 22px; font-size: 14px; font-weight: 500; }}
    .nav-links a {{ color: var(--muted); text-decoration: none; }}
    .nav-links a:hover {{ color: var(--ink); }}
    .btn {{
      display: inline-flex; align-items: center; justify-content: center; gap: 8px;
      background: var(--accent); color: #fff; border: none; border-radius: 10px;
      padding: 12px 22px; font-size: 14.5px; font-weight: 600; text-decoration: none;
      cursor: pointer; transition: transform .15s ease, opacity .15s ease;
    }}
    .btn:hover {{ transform: translateY(-1px); opacity: .94; }}
    .btn-ghost {{
      background: rgba(255,255,255,0.12); color: #fff;
      border: 1px solid rgba(255,255,255,0.28);
    }}
    .hero {{
      background: {t['hero_bg']}; color: {t['hero_ink']};
      padding: 84px 0 78px; position: relative; overflow: hidden;
    }}
    .hero::after {{
      content: ""; position: absolute; right: -120px; top: -120px;
      width: 420px; height: 420px; border-radius: 50%;
      background: radial-gradient(circle, rgba(255,255,255,0.14), transparent 70%);
      pointer-events: none;
    }}
    .hero-grid {{ display: grid; grid-template-columns: 1.25fr 0.75fr; gap: 40px; align-items: center; }}
    .eyebrow {{
      display: inline-flex; align-items: center; gap: 8px;
      padding: 5px 13px; border-radius: 999px;
      background: rgba(255,255,255,0.14); border: 1px solid rgba(255,255,255,0.22);
      font-size: 12.5px; font-weight: 600; margin-bottom: 18px;
    }}
    .hero h1 {{
      font-family: {t['font_display']};
      font-size: clamp(32px, 5vw, 52px); line-height: 1.12;
      margin: 0 0 18px; letter-spacing: -0.025em;
    }}
    .hero p.lead {{ font-size: 17px; opacity: 0.9; margin: 0 0 28px; max-width: 580px; }}
    .hero-actions {{ display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }}
    .hero-card {{
      background: rgba(255,255,255,0.1); backdrop-filter: blur(16px);
      border: 1px solid rgba(255,255,255,0.2); border-radius: 18px;
      padding: 24px; color: #fff;
    }}
    .hero-card h3 {{ margin: 0 0 12px; font-size: 16px; }}
    .hero-meta {{ display: grid; gap: 10px; font-size: 13.5px; opacity: 0.92; }}
    .trust-pill {{
      display: inline-block; padding: 4px 11px; border-radius: 999px;
      background: rgba(255,255,255,0.18); font-size: 12px; font-weight: 600; margin-bottom: 12px;
    }}
    section {{ padding: 68px 0; }}
    .sec-head {{ margin-bottom: 34px; max-width: 620px; }}
    .sec-eyebrow {{
      color: var(--accent); font-size: 12px; font-weight: 700;
      text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 6px;
    }}
    .sec-head h2 {{
      font-family: {t['font_display']}; font-size: clamp(26px, 3.5vw, 36px);
      margin: 0 0 10px; line-height: 1.18;
    }}
    .sec-head p {{ margin: 0; color: var(--muted); }}
    .svc-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(235px, 1fr)); gap: 18px; }}
    .svc-card {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 16px; padding: 24px;
      box-shadow: 0 10px 30px rgba(0,0,0,{'0.22' if is_dark else '0.04'});
    }}
    .svc-num {{
      display: inline-grid; place-items: center; width: 34px; height: 34px;
      border-radius: 9px; background: var(--accent-soft); color: var(--accent);
      font-weight: 700; font-size: 13px; margin-bottom: 14px;
    }}
    .svc-card h3 {{ margin: 0 0 8px; font-size: 17px; }}
    .svc-card p {{ margin: 0; color: var(--muted); font-size: 14px; }}
    .split {{ display: grid; grid-template-columns: 1fr 1fr; gap: 36px; align-items: start; }}
    .pillars {{ display: grid; gap: 18px; }}
    .pillar {{
      display: flex; gap: 14px; align-items: flex-start;
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 14px; padding: 18px;
    }}
    .pillar-dot {{
      width: 11px; height: 11px; border-radius: 50%;
      background: var(--accent); margin-top: 6px; flex-shrink: 0;
    }}
    .pillar p {{ margin: 4px 0 0; color: var(--muted); font-size: 13.5px; }}
    .book-card {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 18px; padding: 28px;
      box-shadow: 0 18px 45px rgba(0,0,0,{'0.32' if is_dark else '0.07'});
    }}
    .book-card h3 {{ margin: 0 0 6px; font-size: 21px; font-family: {t['font_display']}; }}
    .book-card p.sub {{ margin: 0 0 18px; color: var(--muted); font-size: 13.5px; }}
    .field {{ display: grid; gap: 5px; margin-bottom: 12px; font-size: 12.5px; font-weight: 600; color: var(--muted); }}
    .field input, .field textarea {{
      width: 100%; padding: 11px 13px; border-radius: 10px;
      border: 1px solid var(--border); background: var(--input-bg);
      color: var(--ink); font-family: inherit; font-size: 15px;
    }}
    .faq-list {{ display: grid; gap: 12px; }}
    .faq-item {{
      background: var(--surface); border: 1px solid var(--border);
      border-radius: 12px; padding: 16px 20px;
    }}
    .faq-item summary {{ font-weight: 600; cursor: pointer; }}
    .faq-item p {{ margin: 10px 0 0; color: var(--muted); font-size: 14px; }}
    .concept-bar {{
      position: fixed; left: 0; right: 0; bottom: 0; z-index: 50;
      background: #0b1120; color: #e2e8f0;
      border-top: 1px solid rgba(148,163,184,0.24);
      padding: 10px 18px; font-size: 12.5px;
    }}
    .concept-bar-inner {{
      max-width: 1120px; margin: 0 auto;
      display: flex; align-items: center; justify-content: space-between;
      gap: 12px; flex-wrap: wrap;
    }}
    .concept-bar a {{ color: #93c5fd; text-decoration: none; font-weight: 600; }}
    .concept-bar a:hover {{ text-decoration: underline; }}
    @media (max-width: 820px) {{
      .nav-links a:not(.btn) {{ display: none; }}
      .hero {{ padding: 54px 0 52px; }}
      .hero-grid, .split {{ grid-template-columns: 1fr; gap: 24px; }}
      section {{ padding: 48px 0; }}
    }}
  </style>
</head>
<body>
  <header class="nav">
    <div class="wrap nav-inner">
      <a class="logo" href="#">{e(brand)}</a>
      <nav class="nav-links">
        <a href="#services">Services</a>
        <a href="#why-us">Why Us</a>
        <a href="#faq">FAQ</a>
        <a class="btn" href="#book" style="padding:9px 16px;font-size:13.5px;">{e(spec.get('cta_label') or t['cta_label'])}</a>
      </nav>
    </div>
  </header>

  <section class="hero">
    <div class="wrap hero-grid">
      <div>
        <div class="eyebrow">{e(spec.get('badge') or t['badge'])}</div>
        <h1>{e(spec.get('headline') or brand)}</h1>
        <p class="lead">{e(spec.get('subheadline') or '')}</p>
        <div class="hero-actions">
          <a class="btn" href="#book">{e(spec.get('cta_label') or t['cta_label'])}</a>
          <a class="btn btn-ghost" href="#services">Explore Services</a>
        </div>
      </div>
      <div class="hero-card">
        {rating_pill}
        <h3>Visit {e(brand)}</h3>
        <div class="hero-meta">
          <div>📍 {e(address_text)}</div>
          <div>🕒 {e(hours_text)}</div>
          {f'<div>📞 {e(lead.phone)}</div>' if lead.phone else ''}
          <div>🔒 Fast HTTPS Mobile Experience</div>
        </div>
      </div>
    </div>
  </section>

  <section id="services">
    <div class="wrap">
      <div class="sec-head">
        <div class="sec-eyebrow">What We Offer</div>
        <h2>Services Tailored for {e(city)} Clients</h2>
        <p>Clear service descriptions so new visitors immediately understand what {e(brand)} offers and how to book.</p>
      </div>
      <div class="svc-grid">
        {services_html}
      </div>
    </div>
  </section>

  <section id="why-us" style="padding-top:16px;">
    <div class="wrap split">
      <div>
        <div class="sec-head" style="margin-bottom:22px;">
          <div class="sec-eyebrow">Built to Convert</div>
          <h2>Why Clients Choose {e(brand)}</h2>
          <p>Clean structure, clear trust signals, and effortless booking on phones and desktops.</p>
        </div>
        <div class="pillars">{pillars_html}</div>
        <div id="faq" style="margin-top:34px;">
          <h3 style="margin:0 0 14px;font-size:19px;">Common Questions</h3>
          <div class="faq-list">{faqs_html}</div>
        </div>
      </div>

      <div id="book" class="book-card">
        <h3>{e(spec.get('cta_label') or t['cta_label'])}</h3>
        <p class="sub">Interactive preview — this form connects directly to {e(brand)}'s inbox or booking calendar.</p>
        <form id="demo-form">
          <label class="field">Your Name<input type="text" placeholder="Alex Morgan" required /></label>
          <label class="field">Email or Phone<input type="text" placeholder="you@email.com" required /></label>
          <label class="field">How can we help?<textarea rows="3" placeholder="Tell us what you're looking for and preferred day/time…"></textarea></label>
          <button type="submit" class="btn" style="width:100%;">{e(spec.get('cta_label') or t['cta_label'])}</button>
          <div id="demo-msg" style="margin-top:10px;font-size:13px;color:var(--accent);font-weight:600;min-height:20px;"></div>
        </form>
      </div>
    </div>
  </section>

  <div class="concept-bar">
    <div class="concept-bar-inner">
      <div>✨ <strong>Homepage Concept for {e(brand)}</strong> · Crafted by <strong>{e(cfg.sender_name)}</strong> (<a href="{e(port_url)}" target="_blank" rel="noopener">Portfolio</a>)</div>
      <div style="font-size:11.5px;opacity:0.85;">Live client work: {projects_html}</div>
    </div>
  </div>

  <script>
    document.getElementById('demo-form').addEventListener('submit', function(ev) {{
      ev.preventDefault();
      document.getElementById('demo-msg').textContent = '✓ Concept demo works! On your live site, this request lands straight in your inbox.';
      this.reset();
    }});
  </script>
</body>
</html>"""
