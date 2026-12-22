"""Pluggable copywriter adapters: varied, transparent, non-template B2B outreach."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

import httpx

from app.adapters.base import CopyContext, CopywriterAdapter, DraftEmail
from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

OPT_OUT_LINE = "If this isn't relevant, just reply 'no' and I won't reach out again."

_INTERNAL_NOTE_MARKERS = (
    "verify speed manually",
    "verify manually",
    "automated check",
    "timed out during check",
    "cloudflare/bot verification",
)


def _short_brand(name: str) -> str:
    clean = re.sub(r"\s+", " ", (name or "").strip())
    if len(clean) <= 42:
        return clean
    return clean.split(" - ", 1)[0].split(" | ", 1)[0][:42].strip()


def _format_signature(ctx: CopyContext) -> str:
    lines = [ctx.sender_name.strip() or "Mhide"]
    if ctx.sender_title.strip():
        lines.append(ctx.sender_title.strip())
    return "\n".join(lines)


def _hash_int(seed: str) -> int:
    return int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16)


def _filter_usable_reasons(reasons: list[str]) -> list[str]:
    usable: list[str] = []
    for r in reasons:
        clean = (r or "").strip()
        if not clean:
            continue
        low = clean.lower()
        if any(marker in low for marker in _INTERNAL_NOTE_MARKERS):
            continue
        usable.append(clean)
    return usable


def _niche_detail(niche_label: str) -> tuple[str, str]:
    """Return (business_noun, concrete_customer_action)."""
    low = (niche_label or "").lower()
    if "barber" in low:
        return "barbershop", "check haircut prices and book a chair"
    if "nail" in low:
        return "nail spa", "see services, pricing, and book an appointment"
    if "tan" in low:
        return "tanning studio", "check packages, hours, and book a session"
    if "allergy" in low or "asthma" in low:
        return "clinic", "check treatments, patient info, and book an appointment"
    if "dent" in low or "orthodont" in low:
        return "dental practice", "book an appointment or check treatments"
    if "med-spa" in low or "aesthetic" in low:
        return "med-spa", "browse treatments and book a consultation"
    if "law" in low or "attorney" in low:
        return "law firm", "understand practice areas and request a consult"
    if "account" in low or "tax" in low:
        return "accounting firm", "review services and book an intro call"
    if "roof" in low or "contract" in low:
        return "contracting company", "see past work and request an estimate"
    if "plumb" in low:
        return "plumbing business", "see coverage areas and call or book a job"
    if "hvac" in low:
        return "HVAC company", "check services and request a quote"
    if "real estate" in low:
        return "agency", "browse listings and reach out"
    if "hotel" in low or "guest" in low:
        return "hotel", "check rooms and book directly"
    if "salon" in low or "barber" in low or "spa" in low:
        return "salon", "check services, pricing, and book a slot"
    if "interior" in low or "architect" in low:
        return "studio", "view projects and enquire"
    if "clinic" in low or "physio" in low:
        return "clinic", "check services and book an appointment"
    if "restaurant" in low:
        return "restaurant", "check the menu, hours, and reserve a table"
    if "gym" in low or "fitness" in low or "pilates" in low:
        return "studio", "see the schedule and sign up for a first session"
    return "business", "see what you offer and get in touch"


def classify_situation(ctx: CopyContext) -> str:
    """Classify prospect situation (A–F) before selecting communication structure."""
    usable = _filter_usable_reasons(ctx.audit_reasons)
    joined = " ".join(usable).lower()

    if not ctx.website_url or "no website listed" in joined:
        return "A"
    if "social/link-in-bio" in joined or "redirects straight to a social" in joined:
        return "A"
    if any(k in joined for k in ("parked", "expired", "coming soon", "http error", "could not be reached", "broken ssl")):
        return "D"
    if any(k in joined for k in ("not secure", "http", "ssl", "viewport", "booking", "contact form")) or (
        ctx.mobile_pagespeed_score is not None and ctx.mobile_pagespeed_score < 65
    ):
        return "C"
    if any(k in joined for k in ("copyright", "legacy builder")):
        return "B"
    if ctx.audit_reasons and not usable:
        return "F"
    if ctx.website_url and ctx.need_score < 45:
        return "E"
    return "F"


def _compose_distinct_email(ctx: CopyContext) -> tuple[str, str, str, str]:
    """Vary entire email *structure*, angle, and CTA across prospects.

    Always transparent that Mhide builds websites, zero empty reassurance filler,
    and zero forced 'observation -> Not sure if -> question' repetition.
    """
    brand = _short_brand(ctx.business_name)
    city = ctx.city.strip()
    noun, customer_action = _niche_detail(ctx.inferred_specialty or ctx.niche_label)
    situation = classify_situation(ctx)
    reasons = _filter_usable_reasons(ctx.audit_reasons)
    joined = " ".join(reasons).lower()
    sig = _format_signature(ctx)

    # Use hash across full business identity to rotate *entire structures*, not word swaps
    style = _hash_int(f"{brand}|{city}|{ctx.website_url or 'none'}") % 4
    greeting = ("Hi there,", f"Hi {brand} team,", f"Hello {brand},", f"Hi {brand} team,")[style]

    # ---------- SITUATION A: Missing website or social-only ----------
    if situation == "A":
        is_social = "social/link-in-bio" in joined or "redirects straight to a social" in joined

        if is_social:
            if style == 0:
                # Structure: Transparent role -> concrete gap -> direct offer (statement, no question)
                subject_1 = f"{brand} — standalone website"
                body_1 = (
                    f"{greeting}\n\n"
                    f"I build websites for local businesses. Your listing for {brand} in {city} currently links out to social media rather than a site of your own.\n\n"
                    f"If you'd like a single page where new clients can {customer_action} without digging through posts, I can put together a quick homepage concept for you to look at.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 1:
                # Structure: Ultra-short direct note
                subject_1 = f"Website for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"{brand}'s online link goes straight to social right now. I'm a web developer and build clean, dedicated sites for businesses like yours — gives new people in {city} one clear place to {customer_action}.\n\n"
                    f"Reply if you'd like to see a brief example layout.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 2:
                # Structure: Customer journey angle first
                subject_1 = f"Booking & services page for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Someone looking up a {noun} in {city} and clicking {brand} ends up on a social profile, which makes it harder to quickly {customer_action}.\n\n"
                    f"I design straightforward websites to solve that exact gap. Happy to sketch a direction specifically for {brand} if building a site is on your list.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                # Structure: Practical question + transparent reason
                subject_1 = f"{brand} online presence"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Have you thought about moving {brand} beyond social media with a dedicated website? I'm a freelance web developer and work on clean, focused sites that make it easier for local clients to {customer_action}.\n\n"
                    f"Let me know if you want to see a quick homepage mockup tailored to {brand}.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )

            body_2 = (
                f"{greeting}\n\n"
                f"Following up on my note about setting up a standalone page for {brand} so visitors can {customer_action} in one place. "
                f"Let me know if you'd like to see a sample layout.\n\n"
                f"Best,\n{sig}"
            )
        else:
            if style == 0:
                subject_1 = f"Building a site for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"I'm a freelance web developer working with independent businesses. Your {city} map listing for {brand} doesn't have a website attached, so new clients have to rely on phone calls or word of mouth to learn what you do.\n\n"
                    f"If you'd like a clear site where people can {customer_action}, I can draft a simple homepage concept for {brand}.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 1:
                subject_1 = f"{brand} website"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Reaching out because {brand} in {city} doesn't have a website listed online. I build clean, easy-to-manage websites that help a {noun} let new visitors {customer_action}.\n\n"
                    f"Just reply if you'd like to talk through what a simple first version could look like.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 2:
                subject_1 = f"Simple site idea for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"When people in {city} search for a {noun}, having your own page gives them an instant way to {customer_action}. I build those sites directly for small teams without agency overhead.\n\n"
                    f"If launching a site for {brand} is on your roadmap, I can send over a rough homepage direction.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} — web presence in {city}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Is putting a website live for {brand} something you've planned? I develop clean sites for local businesses — giving clients in {city} a straightforward place to {customer_action}.\n\n"
                    f"Happy to share a short outline or homepage concept whenever the timing fits.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )

            body_2 = (
                f"{greeting}\n\n"
                f"Checking back briefly on my earlier email about a website for {brand}. "
                f"If building a site is something you'd like to look at this quarter, reply here and I'll send a clear starting outline.\n\n"
                f"Best,\n{sig}"
            )

    # ---------- SITUATION D: Inaccessible / parked / HTTP error ----------
    elif situation == "D":
        subject_1 = f"{brand}'s website link" if style % 2 == 0 else f"Heads-up: {brand} site"
        if "parked" in joined or "expired" in joined or "coming soon" in joined:
            detail = f"The link for {brand} currently opens to a placeholder page rather than a live site."
        else:
            detail = f"When I tried opening {brand}'s website earlier, it failed to load on my end."
        body_1 = (
            f"{greeting}\n\n"
            f"{detail} I build and maintain business websites, so I wanted to flag it in case it wasn't intentional.\n\n"
            f"If you're planning a replacement or need help getting it back up cleanly, reply here and I'm glad to take a look.\n\n"
            f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
        )
        body_2 = (
            f"{greeting}\n\n"
            f"Bumping my note about {brand}'s link in case it got missed. Reply if you'd like a hand checking or rebuilding it.\n\n"
            f"Best,\n{sig}"
        )

    # ---------- SITUATION C: Usability / security / speed / CTA ----------
    elif situation == "C":
        if "not secure" in joined or "http" in joined or "ssl" in joined:
            if style % 2 == 0:
                subject_1 = f"HTTPS warning on {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Your website loads over HTTP right now, so Chrome displays a 'Not Secure' warning to visitors. I'm a web developer and help businesses fix security issues and modernize older sites.\n\n"
                    f"Usually HTTPS is a straightforward host fix, and if you're also planning a wider refresh I can show you how a cleaner layout for {brand} could work.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} site security"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Flagging a quick issue on {brand}'s website: browsers mark it as not secure because it lacks HTTPS. Owners rarely see that on cached devices.\n\n"
                    f"I handle site fixes and redesigns directly — reply if you'd like details on getting it resolved.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
        elif ctx.mobile_pagespeed_score is not None and ctx.mobile_pagespeed_score < 65:
            subject_1 = f"{brand} mobile load speed"
            body_1 = (
                f"{greeting}\n\n"
                f"I ran a speed check on {brand}'s site and mobile performance came back at {ctx.mobile_pagespeed_score}/100. I'm a web developer and focus on fast, clear sites that load cleanly on phones.\n\n"
                f"If improving mobile performance is something you want to tackle, I can send over the main bottlenecks I saw.\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        elif "viewport" in joined:
            subject_1 = f"{brand} mobile layout"
            body_1 = (
                f"{greeting}\n\n"
                f"{brand}'s site doesn't appear to adapt properly for phone screens, which makes it harder for mobile visitors to {customer_action}.\n\n"
                f"I redesign sites so they read cleanly on desktop and mobile alike. Reply if you'd like a brief overview of what I'd update.\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        else:
            if style % 2 == 0:
                subject_1 = f"Navigating {brand}'s homepage"
                body_1 = (
                    f"{greeting}\n\n"
                    f"I'm a web developer who works on service-business sites. On {brand}'s homepage, the main path for someone to {customer_action} isn't very prominent right now.\n\n"
                    f"Tightening that layout so visitors know where to go immediately makes a real difference. Happy to share a quick layout sketch for that top section if useful.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} homepage layout"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Opening {brand}'s site, it takes a bit of hunting to figure out how to {customer_action}. I rebuild business homepages to make those core actions immediate and clear.\n\n"
                    f"Reply if you'd like to see a quick suggestion for reorganizing the page.\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )

        body_2 = (
            f"{greeting}\n\n"
            f"Quick follow-up on my note about {brand}'s website. Reply if you'd like the short list of updates I'd prioritize.\n\n"
            f"Best,\n{sig}"
        )

    # ---------- SITUATION B: Outdated copyright / legacy builder ----------
    elif situation == "B":
        year_match = re.search(r"(20[0-2]\d)", joined)
        yr = f" (the footer still lists {year_match.group(1)})" if year_match else ""
        subject_1 = f"{brand} site redesign"
        body_1 = (
            f"{greeting}\n\n"
            f"I'm a freelance web developer. {brand}'s website looks like it hasn't been refreshed in a while{yr}.\n\n"
            f"If a modern update is on your list so the site reflects where the business is today, I can send over a homepage concept tailored to {brand}.\n\n"
            f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
        )
        body_2 = (
            f"{greeting}\n\n"
            f"Following up once on a possible redesign for {brand}. Let me know if you'd like to see a quick direction.\n\n"
            f"Best,\n{sig}"
        )

    # ---------- SITUATION E / F: Good site or thin research ----------
    else:
        subject_1 = f"{brand} website updates"
        body_1 = (
            f"{greeting}\n\n"
            f"I'm an independent web developer working with businesses in {city}. Since {brand}'s site is already up and running, I won't invent problems with it.\n\n"
            f"If you're planning any upcoming updates, landing pages, or new booking features and need a reliable developer, reply here and we can talk scope.\n\n"
            f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
        )
        body_2 = (
            f"{greeting}\n\n"
            f"Checking back briefly — keep my contact handy if {brand} needs web development work later on.\n\n"
            f"Best,\n{sig}"
        )

    body_3 = (
        f"{greeting}\n\n"
        f"I'll wrap up here so I'm not filling your inbox. Reply anytime if a website project for {brand} comes up.\n\n"
        f"Best,\n{sig}"
    )

    return subject_1, body_1, body_2, body_3


def _ensure_step2_preview_link(drafts: list[DraftEmail], ctx: CopyContext) -> list[DraftEmail]:
    """Keep Step 1 100% link-free for Primary Inbox, and embed the live custom mockup URL in Step 2."""
    if not ctx.preview_url:
        return drafts
    brand = _short_brand(ctx.business_name)
    sig = _format_signature(ctx)
    url_re = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
    updated: list[DraftEmail] = []
    for d in drafts:
        if d.step == 2:
            existing_links = url_re.findall(d.body)
            if ctx.preview_url in d.body and len(existing_links) == 1:
                updated.append(d)
                continue
            # Strip any other accidental URL so Step 2 has at most 1 link (the tracked mockup!)
            clean_body = url_re.sub("", d.body).strip()
            # Insert the live concept link right before the signature if present
            preview_sentence = (
                f"I went ahead and put together a live mobile homepage preview for {brand} here so you can see how it looks: "
                f"{ctx.preview_url}"
            )
            if "\nBest," in clean_body:
                head, tail = clean_body.rsplit("\nBest,", 1)
                new_body = f"{head.rstrip()}\n\n{preview_sentence}\n\nBest,{tail}"
            else:
                new_body = f"{clean_body}\n\n{preview_sentence}\n\nBest,\n{sig}"
            updated.append(DraftEmail(step=d.step, subject=d.subject, body=new_body))
        else:
            updated.append(d)
    return updated


class TemplateCopywriter(CopywriterAdapter):
    """Non-repetitive, transparent, human-first copywriter grounded in verified facts."""

    name = "template"

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        subject_1, body_1, body_2, body_3 = _compose_distinct_email(ctx)
        reply_subject = f"Re: {subject_1}"
        drafts = [
            DraftEmail(step=1, subject=subject_1, body=body_1),
            DraftEmail(step=2, subject=reply_subject, body=body_2),
            DraftEmail(step=3, subject=reply_subject, body=body_3),
        ]
        return _ensure_step2_preview_link(drafts, ctx)


def build_factual_brief(ctx: CopyContext) -> dict[str, str]:
    """Build a deterministic Rule 10 outreach brief from strictly verified audit facts."""
    brand = _short_brand(ctx.business_name)
    city = ctx.city.strip()
    noun, customer_action = _niche_detail(ctx.inferred_specialty or ctx.niche_label)
    usable = _filter_usable_reasons(ctx.audit_reasons)
    situation = classify_situation(ctx)

    business_understanding = (
        f"{brand} is a local {noun} in {city} where prospective clients typically want to {customer_action}."
    )
    if usable:
        research_findings = "; ".join(usable[:2]).rstrip(".") + "."
    elif ctx.website_url:
        research_findings = f"Listed website ({ctx.website_url}) appears active with no major technical issues flagged."
    else:
        research_findings = "No verified website URL is attached to the current directory listing."

    if situation == "A":
        opportunity = f"Give prospective clients one clear, dedicated page to {customer_action}."
        rec, reason = "CONTACT", "Missing standalone website or social-only link."
    elif situation == "D":
        opportunity = "Verify whether the site link issue is intentional and offer help restoring or replacing it."
        rec, reason = "CONTACT", "Site appears parked, expired, or returned an error on check."
    elif situation == "C":
        opportunity = "Improve usability, security, or booking flow based on the verified site finding."
        rec, reason = "CONTACT", "Specific technical or conversion issue observed."
    elif situation == "B":
        opportunity = "Refresh presentation and structure so the site represents the business clearly today."
        rec, reason = "CONTACT", "Site shows signs of age or legacy builder setup."
    else:
        opportunity = "No strong redesign gap verified from automated checks alone."
        rec, reason = "SKIP", "Existing site looks fine or research is too thin to pitch a redesign."

    return {
        "business_understanding": business_understanding,
        "research_findings": research_findings,
        "opportunity": opportunity,
        "recommendation": rec,
        "recommendation_reason": reason,
    }


def _build_llm_prompt(ctx: CopyContext) -> str:
    usable_reasons = _filter_usable_reasons(ctx.audit_reasons)
    situation = classify_situation(ctx)
    facts = {
        "business_name": ctx.business_name,
        "actual_business_type": ctx.inferred_specialty or ctx.niche_label,
        "campaign_category": ctx.niche_label,
        "city": ctx.city,
        "country_code": ctx.country_code,
        "website_url": ctx.website_url,
        "social_url": ctx.social_url,
        "brand_title_and_meta": ctx.brand_summary,
        "website_visible_text_excerpt": ctx.website_excerpt,
        "detected_cms_or_builder": ctx.detected_tech,
        "footer_copyright_year": ctx.copyright_year,
        "has_booking_button_or_link": ctx.has_booking_cta,
        "has_contact_form": ctx.has_contact_form,
        "mobile_pagespeed_score": ctx.mobile_pagespeed_score,
        "google_rating": ctx.google_rating,
        "google_review_count": ctx.google_review_count,
        "verified_audit_findings": usable_reasons,
        "situation_classification": situation,
        "live_mockup_preview_url_for_step2": ctx.preview_url,
        "sender_name": ctx.sender_name,
        "sender_title": ctx.sender_title,
    }
    return (
        "You are Mhide, a sharp, observant, independent web developer writing a personal 1-to-1 "
        "email to a real business owner AFTER carefully studying their business.\n\n"
        f"REAL RESEARCH DOSSIER ON THIS BUSINESS (ground EVERY word in these facts):\n"
        f"{json.dumps(facts, indent=2)}\n\n"
        "STEP 1 — STUDY THE BUSINESS FIRST:\n"
        "- Look closely at `business_name`, `actual_business_type`, `brand_title_and_meta`, and "
        "`website_visible_text_excerpt`. Learn what they ACTUALLY sell or do (e.g. if the name says "
        "'Barber & Beauty Salon', treat them as a barbershop/salon, NEVER a med-spa; if it says "
        "'Allergy & Asthma', talk about patients looking for allergy/asthma care; if `website_url` "
        "ends in `.business.site`, note that Google shut down `.business.site` pages so their link now hits an error).\n"
        "- RECOMMEND 'SKIP' WHEN APPROPRIATE: If the business is a B2B industrial/wholesale supplier, "
        "a hospital/affiliated network sub-page (e.g. `/affiliated-clinics/`), a vague corporate holding "
        "name where you cannot tell what they even sell, OR `verified_audit_findings` is empty (meaning "
        "the only audit note was an unverified automated timeout), set `recommendation` to 'SKIP'!\n\n"
        "STEP 2 — WRITE LIKE A REAL PERSON, NEVER LIKE AN AI MARKETING GURU:\n"
        "- NEVER lecture or preach marketing theory to a business owner! Owners hate being told "
        "'relying on social media limits your identity', 'owning the digital experience rather than "
        "renting space', 'convert social followers into long-term members', 'verify credibility before "
        "committing', 'bridge that gap', 'turn local searches into scheduled appointments', or 'in today\\'s digital landscape'.\n"
        "- NEVER use corporate/AI clichés: 'I recently looked into your online visibility', "
        "'I noticed a gap', 'I noticed an opportunity', 'One easy win', 'high-converting websites', "
        "'performance-focused websites', 'unlock your potential', 'Not sure if...', 'No pitch either way', "
        "'Just curious', 'Worth sending over?', 'I have a few ideas', 'Before committing to anything'.\n"
        "- NEVER state or guess where Mhide is located (FORBIDDEN: 'based in Toronto', 'based in Austin', 'based in the US', 'local web developer' — say 'independent web developer' or 'freelance web developer').\n"
        "- NEVER claim their site is 'stuck on a verification screen', 'scaring off customers', or 'losing customers'.\n"
        "- Instead, write in plain, relaxed, everyday English — 2 to 3 short paragraphs (45–80 words for Step 1):\n"
        "  * Mention the concrete thing you actually observed about THEIR specific business or site "
        "(using a real detail from their excerpt, services, Google rating, or verified finding).\n"
        "  * Naturally mention you're an independent web developer and already sketched a homepage concept for them "
        "(or how you'd fix their HTTP 'Not Secure' / discontinued .business.site link).\n"
        "  * End with one easy, low-friction human question (e.g. asking if they want you to send over the preview link).\n"
        "- Vary the structure and opening across businesses so no two emails read like a template.\n\n"
        "DELIVERABILITY RULES:\n"
        "- Step 1 (Day 0): MUST CONTAIN ZERO LINKS/URLs (`http`, `www`, `.com`) so Gmail lands in Primary Inbox! 45–85 words, natural subject (2–6 words, NO fake 'Re:'). Sign off:\nBest,\nMhide\nWeb Developer\n\n"
        f"And end Step 1 with: \"{OPT_OUT_LINE}\"\n"
        "- Step 2 (Day 4): 28–65 words, subject starts with 'Re: ', brief friendly follow-up sharing `live_mockup_preview_url_for_step2` (if provided, include that exact URL as the ONLY link in Step 2 so they can preview the mobile homepage concept you mocked up for them).\n"
        "- Step 3 (Day 9): ZERO links, 18–35 words, subject starts with 'Re: ', polite short close-out.\n\n"
        "Output VALID JSON ONLY with this exact object shape:\n"
        "{\n"
        '  "business_understanding": "1 specific sentence about what this exact business offers and to whom",\n'
        '  "research_findings": "1 specific sentence of verified facts from their site/listing",\n'
        '  "opportunity": "1 practical sentence on what a new/updated site would realistically improve",\n'
        '  "recommendation": "CONTACT or SKIP",\n'
        '  "recommendation_reason": "honest brief reason",\n'
        '  "emails": [\n'
        '    {"step": 1, "subject": "...", "body": "..."},\n'
        '    {"step": 2, "subject": "Re: ...", "body": "..."},\n'
        '    {"step": 3, "subject": "Re: ...", "body": "..."}\n'
        "  ]\n"
        "}"
    )


def _parse_email_list(raw_emails: Any) -> list[DraftEmail]:
    if not isinstance(raw_emails, list) or len(raw_emails) != 3:
        raise ValueError("LLM output must include exactly 3 emails.")
    drafts: list[DraftEmail] = []
    for idx, item in enumerate(raw_emails, start=1):
        if not isinstance(item, dict):
            raise ValueError("Each LLM email entry must be an object.")
        subject = str(item.get("subject") or "").strip()
        body = str(item.get("body") or "").strip()
        step = int(item.get("step") or idx)
        if not subject or not body:
            raise ValueError(f"LLM email step {step} missing subject or body.")
        drafts.append(DraftEmail(step=step, subject=subject, body=body))
    drafts.sort(key=lambda d: d.step)
    return drafts


def _parse_llm_response(raw_text: str) -> tuple[list[DraftEmail], dict[str, str] | None]:
    """Parse either the new structured brief+emails object or a legacy 3-item list."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    parsed: Any = json.loads(text)

    if isinstance(parsed, dict) and "emails" in parsed:
        drafts = _parse_email_list(parsed["emails"])
        raw_rec = str(parsed.get("recommendation") or "CONTACT").strip().upper()
        rec = "SKIP" if "SKIP" in raw_rec else "CONTACT"
        brief = {
            "business_understanding": str(parsed.get("business_understanding") or "").strip(),
            "research_findings": str(parsed.get("research_findings") or "").strip(),
            "opportunity": str(parsed.get("opportunity") or "").strip(),
            "recommendation": rec,
            "recommendation_reason": str(parsed.get("recommendation_reason") or "").strip(),
        }
        return drafts, brief

    return _parse_email_list(parsed), None


