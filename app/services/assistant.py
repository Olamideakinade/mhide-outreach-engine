"""Phase 7+ helpers: Localized 4-channel scripts (Email/IG/FB/WhatsApp), smart replies & portfolio links."""

from __future__ import annotations

import hashlib
from urllib.parse import quote_plus

from app.config import get_settings
from app.models import Lead, Message
from app.services.portfolio_matcher import match_portfolio_project
from app.services.research_intelligence import detect_communication_language


def build_google_search_url(lead: Lead) -> str:
    """Build a direct Google lookup URL for manual email/social discovery."""
    query = f'"{lead.business_name}" "{lead.city}" email OR contact OR instagram'
    return f"https://www.google.com/search?q={quote_plus(query)}"


def _resolve_lead_lang(lead: Lead) -> dict[str, object]:
    """Always automatically detect best outreach language from real website/social/listing/city signals."""
    meta = lead.metadata_json or {}
    audit = lead.audit
    page_text = (audit.raw_excerpt[:3200] if (audit and audit.raw_excerpt) else "")
    html_lang = (audit.detected_language if audit else None) or None
    social_parts = [
        str(meta.get("social_bio") or ""),
        str(meta.get("social_description") or ""),
        str(meta.get("instagram_bio") or ""),
    ]
    social_text = " ".join(p for p in social_parts if p).strip()
    listing_parts = [
        lead.business_name or "",
        lead.brand_summary or "",
        " ".join(str(s) for s in (meta.get("services_found") or [])),
    ]
    listing_text = " ".join(p for p in listing_parts if p).strip()

    info = detect_communication_language(
        country_code=lead.country_code,
        city=lead.city or "",
        html_lang=html_lang,
        page_text=page_text,
        social_text=social_text,
        listing_text=listing_text,
    )
    return info


def _clean_lead_reasons(lead: Lead) -> list[str]:
    raw_reasons = lead.audit.reasons_json if (lead.audit and lead.audit.reasons_json) else []
    redirects_soc = bool(lead.audit and lead.audit.redirects_to_social)
    if lead.website_url and not redirects_soc:
        return [
            r
            for r in raw_reasons
            if not any(
                stale in (r or "").lower()
                for stale in (
                    "no website listed",
                    "no official standalone website",
                    "only uses a social/link-in-bio",
                    "redirects straight to a social",
                )
            )
        ]
    return list(raw_reasons)


def _short_display_brand(name: str) -> str:
    clean = (name or "").strip()
    if " - " in clean and len(clean) > 28:
        clean = clean.split(" - ", 1)[0].strip()
    if " | " in clean:
        clean = clean.split(" | ", 1)[0].strip()
    return clean[:44].strip() or clean


def build_multichannel_scripts(
    lead: Lead,
    *,
    variant: int | None = None,
    include_portfolio: bool = False,
) -> dict[str, object]:
    """Generate dossier-grounded, natural native-language outreach for Email, IG DM, FB DM & WhatsApp."""
    from app.services.outreach_composer import compose_multichannel_outreach

    return compose_multichannel_outreach(
        lead,
        variant=variant,
        include_portfolio=include_portfolio,
    )


def build_dm_script(lead: Lead) -> str:
    """Generate a short, natural, evidence-based WhatsApp/DM message."""
    bundle = build_multichannel_scripts(lead)
    return str(bundle["whatsapp_message"])


def _format_work_links(cfg) -> str:
    lines: list[str] = []
    if cfg.sender_portfolio_url.strip():
        lines.append(f"Portfolio: {cfg.sender_portfolio_url.strip()}")
    if cfg.project_links:
        lines.append("Recent live client sites:")
        for url in cfg.project_links[:4]:
            lines.append(f"- {url}")
    return ("\n" + "\n".join(lines) + "\n") if lines else ""


