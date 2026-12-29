"""Phase 7 helpers: Call/DM scripts, smart reply assistant, and warm-up advisor."""

from __future__ import annotations

from urllib.parse import quote_plus

from app.config import get_settings
from app.models import Lead, Message


def build_google_search_url(lead: Lead) -> str:
    """Build a direct Google lookup URL for manual email/social discovery."""
    query = f'"{lead.business_name}" "{lead.city}" email OR contact OR instagram'
    return f"https://www.google.com/search?q={quote_plus(query)}"


def build_dm_script(lead: Lead) -> str:
    """Generate a short, conversational, platform-natural DM (no formal email framing)."""
    import hashlib

    cfg = get_settings()
    brand = lead.business_name.strip()
    city = lead.city.strip()
    raw_reasons = lead.audit.reasons_json if (lead.audit and lead.audit.reasons_json) else []
    redirects_soc = bool(lead.audit and lead.audit.redirects_to_social)
    if lead.website_url and not redirects_soc:
        reasons = [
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
    else:
        reasons = list(raw_reasons)
    port = cfg.sender_portfolio_url.strip()
    seed = int(hashlib.sha256(f"{lead.id}|{brand}".encode("utf-8")).hexdigest()[:8], 16)
    variant = seed % 4

    if not lead.website_url:
        if lead.social_url:
            gap_lines = (
                f"Hey {brand} — saw your {city} page links to social without a standalone site.",
                f"Hey {brand}, quick one: do you keep your {city} spot on social here or have a website elsewhere?",
                f"Hi {brand} — noticed people in {city} checking you out land straight on social.",
                f"Hey {brand} team! Is a dedicated website something you've thought about for the {city} spot?",
            )
            offer_lines = (
                "I'm an independent web developer and build clean sites so clients can check services and book in one place — open to a quick chat?",
                f"I build simple, fast sites for local businesses (my recent work is at {port}). Happy to share a couple ideas if useful." if port else "I build simple, fast sites for local businesses. Happy to share a couple ideas if useful.",
                "I design booking-friendly websites for independent businesses — let me know if putting one up is on your radar.",
                "If you ever want one clean page for services, hours, and enquiries, I'd be glad to help.",
            )
            return f"{gap_lines[variant]} {offer_lines[(variant + 1) % 4]}"
        gap_lines = (
            f"Hey {brand} — couldn't find a website linked for your {city} location.",
            f"Hey {brand}, quick question: do you have a live site for {city} I missed, or mostly running off DMs/phone?",
            f"Hi {brand} — saw your listing in {city} without a website attached.",
            f"Hey {brand} team! I build websites for independent businesses in {city}.",
        )
        offer_lines = (
            "If launching a site is on your list this year, happy to share how I'd structure a clean, simple version.",
            f"I'm a freelance web developer ({port}) — let me know if you ever want a proper site set up." if port else "I'm a freelance web developer — let me know if you ever want a proper site set up.",
            "If putting one live is something you've thought about, I'd be glad to send over a quick outline.",
            "Let me know if a straightforward site for services and enquiries would be useful.",
        )
        return f"{gap_lines[variant]} {offer_lines[(variant + 2) % 4]}"

    first_reason = reasons[0].strip().rstrip(".") if reasons else ""
    low_reason = first_reason.lower()
    if "business.site" in low_reason:
        return (
            f"Hey {brand} — quick heads up, your listed website link still points to Google's discontinued business.site service so it opens to an error page now. "
            f"I'm a freelance web developer{f' ({port})' if port else ''} — happy to help you get a clean replacement site live if you need one."
        )
    if "not secure" in low_reason or "http" in low_reason:
        return (
            f"Hey {brand} — heads up, your site loaded over HTTP for me so Chrome flags it as Not Secure. "
            f"I build and update websites{f' ({port})' if port else ''}, happy to help sort that out or refresh the layout if you need a hand."
        )
    if "copyright" in low_reason:
        return (
            f"Hey {brand} — saw your site footer still has an older copyright date. "
            f"If a clean refresh is on your radar, I'm an independent web developer{f' ({port})' if port else ''} and happy to share a few ideas."
        )
    if first_reason and "verify" not in low_reason and "automated check" not in low_reason and "cloudflare" not in low_reason:
        return (
            f"Hey {brand} — checked out your site in {city} ({first_reason[0].lower() + first_reason[1:]}). "
            f"I build custom websites for local businesses — let me know if you'd want a quick look at how I'd tidy that up."
        )
    port_suffix = f" ({port})" if port else ""
    return (
        f"Hey {brand} — I'm a freelance web developer{port_suffix}. Your {city} site looks solid overall; "
        f"just keep me in mind if you ever need updates, landing pages, or a booking tweak."
    )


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
    raw_reasons = lead.audit.reasons_json if (lead.audit and lead.audit.reasons_json) else []
    redirects_soc = bool(lead.audit and lead.audit.redirects_to_social)
    if lead.website_url and not redirects_soc:
        reasons = [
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
    else:
        reasons = list(raw_reasons)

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