def _parse_llm_sequence(raw_text: str) -> list[DraftEmail]:
    drafts, _brief = _parse_llm_response(raw_text)
    return drafts


class GeminiCopywriter(CopywriterAdapter):
    """Optional Gemini REST API copywriter with automatic model failover and template fallback."""

    name = "gemini"
    FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite",
        "gemini-flash-latest",
    )

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3-flash-preview",
        timeout_seconds: float = 25.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self._fallback = TemplateCopywriter()
        self.last_brief: dict[str, str] | None = None

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        self.last_brief = None
        if not self.api_key.strip():
            self.last_brief = build_factual_brief(ctx)
            return await self._fallback.generate_sequence(ctx)

        models_to_try: list[str] = [self.model]
        for fm in self.FALLBACK_MODELS:
            if fm not in models_to_try:
                models_to_try.append(fm)

        payload = {
            "contents": [{"parts": [{"text": _build_llm_prompt(ctx)}]}],
            "generationConfig": {
                "temperature": 0.55,
                "responseMimeType": "application/json",
                "thinkingConfig": {"thinkingBudget": 512},
            },
        }
        last_exc: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            for model_name in models_to_try:
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_name}:generateContent"
                )
                try:
                    resp = await client.post(
                        url, params={"key": self.api_key}, json=payload
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
                    drafts, brief = _parse_llm_response(text)
                    self.last_brief = brief or build_factual_brief(ctx)
                    return _ensure_step2_preview_link(drafts, ctx)
                except Exception as exc:
                    last_exc = exc
                    logger.info("Gemini model '%s' failed (%s); trying next.", model_name, exc)
                    continue

        logger.warning("Gemini copywriter failed (%s); falling back to template.", last_exc)
        self.last_brief = build_factual_brief(ctx)
        return await self._fallback.generate_sequence(ctx)


class OpenAICopywriter(CopywriterAdapter):
    """Optional OpenAI Chat Completions copywriter with automatic template fallback."""

    name = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4o-mini",
        timeout_seconds: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._transport = transport
        self._fallback = TemplateCopywriter()
        self.last_brief: dict[str, str] | None = None

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        self.last_brief = None
        if not self.api_key.strip():
            self.last_brief = build_factual_brief(ctx)
            return await self._fallback.generate_sequence(ctx)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "temperature": 0.6,
            "messages": [
                {
                    "role": "system",
                    "content": "You are Mhide, an independent web developer writing clear, varied, human B2B emails.",
                },
                {"role": "user", "content": _build_llm_prompt(ctx)},
            ],
        }
        try:
            async with httpx.AsyncClient(
                timeout=self.timeout_seconds, transport=self._transport
            ) as client:
                resp = await client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers=headers,
                    json=payload,
                )
                resp.raise_for_status()
                data = resp.json()
            text = data["choices"][0]["message"]["content"]
            drafts, brief = _parse_llm_response(text)
            self.last_brief = brief or build_factual_brief(ctx)
            return _ensure_step2_preview_link(drafts, ctx)
        except Exception as exc:
            logger.warning("OpenAI copywriter failed (%s); falling back to template.", exc)
            self.last_brief = build_factual_brief(ctx)
            return await self._fallback.generate_sequence(ctx)