def build_reply_suggestion(lead: Lead | None, inbound_msg: Message) -> dict[str, str]:
    """Generate a helpful, polite reply suggestion matched to reply sentiment."""
    cfg = get_settings()
    brand = lead.business_name if lead else "there"
    sentiment = (inbound_msg.sentiment or "unknown").lower()
    work_block = _format_work_links(cfg)

    if sentiment == "positive":
        subject = inbound_msg.subject if inbound_msg.subject.lower().startswith("re:") else f"Re: {inbound_msg.subject}"
        body = (
            f"Hi {brand} team,\n\n"
            f"Appreciate you getting back to me! Here are two quick things I'd focus on first:\n"
            f"1. A fast, mobile-first homepage layout built to convert visitors into direct inquiries.\n"
            f"2. Clear trust signals, HTTPS security, and one prominent call-to-action above the fold.\n"
            f"{work_block}\n"
            f"I can send a brief written outline of those priorities, or we can arrange a 10-minute call — whichever is more useful.\n\n"
            f"Best,\n{cfg.sender_name}\n{cfg.sender_title}"
        )
        return {"label": "Positive Reply — Offer Quick Audit / Call", "subject": subject, "body": body}

    if sentiment == "question":
        subject = inbound_msg.subject if inbound_msg.subject.lower().startswith("re:") else f"Re: {inbound_msg.subject}"
        body = (
            f"Hi {brand} team,\n\n"
            f"Great question — happy to clarify!\n\n"
            f"Typical custom website builds or redesigns run cleanly in 1–3 weeks depending on "
            f"the number of pages and booking features. If you share what matters most right now "
            f"(more bookings, faster mobile load, or a fresh look), I can send a clear fixed quote.\n"
            f"{work_block}\n"
            f"Best,\n{cfg.sender_name}\n{cfg.sender_title}"
        )
        return {"label": "Question Reply — Clear Scope & Fixed Quote", "subject": subject, "body": body}

    if sentiment == "ooo":
        return {
            "label": "Out of Office — No Reply Needed",
            "subject": "",
            "body": "Follow-up is safely paused. Check back once they return from leave.",
        }

    if sentiment in ("unsubscribe", "not_interested"):
        return {
            "label": "Opted Out — Already Suppressed",
            "subject": "",
            "body": "This contact is automatically suppressed and will never be emailed again.",
        }

    subject = inbound_msg.subject if inbound_msg.subject.lower().startswith("re:") else f"Re: {inbound_msg.subject}"
    body = (
        f"Hi {brand} team,\n\n"
        f"Thanks for the quick reply! Happy to share a few tailored ideas for {brand} or "
        f"answer any questions whenever it's convenient.\n"
        f"{work_block}\n"
        f"Best,\n{cfg.sender_name}\n{cfg.sender_title}"
    )
    return {"label": "General Follow-Up", "subject": subject, "body": body}


def get_warmup_recommendation(total_real_sent: int, is_gmail: bool) -> dict[str, object]:
    """Return current warm-up stage guidance based on real outbound volume."""
    if is_gmail:
        if total_real_sent < 120:
            return {
                "stage": "Week 1–2 (Warm-up)",
                "recommended_cap": 15,
                "tip": "Keep emails plain-text with 0 links in Email 1 and review every draft.",
            }
        if total_real_sent < 350:
            return {
                "stage": "Week 3–4 (Gentle Ramp)",
                "recommended_cap": 22,
                "tip": "Bounce rate under 2%? Safe to gently step up toward 20–25/day.",
            }
        return {
            "stage": "Steady @gmail.com Ceiling",
            "recommended_cap": 25,
            "tip": "Upgrade to a custom domain after Client #1 to scale safely to 40–50/day.",
        }
    return {
        "stage": "Custom Domain Active",
        "recommended_cap": 40,
        "tip": "Verify SPF, DKIM, and DMARC stay green; keep bounce rate under 2%.",
    }


def build_concept_brief(lead: Lead) -> dict[str, str]:
    """Generate a tailored 1-page homepage concept wireframe & reply script to close deals fast."""
    from app.presets import get_niche_preset

    cfg = get_settings()
    niche = get_niche_preset(lead.niche_key)
    niche_label = niche.label if niche else lead.niche_key.replace("_", " ").title()
    reasons = _clean_lead_reasons(lead)

    primary_fix = (
        reasons[0]
        if reasons
        else "Dedicated mobile-first website with clear above-the-fold conversion flow"
    )

    brief = (
        f"HOMEPAGE CONCEPT BRIEF — {lead.business_name} ({lead.city}, {lead.country_code})\n"
        f"Niche: {niche_label}\n"
        f"Primary Gap Fixed: {primary_fix}\n\n"
        f"1. ABOVE-THE-FOLD HERO\n"
        f"   - Headline: Trusted {niche_label} in {lead.city} — Clear, Modern, Easy to Book\n"
        f"   - Primary CTA Button: 'Book Online' + Instant Tap-to-Call ({lead.phone or 'Phone in Header'})\n"
        f"   - Fast HTTPS mobile load (< 1.8s) with zero pop-up clutter\n\n"
        f"2. SERVICES & PRICING CLARITY\n"
        f"   - 3–4 scannable cards covering {lead.business_name}'s core services\n"
        f"   - Direct action link under each service card\n\n"
        f"3. LOCAL TRUST & PROOF\n"
        f"   - Real client testimonials, {lead.city} location map, hours, and FAQ\n\n"
        f"4. FRICTIONLESS CONVERSION FOOTER\n"
        f"   - 3-field inquiry/booking form (Name, Phone/Email, Preferred Time)\n"
    )

    followup_note = (
        f"Hi {lead.business_name} team,\n\n"
        f"Put together the homepage concept I mentioned for {lead.business_name} — focused on "
        f"making it effortless for {lead.city} clients to see your services and reach out from their phone.\n\n"
        f"[Attach screenshot / Figma / live preview link here]\n\n"
        f"If you like the direction, I can build and launch the full site cleanly in 1–2 weeks "
        f"for a flat fixed price. Want me to walk through it briefly?\n\n"
        f"Best,\n{cfg.sender_name}\n{cfg.sender_title}"
    )

    return {
        "business_name": lead.business_name,
        "brief": brief,
        "delivery_email": followup_note,
    }
