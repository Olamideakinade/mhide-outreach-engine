"""Part B: Dossier-grounded, human-sounding, evidence-verified 4-channel outreach composer.

Strict rules enforced on every message:
  1. Understand the business first (build structured dossier from verified DB fields only).
  2. Never invent website defects, never claim a site is down/broken when status is uncertain.
  3. Never use spammy/robotic openers ('quick heads up', 'Hey [business name]', 'what's breaking it?').
  4. Introduce Mhide as 'Mhide, an independent web developer' (add mobile apps ONLY when relevant).
  5. Never include portfolio links unless explicitly requested (include_portfolio=True).
  6. Generate genuinely distinct, channel-adapted copy for WhatsApp, Email, Instagram DM, and Facebook DM.
  7. Run automated quality control with at most 1 repair attempt; return score + rejection reasons.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.models import Lead
from app.services.portfolio_matcher import match_portfolio_project
from app.services.research_intelligence import detect_communication_language

# Phrases explicitly forbidden across every channel
_BANNED_PHRASES: tuple[tuple[str, str], ...] = (
    (r"\bquick heads up\b", "Spammy opener ('quick heads up')"),
    (r"\bwhat'?s breaking it\b", "Accusatory phrasing ('what's breaking it?')"),
    (r"\bi noticed something concerning\b", "Fear-mongering opener"),
    (r"\btake your business to the next level\b", "Generic marketing cliché"),
    (r"\bin today'?s digital (?:world|landscape)\b", "AI filler opener"),
    (r"\bi hope this (?:email|message) finds you well\b", "Overused template opener"),
    (r"\bi came across your (?:business|website|page)\b", "Generic cold-outreach opener"),
    (r"\bunlock your (?:business'?s? )?potential\b", "AI marketing cliché"),
    (r"\brevolutioni[sz]e your\b", "Exaggerated claim"),
    (r"\bguaranteed (?:sales|rankings|clients|leads|results)\b", "Unsupported guarantee"),
    (r"\b#1 on google\b", "Unsupported ranking claim"),
    (r"\bwe are a(?:n)? (?:agency|digital marketing firm)\b", "Misrepresents Mhide as an agency"),
)

_UNCERTAIN_SITE_STATUSES = {
    "BOT_PROTECTED",
    "ACCESS_RESTRICTED",
    "CONNECTION_TIMEOUT",
    "TEMPORARILY_UNAVAILABLE",
    "UNKNOWN",
    "DISCOVERY_INCONCLUSIVE",
    "NEEDS_MANUAL_REVIEW",
}

_BOOKING_PLATFORMS = (
    ("fresha.com", "Fresha"),
    ("treatwell.co.uk", "Treatwell"),
    ("treatwell.", "Treatwell"),
    ("booksy.com", "Booksy"),
    ("vagaro.com", "Vagaro"),
    ("mindbodyonline.com", "Mindbody"),
    ("styleseat.com", "StyleSeat"),
    ("schedulicity.com", "Schedulicity"),
    ("acuityscheduling.com", "Acuity"),
)

_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)

_NICHE_CONTEXT: dict[str, tuple[str, str]] = {
    "salon_spa": ("salon and beauty treatments", "new clients"),
    "med_spa": ("aesthetic and skincare treatments", "prospective clients"),
    "dentist": ("dental care", "new patients"),
    "clinic": ("healthcare services", "patients"),
    "restaurant": ("food and dining", "local diners"),
    "roofer_contractor": ("roofing and contracting work", "homeowners"),
    "plumber": ("plumbing services", "local homeowners"),
    "hvac": ("heating and cooling services", "homeowners"),
    "interior_design": ("interior design", "prospective clients"),
    "real_estate": ("property services", "buyers and sellers"),
    "boutique_hotel": ("accommodation and stays", "guests"),
    "gym_fitness": ("fitness classes and training", "new members"),
    "law_firm": ("legal services", "potential clients"),
    "accountant": ("accounting and tax services", "local businesses"),
}


@dataclass
class BusinessDossier:
    business_name: str
    short_brand: str
    city: str
    country_code: str
    niche_key: str
    what_they_do: str
    target_customers: str
    services_mentioned: list[str]
    website_status: str
    digital_presence_summary: str
    booking_platform: str | None
    verified_strengths: list[str]
    verified_issues: list[str]
    uncertainties: list[str]
    recommended_service: str
    outreach_angle: str
    angle_reason: str
    skip_recommended: bool
    skip_reason: str | None
    detected_language: str
    language_code: str
    confidence_score: int
    detection_reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ChannelQualityReport:
    passed: bool
    quality_score: int
    issues: list[str] = field(default_factory=list)
    word_count: int = 0
    repair_attempted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _short_brand(name: str) -> str:
    clean = (name or "").strip()
    for sep in (" | ", " - ", " — ", " – "):
        if sep in clean and len(clean) > 26:
            clean = clean.split(sep, 1)[0].strip()
    return clean[:44].strip() or clean


def _detect_booking_platform(lead: Lead) -> str | None:
    meta = lead.metadata_json or {}
    mp = str(meta.get("marketplace_platform") or "").strip()
    if mp:
        return mp
    blob = " ".join(
        str(x or "")
        for x in (lead.social_url, lead.website_url, lead.audit.final_url if lead.audit else "")
    ).lower()
    for needle, label in _BOOKING_PLATFORMS:
        if needle in blob:
            return label
    return None


def _verified_issues_for_lead(lead: Lead) -> tuple[list[str], list[str]]:
    """Separate confirmed concrete website issues from uncertain/unverifiable ones."""
    audit = lead.audit
    meta = lead.metadata_json or {}
    ws = ((audit.website_status if audit else None) or meta.get("website_status") or "").upper()
    if not ws:
        ws = "NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN"

    issues: list[str] = []
    uncertainties: list[str] = []

    if ws in _UNCERTAIN_SITE_STATUSES and lead.website_url:
        uncertainties.append(f"Automated check could not fully verify the website ({ws.replace('_', ' ').lower()})")
        return issues, uncertainties

    if ws == "CONFIRMED_OFFLINE":
        issues.append("the website link listed appears inactive or offline")
    elif ws == "DNS_FAILURE":
        issues.append("the listed domain could not be resolved during a DNS check")
    elif ws == "SSL_OR_TLS_ERROR":
        issues.append("the website showed an SSL security certificate error")
    elif audit is not None and ws in ("WORKING", "WORKING_WITH_REDIRECT"):
        if audit.has_https is False:
            issues.append("the site loads over HTTP rather than HTTPS")
        if audit.has_mobile_viewport is False:
            issues.append("the layout is not configured for mobile screens")
        if audit.mobile_pagespeed_score is not None and audit.mobile_pagespeed_score < 55:
            issues.append(f"mobile loading speed scored {audit.mobile_pagespeed_score}/100")
        if audit.has_contact_form is False and audit.has_booking_cta is False:
            issues.append("there is no obvious booking or enquiry button on the homepage")
        missing_seo = sum(
            1 for f in (audit.has_title, audit.has_meta_description, audit.has_h1) if f is False
        )
        if missing_seo >= 2:
            issues.append("key service-page search metadata (title, description, or main heading) is incomplete")
    elif not lead.website_url:
        if not (meta.get("website_double_checked") or meta.get("website_verified_at")):
            uncertainties.append("Independent website absence has not yet been double-checked twice")
    return issues, uncertainties


def build_business_dossier(lead: Lead) -> BusinessDossier:
    """Construct a reusable, strictly evidence-grounded dossier for outreach generation."""
    meta = lead.metadata_json or {}
    audit = lead.audit
    brand = _short_brand(lead.business_name)
    city = (lead.city or "").strip()
    cc = (lead.country_code or "").upper()
    niche_key = (lead.niche_key or "").lower()
    what_default, audience_default = _NICHE_CONTEXT.get(
        niche_key,
        (niche_key.replace("_", " ") or "local services", "customers searching locally and looking to get in touch"),
    )

    services = [str(s).strip() for s in (meta.get("services_found") or []) if str(s).strip()][:3]
    what_they_do = (
        f"{what_default} ({', '.join(services[:2])})" if services else what_default
    )
    rating = meta.get("google_rating")
    reviews = meta.get("google_review_count")
    strengths: list[str] = []
    if isinstance(rating, (int, float)) and rating >= 4.0:
        strengths.append(f"strong public reputation ({rating:.1f}★)")
    if isinstance(reviews, int) and reviews >= 20:
        strengths.append(f"{reviews} public reviews")
    if lead.social_url:
        strengths.append("active social or booking profile")
    if audit and audit.website_status in ("WORKING", "WORKING_WITH_REDIRECT") and audit.has_https:
        strengths.append("working HTTPS website")

    ws = ((audit.website_status if audit else None) or meta.get("website_status") or "").upper()
    if not ws:
        ws = "NO_WEBSITE_FOUND" if not lead.website_url else "UNKNOWN"
    opp_type = ((audit.opportunity_type if audit else None) or meta.get("opportunity_type") or lead.opportunity_type or "").upper()
    booking_platform = _detect_booking_platform(lead)
    verified_issues, uncertainties = _verified_issues_for_lead(lead)

    # Automatic 5-tier language detection
    page_text = (audit.raw_excerpt[:3200] if (audit and audit.raw_excerpt) else "")
    social_text = " ".join(str(meta.get(k) or "") for k in ("social_bio", "social_description", "instagram_bio")).strip()
    listing_text = " ".join([lead.business_name or "", lead.brand_summary or "", " ".join(services)]).strip()
    lang_info = detect_communication_language(
        country_code=cc,
        city=city,
        html_lang=(audit.detected_language if audit else None),
        page_text=page_text,
        social_text=social_text,
        listing_text=listing_text,
    )

    # Select truthful outreach angle + explain WHY
    skip_recommended = False
    skip_reason: str | None = None
    if opp_type == "ENTERPRISE_OR_CHAIN":
        angle = "SKIP_ENTERPRISE"
        angle_reason = "Enterprise or multi-location chain — outside independent developer scope."
        service = "None (skip recommended)"
        skip_recommended = True
        skip_reason = angle_reason
    elif opp_type == "MOBILE_APP_OPPORTUNITY":
        angle = "MOBILE_APP_OPPORTUNITY"
        angle_reason = "Existing site is already solid and repeat-client volume fits a lightweight branded booking app."
        service = "Branded repeat-booking mobile app"
    elif ws in _UNCERTAIN_SITE_STATUSES and lead.website_url:
        angle = "UNCERTAIN_WEBSITE_CAUTIOUS"
        angle_reason = f"Website check was inconclusive ({ws.replace('_', ' ').lower()}); avoiding any claim that the site is broken."
        service = "Website check / practical improvement consultation"
    elif booking_platform and (not lead.website_url or opp_type == "NO_WEBSITE"):
        angle = "BOOKING_PLATFORM_INDEPENDENT_SITE"
        angle_reason = f"Business uses {booking_platform} for bookings without an independent branded website."
        service = f"Independent branded website linked to {booking_platform}"
    elif not lead.website_url:
        angle = "NO_INDEPENDENT_WEBSITE"
        if uncertainties:
            angle_reason = "No independent website confirmed yet (pending second verification check); using cautious discovery wording."
        else:
            angle_reason = "No standalone website found — clear opportunity for discoverability, service clarity, and direct enquiries."
        service = "Clean, mobile-ready business website"
    elif verified_issues and any("metadata" in i for i in verified_issues) and len(verified_issues) == 1:
        angle = "SEO_AND_SERVICE_PAGES"
        angle_reason = "Site loads properly, with verified gaps in page metadata and service-page structure for local search."
        service = "Service-page clarity and local SEO foundations"
    elif verified_issues:
        angle = "VERIFIED_WEBSITE_ISSUE"
        angle_reason = f"Verified finding: {verified_issues[0]}."
        service = "Targeted website fix and mobile conversion cleanup"
    elif opp_type == "WELL_BUILT_WEBSITE":
        angle = "SKIP_STRONG_WEBSITE"
        angle_reason = "Existing website is already modern with HTTPS and clear enquiry paths — no forced redesign pitch."
        service = "None (skip recommended)"
        skip_recommended = True
        skip_reason = "No verified website gap found; better to focus effort on higher-opportunity leads."
    else:
        angle = "UNCERTAIN_WEBSITE_CAUTIOUS"
        angle_reason = "No definitive defect verified — keeping outreach cautious and focused on genuine value."
        service = "Optional website and enquiry-flow improvements"

    if lead.website_url:
        presence = f"Website listed ({ws.replace('_', ' ').lower()})"
        if booking_platform:
            presence += f" + {booking_platform}"
    elif booking_platform:
        presence = f"Runs through {booking_platform} without a standalone website"
    elif lead.social_url:
        presence = "Social profile listed without a standalone website"
    else:
        presence = "No standalone website found"

    return BusinessDossier(
        business_name=lead.business_name,
        short_brand=brand,
        city=city,
        country_code=cc,
        niche_key=niche_key,
        what_they_do=what_they_do,
        target_customers=audience_default,
        services_mentioned=services,
        website_status=ws,
        digital_presence_summary=presence,
        booking_platform=booking_platform,
        verified_strengths=strengths,
        verified_issues=verified_issues,
        uncertainties=uncertainties,
        recommended_service=service,
        outreach_angle=angle,
        angle_reason=angle_reason,
        skip_recommended=skip_recommended,
        skip_reason=skip_reason,
        detected_language=str(lang_info["name"]),
        language_code=str(lang_info["code"]).split("-", 1)[0],
        confidence_score=int(lang_info.get("confidence_score") or 55),
        detection_reason=str(lang_info.get("detection_reason") or ""),
    )


def _natural_greeting(brand: str, channel: str, lang: str, seed: int) -> str:
    if lang == "fr":
        return f"Bonjour l'équipe {brand}," if channel == "email" else f"Bonjour {brand},"
    if lang == "de":
        return f"Guten Tag," if channel == "email" else f"Hallo {brand}-Team,"
    if lang == "es":
        return f"Hola equipo de {brand}," if channel in ("email", "facebook") else f"Hola,"
    if lang == "nl":
        return f"Hallo team van {brand},"
    if lang == "ar":
        return f"مرحباً فريق {brand}،"
    if lang == "ms":
        return f"Salam pasukan {brand},"
    if lang == "zh":
        return f"您好 {brand} 团队，"
    if lang == "it":
        return f"Buongiorno team {brand}," if channel == "email" else f"Ciao,"
    if lang == "pt":
        return f"Olá equipa {brand},"
    # English: natural, never awkward "Hey [Long Business Name] —"
    if channel == "email":
        return f"Hi {brand} team," if len(brand) <= 28 else "Hello,"
    if channel == "instagram":
        return "Hi there." if seed % 2 == 0 else "Hello."
    if channel == "facebook":
        return f"Hi {brand} team," if len(brand) <= 26 else "Hi there,"
    # WhatsApp: polite, natural, grounded
    return "Hello," if seed % 2 == 0 else f"Hi {brand} team," if len(brand) <= 22 else "Hi there,"


def _compose_english(dossier: BusinessDossier, *, variant: int, gb: bool) -> dict[str, str]:
    brand = dossier.short_brand
    city = dossier.city
    inquiries = "enquiries" if gb else "inquiries"
    loc = f" in {city}" if city else ""
    service_detail = dossier.services_mentioned[0] if dossier.services_mentioned else dossier.what_they_do
    is_app = dossier.outreach_angle == "MOBILE_APP_OPPORTUNITY"
    role = "Mhide, an independent web and mobile app developer" if is_app else "Mhide, an independent web developer"

    seed = variant
    em_greet = _natural_greeting(brand, "email", "en", seed)
    wa_greet = _natural_greeting(brand, "whatsapp", "en", seed)
    ig_greet = _natural_greeting(brand, "instagram", "en", seed)
    fb_greet = _natural_greeting(brand, "facebook", "en", seed)

    angle = dossier.outreach_angle
    if angle in ("SKIP_STRONG_WEBSITE", "SKIP_ENTERPRISE"):
        note = (
            f"No outreach recommended: {dossier.angle_reason} "
            "Focus daily effort on businesses with a clear, verified opportunity."
        )
        return {
            "email_subject": f"Skip recommended — {brand}",
            "email_body": note,
            "whatsapp_message": note,
            "instagram_dm": note,
            "facebook_message": note,
        }

    if angle == "BOOKING_PLATFORM_INDEPENDENT_SITE":
        plat = dossier.booking_platform or "your booking platform"
        openings = (
            f"I spent a few minutes looking at {brand}{loc} and saw you take bookings through {plat}.",
            f"While researching {dossier.what_they_do}{loc}, I saw {brand} handles appointments through {plat}.",
            f"I was reviewing how {brand}{loc} presents its services online and noticed clients book via {plat}.",
        )
        op = openings[seed % len(openings)]
        wa = (
            f"{wa_greet} {op} Having a dedicated branded site alongside {plat} lets {dossier.target_customers} see your services, pricing, and photos in one place before clicking straight to book. "
            f"I'm {role}. Is an independent website something you've considered?"
        )
        em_subj = f"Branded website alongside {plat} for {brand}"
        em_body = (
            f"{em_greet}\n\n"
            f"{op} {plat} is handy for scheduling, though a separate branded website gives {dossier.target_customers} a dedicated home to explore your treatments, pricing, and work before booking directly through your existing link.\n\n"
            f"I'm {role}, and I build simple, mobile-friendly sites that plug cleanly into tools like {plat}.\n\n"
            f"Would it be helpful if I shared two brief ideas for how that could be structured?\n\n"
            f"Best,\nMhide"
        )
        ig = (
            f"{ig_greet} Saw {brand} uses {plat} for bookings{loc}. Have you thought about pairing it with your own site for treatments and pricing, "
            f"while keeping {plat} for scheduling? I'm {role} — happy to share a quick thought if relevant."
        )
        fb = (
            f"{fb_greet} {op} A simple website connected to {plat} gives new customers an easier way to check your services and pricing before booking. "
            f"I'm {role}. Would you be open to two short ideas on how that could look?"
        )
        return {"email_subject": em_subj, "email_body": em_body, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}

    if angle == "NO_INDEPENDENT_WEBSITE":
        cautious = bool(dossier.uncertainties)
        openings = (
            f"While looking up {service_detail}{loc}, I didn't find a standalone website for {brand}.",
            f"I was researching {brand}{loc} and wasn't able to locate an independent website listing your services.",
            f"When searching for {brand}{loc}, I saw directory/social references rather than a dedicated business website.",
        )
        op = openings[seed % len(openings)]
        if cautious:
            wa = (
                f"{wa_greet} {op} Do you already have a site I missed, or mostly take {inquiries} directly? "
                f"I'm {role} — if you're ever considering a straightforward site for services and {inquiries}, I'd be glad to share a short outline."
            )
        else:
            wa = (
                f"{wa_greet} {op} A clear, mobile-ready site helps {dossier.target_customers} understand what you offer and reach out without hunting through listings. "
                f"I'm {role}. Is launching a simple website on your radar?"
            )
        em_subj = f"Website question regarding {brand}" if cautious else f"Simple website idea for {brand}"
        em_body = (
            f"{em_greet}\n\n"
            f"{op} {'If you already have one live that I missed, please disregard this.' if cautious else f'Having one clean place for your services, details, and easy {inquiries} makes it simpler for {dossier.target_customers} to choose you.'}\n\n"
            f"I'm {role}, and I build practical, fast websites for independent businesses.\n\n"
            f"Would a short, no-obligation outline of what a straightforward site could include be useful?\n\n"
            f"Best,\nMhide"
        )
        ig = (
            f"{ig_greet} Quick question — does {brand} have a dedicated website{loc}, or are most {inquiries} handled here? "
            f"I'm {role} and build clean service sites for local businesses. Let me know if it's ever useful to chat."
        )
        fb = (
            f"{fb_greet} {op} I'm {role}, and I help local businesses put together clear websites for services and direct {inquiries}. "
            f"If you don't currently have a standalone site and would like two practical suggestions, I'd be happy to send them."
        )
        return {"email_subject": em_subj, "email_body": em_body, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}

    if angle == "SEO_AND_SERVICE_PAGES":
        openings = (
            f"I looked through {brand}'s website{loc} — the business clearly comes across well, and your service details are genuine strengths.",
            f"While reviewing {brand}'s site{loc}, I noticed a straightforward opportunity around how your individual service pages are described for search.",
        )
        op = openings[seed % len(openings)]
        wa = (
            f"{wa_greet} {op} Refining page titles, descriptions, and clear service sections can make it easier for {dossier.target_customers} to find you locally — no ranking guarantees, just solid fundamentals. "
            f"I'm {role}. Open to two specific notes?"
        )
        em_subj = f"Local search clarity on {brand}'s site"
        em_body = (
            f"{em_greet}\n\n"
            f"{op} Right now, a few foundational tags and headings look incomplete, which can make it harder for {dossier.target_customers} to understand each service from search results.\n\n"
            f"I'm {role} and help businesses tighten service pages and local search foundations without unnecessary redesigns.\n\n"
            f"Would you like me to reply with the two small areas I spotted?\n\n"
            f"Best,\nMhide"
        )
        ig = (
            f"{ig_greet} Looked at {brand}'s site{loc} — noticed a couple of small service-page tweaks that could help local search clarity. "
            f"I'm {role}. Happy to send two brief notes if helpful."
        )
        fb = (
            f"{fb_greet} {op} Improving the page metadata and service structure is a practical step toward helping local customers discover you. "
            f"I'm {role}. Would it be useful if I shared the two specifics?"
        )
        return {"email_subject": em_subj, "email_body": em_body, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}

    if angle == "VERIFIED_WEBSITE_ISSUE":
        issue = dossier.verified_issues[0] if dossier.verified_issues else "a small mobile usability gap"
        if dossier.website_status in ("CONFIRMED_OFFLINE", "DNS_FAILURE", "SSL_OR_TLS_ERROR"):
            openings = (
                f"When I tried visiting the website listed for {brand}{loc}, {issue}.",
                f"I looked up {brand}{loc} to review your {service_detail}, and noted that {issue}.",
            )
            op = openings[seed % len(openings)]
            wa = (
                f"{wa_greet} {op} If you've moved to a new address feel free to ignore this, otherwise visitors looking up your services may struggle to reach you. "
                f"I'm {role}. Would you like a short note on what I saw?"
            )
            em_subj = f"Checking {brand}'s listed website address"
            em_body = (
                f"{em_greet}\n\n"
                f"{op} If you've already switched domains, please disregard — I simply wanted to share what came up when I checked.\n\n"
                f"I'm {role}, and I help businesses restore or replace outdated websites cleanly.\n\n"
                f"Would it be helpful if I sent over the exact detail I observed?\n\n"
                f"Best,\nMhide"
            )
            ig = (
                f"{ig_greet} I tried checking the website listed for {brand}{loc} and noticed {issue}. "
                f"If you're using a different link now no worries — otherwise I'm {role} and happy to share what came up."
            )
            fb = (
                f"{fb_greet} {op} Wanted to flag it politely in case the link wasn't meant to be inactive. "
                f"I'm {role}. Let me know if you'd like the exact details."
            )
        else:
            openings = (
                f"I spent a few minutes on {brand}'s website{loc} and noticed {issue}.",
                f"Looking through {brand}'s site{loc} on a phone, {issue}.",
            )
            op = openings[seed % len(openings)]
            wa = (
                f"{wa_greet} {op} Tightening that one area makes it smoother for {dossier.target_customers} to navigate and get in touch without needing a full redesign. "
                f"I'm {role}. Interested in two quick practical notes?"
            )
            em_subj = f"Small website observation for {brand}"
            em_body = (
                f"{em_greet}\n\n"
                f"{op} Fixing that specific piece usually helps visitors understand your {service_detail} and make {inquiries} more comfortably on mobile.\n\n"
                f"I'm {role}, focusing on practical website improvements rather than unnecessary full rebuilds.\n\n"
                f"Would you like me to share the two quick adjustments I'd start with?\n\n"
                f"Best,\nMhide"
            )
            ig = (
                f"{ig_greet} Looked at {brand}'s site{loc} on mobile and noticed {issue}. "
                f"I'm {role}. Happy to send two simple pointers if you're updating things soon."
            )
            fb = (
                f"{fb_greet} {op} Addressing that one detail would make browsing services and sending {inquiries} easier on mobile. "
                f"I'm {role}. Open to two brief suggestions?"
            )
        return {"email_subject": em_subj, "email_body": em_body, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}

    if angle == "MOBILE_APP_OPPORTUNITY":
        wa = (
            f"{wa_greet} {brand}'s website{loc} already serves new visitors well. "
            f"Have you ever considered a lightweight branded app so regulars can rebook and check updates in a couple of taps? "
            f"I'm {role}. Worth a brief outline?"
        )
        em_subj = f"Repeat-booking app idea for {brand}"
        em_body = (
            f"{em_greet}\n\n"
            f"{brand}'s current website{loc} already presents your {service_detail} clearly for new visitors.\n\n"
            f"I'm {role}. For businesses with repeat clients, a lightweight branded mobile app can make rebooking and reminders simpler alongside the existing site.\n\n"
            f"Is that something worth a short two-bullet conversation?\n\n"
            f"Best,\nMhide"
        )
        ig = (
            f"{ig_greet} Your {city} site looks solid. Have you ever thought about a simple branded app for repeat clients to rebook easily? "
            f"I'm {role} — happy to share a brief thought if relevant."
        )
        fb = (
            f"{fb_greet} {brand}'s website already covers first-time visitors well. I'm {role}. "
            f"Have you considered a lightweight mobile app to make repeat bookings simpler for regulars?"
        )
        return {"email_subject": em_subj, "email_body": em_body, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}

    # UNCERTAIN_WEBSITE_CAUTIOUS — NEVER claim the site is broken or down!
    wa = (
        f"{wa_greet} I was researching {service_detail}{loc} and came to {brand}. "
        f"I'm {role} — I work with businesses on cleaner service pages, mobile experience, and direct {inquiries}. "
        f"Are any website updates on your roadmap right now?"
    )
    em_subj = f"Website improvements for {brand}"
    em_body = (
        f"{em_greet}\n\n"
        f"I was researching {service_detail}{loc} and looked at {brand}'s online presence. Because automated checks couldn't inspect every detail of your site, I'm not assuming anything needs fixing.\n\n"
        f"I'm {role}, and I help independent businesses improve how services and direct {inquiries} work on mobile and web.\n\n"
        f"Are any website or booking updates planned on your side this quarter?\n\n"
        f"Best,\nMhide"
    )
    ig = (
        f"{ig_greet} I'm {role}, working with {dossier.what_they_do}{loc}. "
        f"Are you planning any updates to how {brand} presents services or takes {inquiries} online?"
    )
    fb = (
        f"{fb_greet} I'm {role}, focused on clean service websites and smoother {inquiries} for {dossier.what_they_do}. "
        f"If website improvements are on {brand}'s list this year, I'd be glad to share relevant thoughts."
    )
    return {"email_subject": em_subj, "email_body": em_body, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}


def _compose_localized_non_en(dossier: BusinessDossier, *, variant: int) -> dict[str, str]:
    brand = dossier.short_brand
    city = dossier.city
    lang = dossier.language_code
    is_app = dossier.outreach_angle == "MOBILE_APP_OPPORTUNITY"
    cautious = dossier.outreach_angle == "UNCERTAIN_WEBSITE_CAUTIOUS"
    no_site = dossier.outreach_angle in ("NO_INDEPENDENT_WEBSITE", "BOOKING_PLATFORM_INDEPENDENT_SITE")
    em_g = _natural_greeting(brand, "email", lang, variant)
    wa_g = _natural_greeting(brand, "whatsapp", lang, variant)
    ig_g = _natural_greeting(brand, "instagram", lang, variant)
    fb_g = _natural_greeting(brand, "facebook", lang, variant)

    if dossier.skip_recommended:
        note = f"Recommandation : ignorer ({dossier.angle_reason})" if lang == "fr" else f"Skip recommended: {dossier.angle_reason}"
        return {"email_subject": f"Skip — {brand}", "email_body": note, "whatsapp_message": note, "instagram_dm": note, "facebook_message": note}

    if lang == "fr":
        role = "Mhide, développeur web et mobile indépendant" if is_app else "Mhide, développeur web indépendant"
        if no_site:
            wa = f"{wa_g} en recherchant {brand} à {city}, je n'ai pas trouvé de site dédié présentant vos services et vos coordonnées. Un site simple facilite les prises de contact depuis mobile. Je suis {role}. Est-ce un sujet que vous envisagez ?"
            subj = f"Site internet pour {brand}"
        elif cautious:
            wa = f"{wa_g} je m'appelle {role} et j'accompagne les entreprises locales sur la clarté de leurs services et demandes en ligne à {city}. Avez-vous des améliorations prévues pour votre site ?"
            subj = f"Évolution web pour {brand}"
        else:
            wa = f"{wa_g} j'ai consulté la présence en ligne de {brand} à {city} et identifié une amélioration ciblée pour faciliter les demandes clients. Je suis {role}. Souhaitez-vous que je vous partage deux pistes concrètes ?"
            subj = f"Observation web pour {brand}"
        ig = f"{ig_g} Petite question : gérez-vous vos demandes à {city} surtout ici ou via un site dédié ? Je suis {role}."
        fb = f"{fb_g} Je suis {role}. Je peux vous envoyer deux suggestions simples pour faciliter la présentation de vos services et vos demandes à {city} si cela vous intéresse."
        em = f"{em_g}\n\n{wa}\n\nBien cordialement,\nMhide"
    elif lang == "de":
        role = "Mhide, selbstständiger Web- und App-Entwickler" if is_app else "Mhide, selbstständiger Webentwickler"
        if no_site:
            wa = f"{wa_g} bei der Recherche zu {brand} in {city} habe ich keine eigene Website für Leistungen und Anfragen gefunden. Eine klare Seite erleichtert Kunden die Kontaktaufnahme. Ich bin {role}. Ist eine eigene Website für Sie aktuell ein Thema?"
            subj = f"Website für {brand}"
        elif cautious:
            wa = f"{wa_g} ich bin {role} und unterstütze Betriebe in {city} bei klaren Leistungsseiten und einfachen Anfragen. Stehen bei Ihnen aktuell Website-Verbesserungen an?"
            subj = f"Kurze Frage zur Website von {brand}"
        else:
            wa = f"{wa_g} ich habe mir den Online-Auftritt von {brand} in {city} angesehen und einen konkreten Punkt bemerkt, der mobile Anfragen erleichtert. Ich bin {role}. Soll ich Ihnen zwei kurze Hinweise senden?"
            subj = f"Kurzer Hinweis zu {brand}"
        ig = f"{ig_g} kurze Frage: Laufen Anfragen in {city} bei Ihnen hauptsächlich über Social Media oder über eine eigene Website? Ich bin {role}."
        fb = f"{fb_g} Ich bin {role}. Wenn Sie möchten, schicke ich Ihnen zwei sachliche Vorschläge für einen übersichtlicheren Service- und Anfrageablauf in {city}."
        em = f"{em_g}\n\n{wa}\n\nFreundliche Grüße,\nMhide"
    elif lang == "es":
        role = "Mhide, desarrollador web y móvil independiente" if is_app else "Mhide, desarrollador web independiente"
        if no_site:
            wa = f"{wa_g} buscando {brand} en {city} no encontré una web propia con servicios y contacto directo. Una página clara facilita que nuevos clientes escriban desde el móvil. Soy {role}. ¿Es algo que os hayáis planteado?"
            subj = f"Web para {brand}"
        elif cautious:
            wa = f"{wa_g} soy {role} y ayudo a negocios locales en {city} a presentar mejor sus servicios y facilitar consultas. ¿Tenéis previstas mejoras en vuestra web?"
            subj = f"Consulta sobre la web de {brand}"
        else:
            wa = f"{wa_g} revisé la presencia online de {brand} en {city} y vi un ajuste concreto que facilitaría las consultas en móvil. Soy {role}. ¿Os envío dos ideas breves?"
            subj = f"Idea breve para {brand}"
        ig = f"{ig_g} pregunta rápida: ¿en {city} gestionáis consultas principalmente por aquí o con web propia? Soy {role}."
        fb = f"{fb_g} Soy {role}. Si os viene bien, puedo compartir dos ideas prácticas para facilitar que los clientes consulten servicios y os contacten en {city}."
        em = f"{em_g}\n\n{wa}\n\nUn saludo,\nMhide"
    elif lang == "nl":
        role = "Mhide, zelfstandig web- en app-ontwikkelaar" if is_app else "Mhide, zelfstandig webontwikkelaar"
        wa = (
            f"{wa_g} bij het opzoeken van {brand} in {city} vond ik geen eigen website met diensten en contact. Ik ben {role}. Is een eenvoudige website iets waar jullie over nadenken?"
            if no_site
            else f"{wa_g} ik ben {role} en help bedrijven in {city} met duidelijke dienstenpagina's en makkelijke aanvragen. Staan er website-verbeteringen op de planning?"
        )
        subj = f"Website voor {brand}" if no_site else f"Korte vraag voor {brand}"
        ig = f"{ig_g} korte vraag: komen aanvragen in {city} vooral via socials of via een eigen site? Ik ben {role}."
        fb = f"{fb_g} Ik ben {role}. Zal ik twee korte suggesties delen voor een duidelijker aanvraagproces in {city}?"
        em = f"{em_g}\n\n{wa}\n\nMet vriendelijke groet,\nMhide"
    elif lang == "ar":
        role = "Mhide، مطوّر مواقع وتطبيقات مستقل" if is_app else "Mhide، مطوّر مواقع مستقل"
        wa = (
            f"{wa_g} عند البحث عن {brand} في {city} لم أجد موقعاً مستقلاً يعرض الخدمات وطريقة التواصل المباشر. أنا {role}. هل تفكرون في إطلاق موقع بسيط وواضح؟"
            if no_site
            else f"{wa_g} أنا {role} وأساعد الشركات في {city} على تحسين عرض الخدمات وتسهيل تواصل العملاء عبر الجوال. هل لديكم خطط لتحديث موقعكم؟"
        )
        subj = f"فكرة موقع لـ {brand}" if no_site else f"اقتراح بسيط لـ {brand}"
        ig = f"{ig_g} سؤال سريع: هل تستقبلون الطلبات في {city} عبر السوشيال ميديا فقط أم عبر موقع خاص؟ أنا {role}."
        fb = f"{fb_g} أنا {role}. يسعدني مشاركة فكرتين عمليتين لتسهيل استعراض الخدمات والتواصل في {city} إن كان ذلك مناسباً."
        em = f"{em_g}\n\n{wa}\n\nمع التحية،\nMhide"
    elif lang == "ms":
        role = "Mhide, pembangun web dan aplikasi bebas" if is_app else "Mhide, pembangun web bebas"
        wa = (
            f"{wa_g} semasa mencari {brand} di {city}, saya tidak jumpa laman web sendiri untuk senarai perkhidmatan dan pertanyaan terus. Saya {role}. Adakah laman web ringkas dalam perancangan anda?"
            if no_site
            else f"{wa_g} saya {role}, membantu perniagaan di {city} menambah baik paparan servis dan memudahkan pertanyaan pelanggan. Ada rancangan untuk kemas kini laman web anda?"
        )
        subj = f"Cadangan laman web untuk {brand}"
        ig = f"{ig_g} soalan ringkas: tempahan di {city} diuruskan melalui DM sahaja atau ada laman web sendiri? Saya {role}."
        fb = f"{fb_g} Saya {role}. Jika sesuai, saya boleh kongsikan dua cadangan ringkas untuk memudahkan pelanggan di {city} menghubungi anda."
        em = f"{em_g}\n\n{wa}\n\nSalam hormat,\nMhide"
    elif lang == "zh":
        role = "Mhide，独立网站与移动应用开发者" if is_app else "Mhide，独立网站开发者"
        wa = (
            f"{wa_g}搜索 {brand}（{city}）时暂未找到展示服务与联系入口的独立官网。我是 {role}。不知您是否有考虑上线简洁清晰的企业网站？"
            if no_site
            else f"{wa_g}我是 {role}，协助{city}的商家优化服务展示与手机端咨询体验。近期有计划调整网站吗？"
        )
        subj = f"关于 {brand} 的网站建议"
        ig = f"{ig_g}请问在{city}目前主要通过社交媒体接单，还是已有独立网站？我是 {role}。"
        fb = f"{fb_g}我是 {role}。如有需要，我可以分享两条简洁建议，方便客户更直观了解您的服务。"
        em = f"{em_g}\n\n{wa}\n\n此致，\nMhide"
    elif lang == "it":
        role = "Mhide, sviluppatore web e app indipendente" if is_app else "Mhide, sviluppatore web indipendente"
        wa = (
            f"{wa_g} cercando {brand} a {city} non ho trovato un sito dedicato con servizi e contatti chiari. Sono {role}. State valutando un sito semplice?"
            if no_site
            else f"{wa_g} sono {role} e aiuto le attività a {city} a rendere più chiari servizi e richieste da smartphone. Avete aggiornamenti previsti per il sito?"
        )
        subj = f"Sito web per {brand}"
        ig = f"{ig_g} domanda veloce: a {city} ricevete richieste solo qui o avete anche un sito dedicato? Sono {role}."
        fb = f"{fb_g} Sono {role}. Se può essere utile, condivido due spunti pratici per facilitare le richieste a {city}."
        em = f"{em_g}\n\n{wa}\n\nCordiali saluti,\nMhide"
    elif lang == "pt":
        role = "Mhide, programador web e mobile independente" if is_app else "Mhide, programador web independente"
        wa = (
            f"{wa_g} ao pesquisar {brand} em {city} não encontrei um site próprio com serviços e contacto direto. Sou {role}. Já consideraram lançar um site simples?"
            if no_site
            else f"{wa_g} sou {role} e ajudo negócios em {city} a melhorar a apresentação dos serviços e contactos no telemóvel. Têm melhorias previstas para o site?"
        )
        subj = f"Site para {brand}"
        ig = f"{ig_g} pergunta rápida: em {city} recebem pedidos apenas por aqui ou também por site próprio? Sou {role}."
        fb = f"{fb_g} Sou {role}. Se fizer sentido, partilho duas ideias práticas para facilitar pedidos em {city}."
        em = f"{em_g}\n\n{wa}\n\nCom os melhores cumprimentos,\nMhide"
    else:
        return _compose_english(dossier, variant=variant, gb=False)

    return {"email_subject": subj, "email_body": em, "whatsapp_message": wa, "instagram_dm": ig, "facebook_message": fb}


def audit_channel_message(
    *,
    channel: str,
    text: str,
    dossier: BusinessDossier,
    include_portfolio: bool = False,
) -> ChannelQualityReport:
    """Evaluate a single generated channel message against accuracy, tone, length, and spam rules."""
    if dossier.skip_recommended:
        return ChannelQualityReport(passed=True, quality_score=100, issues=[], word_count=len(text.split()))

    score = 100
    issues: list[str] = []
    low = (text or "").lower()
    words = len((text or "").split())

    for pat, label in _BANNED_PHRASES:
        if re.search(pat, low):
            score -= 25
            issues.append(label)

    # Never allow awkward "Hey [Business Name] —"
    if re.search(r"^\s*hey\s+.+\s*[—-]", (text or "").strip(), re.IGNORECASE):
        score -= 20
        issues.append("Awkward 'Hey [business name] —' opener")

    # Never claim broken/down site when website status is uncertain
    if dossier.outreach_angle == "UNCERTAIN_WEBSITE_CAUTIOUS":
        if any(p in low for p in ("isn't loading", "not loading", "is down", "broken", "failed to load", "error page")):
            score -= 40
            issues.append("Unsupported website failure claim on uncertain site")

    # No portfolio URL unless explicitly requested
    if not include_portfolio and _URL_RE.search(text or ""):
        score -= 20
        issues.append("Unexpected URL/portfolio link included")

    # Length guard (soft for non-Latin scripts where spaces differ)
    if dossier.language_code not in ("zh", "ja", "ko"):
        if channel == "whatsapp" and (words < 18 or words > 95):
            score -= 10
            issues.append(f"WhatsApp length ({words} words) outside natural range (25–85)")
        elif channel == "instagram" and words > 75:
            score -= 10
            issues.append(f"Instagram DM too long ({words} words)")
        elif channel == "email" and words > 165:
            score -= 10
            issues.append(f"Email too long ({words} words)")

    if "mhide" not in low:
        score -= 15
        issues.append("Missing sender introduction (Mhide)")

    score = max(0, min(100, score))
    return ChannelQualityReport(passed=(score >= 75 and not any("Unsupported" in i for i in issues)), quality_score=score, issues=issues, word_count=words)


def _repair_once(text: str, dossier: BusinessDossier) -> str:
    """Single lightweight deterministic repair pass stripping banned/risky wording."""
    repaired = text
    for pat, _ in _BANNED_PHRASES:
        repaired = re.sub(pat, "", repaired, flags=re.IGNORECASE)
    repaired = _URL_RE.sub("", repaired)
    repaired = re.sub(r"^\s*hey\s+[^,\n—-]{2,40}\s*[—-]\s*", "Hello, ", repaired, flags=re.IGNORECASE)
    repaired = re.sub(r"\s{2,}", " ", repaired).strip()
    if "mhide" not in repaired.lower():
        repaired = f"{repaired} — Mhide, an independent web developer."
    return repaired


def compose_multichannel_outreach(
    lead: Lead,
    *,
    variant: int | None = None,
    include_portfolio: bool = False,
) -> dict[str, Any]:
    """Build dossier + 4 distinct channel messages + quality checks (with max 1 repair pass)."""
    dossier = build_business_dossier(lead)
    seed_hash = int(hashlib.sha256(f"{lead.id}|{lead.business_name}".encode("utf-8")).hexdigest()[:8], 16)
    effective_variant = seed_hash if variant is None else int(variant)
    gb = dossier.country_code in ("GB", "AU", "NZ", "IE")

    if dossier.language_code == "en":
        drafts = _compose_english(dossier, variant=effective_variant, gb=gb)
    else:
        drafts = _compose_localized_non_en(dossier, variant=effective_variant)

    proj = match_portfolio_project(
        niche_key=lead.niche_key,
        business_name=lead.business_name,
        specialty=lead.brand_summary or "",
        is_mobile_app_pitch=(dossier.outreach_angle == "MOBILE_APP_OPPORTUNITY"),
    )
    if include_portfolio and proj and not dossier.skip_recommended:
        suffix = f" Relevant example: {proj.name} ({proj.url})."
        drafts["email_body"] = f"{drafts['email_body'].rstrip()}\n\n{suffix.strip()}"

    quality_reports: dict[str, dict[str, Any]] = {}
    channel_map = (
        ("whatsapp", "whatsapp_message"),
        ("email", "email_body"),
        ("instagram", "instagram_dm"),
        ("facebook", "facebook_message"),
    )
    for ch, field_name in channel_map:
        rep = audit_channel_message(
            channel=ch,
            text=drafts[field_name],
            dossier=dossier,
            include_portfolio=include_portfolio,
        )
        if not rep.passed and not dossier.skip_recommended:
            repaired_text = _repair_once(drafts[field_name], dossier)
            drafts[field_name] = repaired_text
            rep2 = audit_channel_message(
                channel=ch,
                text=repaired_text,
                dossier=dossier,
                include_portfolio=include_portfolio,
            )
            rep2.repair_attempted = True
            rep = rep2
        quality_reports[ch] = rep.to_dict()

    avg_score = round(sum(r["quality_score"] for r in quality_reports.values()) / len(quality_reports))

    return {
        "lead_id": lead.id,
        "business_name": lead.business_name,
        "detected_language": dossier.detected_language,
        "language_code": dossier.language_code,
        "language_name": dossier.detected_language,
        "confidence_score": dossier.confidence_score,
        "detection_reason": dossier.detection_reason,
        "sales_angle": dossier.outreach_angle,
        "outreach_angle": dossier.outreach_angle,
        "angle_reason": dossier.angle_reason,
        "recommended_service": dossier.recommended_service,
        "skip_recommended": dossier.skip_recommended,
        "skip_reason": dossier.skip_reason,
        "variant": effective_variant % 1000,
        "include_portfolio": include_portfolio,
        "matched_portfolio": proj.to_dict() if (include_portfolio and proj) else None,
        "matched_portfolio_note": (
            f"Matched example available: {proj.name} ({proj.url})" if (proj and not dossier.skip_recommended) else None
        ),
        "dossier": dossier.to_dict(),
        "quality_score": avg_score,
        "quality_report": quality_reports,
        "email_subject": drafts["email_subject"],
        "email_body": drafts["email_body"],
        "instagram_dm": drafts["instagram_dm"],
        "facebook_message": drafts["facebook_message"],
        "whatsapp_message": drafts["whatsapp_message"],
    }