async def test_gemini_api_key(
    api_key: str,
    model: str = "gemini-3-flash-preview",
    *,
    timeout_seconds: float = 15.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Verify a Google AI Studio Gemini API key with a tiny low-token test call."""
    clean_key = (api_key or "").strip()
    clean_model = (model or "gemini-3-flash-preview").strip()
    if not clean_key:
        return {"ok": False, "model": clean_model, "error": "Gemini API key is empty."}
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{clean_model}:generateContent"
    )
    payload = {
        "contents": [{"parts": [{"text": "Reply with exactly: OK"}]}],
        "generationConfig": {"maxOutputTokens": 16, "temperature": 0.0},
    }
    try:
        async with httpx.AsyncClient(timeout=timeout_seconds, transport=transport) as client:
            resp = await client.post(url, params={"key": clean_key}, json=payload)
            if resp.status_code != 200:
                detail = resp.text[:240]
                return {
                    "ok": False,
                    "model": clean_model,
                    "error": f"HTTP {resp.status_code}: {detail}",
                }
            data = resp.json()
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            reply = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            return {"ok": True, "model": clean_model, "reply": reply or "OK", "error": None}
    except Exception as exc:
        return {"ok": False, "model": clean_model, "error": str(exc)[:240]}


def get_copywriter(settings: Settings | None = None) -> CopywriterAdapter:
    """Resolve the active copywriter adapter based on environment configuration."""
    cfg = settings or get_settings()
    if cfg.llm_provider == "gemini" and cfg.gemini_api_key.strip():
        return GeminiCopywriter(
            api_key=cfg.gemini_api_key,
            model=cfg.llm_model.strip() or "gemini-3-flash-preview",
        )
    if cfg.llm_provider == "openai" and cfg.openai_api_key.strip():
        return OpenAICopywriter(
            api_key=cfg.openai_api_key,
            model=cfg.llm_model.strip() or "gpt-4o-mini",
        )
    return TemplateCopywriter()
