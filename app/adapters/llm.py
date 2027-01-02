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
_PREMADE_OFFER_RE = re.compile(
    r"\b(?:i|we)\s+(?:already\s+)?(?:have|prepared|put together|created|made)\s+"
    r"(?:a|an|the)\s+(?:brief\s+)?(?:written\s+)?(?:outline|audit|mock[- ]?up|concept)\b",
    re.IGNORECASE,
)

OPT_OUT_LINE = "If this isn't relevant, just reply 'no' and I won't reach out again."

LOCALIZED_OPT_OUT_LINES: dict[str, str] = {
    "en": OPT_OUT_LINE,
    "fr": "Si ce n'est pas pertinent, répondez simplement « non » et je ne vous recontacterai plus.",
    "es": "Si no te resulta relevante, responde simplemente «no» y no volveré a escribirte.",
    "de": "Falls das aktuell kein Thema ist, antworten Sie einfach kurz mit „Nein“ und ich melde mich nicht weiter.",
    "it": "Se non è pertinente, rispondi semplicemente «no» e non ti scriverò più.",
    "pt": "Se não for relevante, basta responder «não» e não entrarei mais em contacto.",
    "nl": "Als dit niet relevant is, antwoord dan simpelweg 'nee' en ik neem geen contact meer op.",
    "ar": "إذا لم يكن هذا مناسباً لكم، فقط ردّوا بـ «لا» ولن أتواصل معكم مجدداً.",
    "tr": "İlgilenmiyorsanız kısaca 'hayır' yazmanız yeterli, tekrar yazmam.",
    "pl": "Jeśli to nieaktualne, wystarczy odpisać „nie” i nie będę się więcej kontaktować.",
    "ja": "ご不要でしたら「不要」と一言だけご返信ください。以後ご連絡いたしません。",
    "ko": "관심이 없으시면 '괜찮습니다'라고만 회신해 주세요. 다시 연락드리지 않겠습니다.",
    "zh": "如果暂时不需要，直接回复“不需要”即可，我不会再打扰您。",
}

LOCALIZED_BEST_SIGN_OFF: dict[str, str] = {
    "en": "Best,",
    "fr": "Bien cordialement,",
    "es": "Un saludo,",
    "de": "Viele Grüße,",
    "it": "Un cordiale saluto,",
    "pt": "Cumprimentos,",
    "nl": "Met vriendelijke groet,",
    "ar": "مع التحية،",
    "tr": "İyi çalışmalar,",
    "pl": "Pozdrawiam,",
    "ja": "よろしくお願いいたします。",
    "ko": "감사합니다.",
    "zh": "祝好，",
}


def get_opt_out_line(language_code: str | None) -> str:
    code = (language_code or "en").strip().lower().split("-", 1)[0].split("_", 1)[0]
    return LOCALIZED_OPT_OUT_LINES.get(code, OPT_OUT_LINE)


def _compose_localized_template(ctx: CopyContext) -> tuple[str, str, str, str] | None:
    """Native fallback emails for major non-English markets so drafts never fall back to English."""
    lang = (ctx.language_code or "en").strip().lower().split("-", 1)[0].split("_", 1)[0]
    if lang not in ("fr", "es", "de", "it", "pt", "nl", "ar"):
        return None
    brand = _short_brand(ctx.business_name)
    city = ctx.city.strip()
    situation = classify_situation(ctx)
    sig = _format_signature(ctx)
    opt_out = get_opt_out_line(lang)
    has_site = bool(ctx.website_url) and situation != "A"
    is_broken = situation == "D"
    is_app = situation == "APP"

    if lang == "fr":
        if is_app:
            subj = f"Application mobile pour {brand}"
            b1 = f"Bonjour l'équipe {brand},\n\nVotre site à {city} présente déjà clairement votre activité. Avez-vous déjà envisagé une petite application iOS & Android à votre nom pour que vos clients réguliers réservent en deux gestes ?\n\nJe suis Mhide, développeur web et mobile indépendant. Souhaitez-vous que je vous envoie 2 ou 3 idées concrètes par écrit ?\n\nBien cordialement,\n{sig}\n\n{opt_out}"
        elif is_broken:
            subj = f"Lien du site {brand}"
            b1 = f"Bonjour l'équipe {brand},\n\nPetit signalement utile : le lien affiché pour {brand} à {city} ne s'ouvre pas correctement actuellement. Cela peut freiner les nouveaux clients qui cherchent vos services.\n\nJe suis Mhide, développeur web et mobile indépendant — voulez-vous que je vous décrive rapidement comment remettre une page propre en ligne ?\n\nBien cordialement,\n{sig}\n\n{opt_out}"
        elif not has_site:
            subj = f"Page web pour {brand} à {city}"
            b1 = f"Bonjour l'équipe {brand},\n\nEn recherchant {brand} à {city}, on ne trouve pas encore de site dédié regroupant vos services, horaires et un contact direct.\n\nJe suis Mhide, développeur web et mobile indépendant. Souhaitez-vous que je vous réponde avec une proposition simple en 3 points pour une page claire et rapide ?\n\nBien cordialement,\n{sig}\n\n{opt_out}"
        else:
            subj = f"Idée rapide pour {brand}"
            b1 = f"Bonjour l'équipe {brand},\n\nEn consultant le site de {brand} à {city} sur téléphone, j'ai repéré un point simple qui pourrait faciliter la prise de contact pour vos clients.\n\nJe suis Mhide, développeur web et mobile indépendant. Voulez-vous que je vous partage deux pistes concrètes par écrit ?\n\nBien cordialement,\n{sig}\n\n{opt_out}"
        b2 = f"Bonjour,\n\nPetite relance rapide concernant {brand}. Une prise de contact claire sur mobile fait souvent toute la différence pour transformer une recherche locale en demande. Souhaitez-vous que je vous envoie ce résumé en 2 points ?\n\nBien cordialement,\n{sig}"
        b3 = f"Bonjour,\n\nJe m'arrête là pour ne pas encombrer votre boîte mail. N'hésitez pas à répondre si un projet web ou mobile devient d'actualité pour {brand}.\n\nBien cordialement,\n{sig}"
        return subj, b1, b2, b3

    if lang == "es":
        if is_app:
            subj = f"App móvil para {brand}"
            b1 = f"Hola equipo de {brand},\n\nVuestra web en {city} ya se ve clara y cuidada. ¿Os habéis planteado ofrecer a los clientes habituales una app propia para reservar en dos toques?\n\nSoy Mhide, desarrollador web y móvil independiente. ¿Os envío 2 o 3 ideas breves por escrito?\n\nUn saludo,\n{sig}\n\n{opt_out}"
        elif is_broken:
            subj = f"Aviso sobre la web de {brand}"
            b1 = f"Hola equipo de {brand},\n\nUn aviso rápido: el enlace web que aparece para {brand} en {city} no está cargando correctamente ahora mismo.\n\nSoy Mhide, desarrollador web y móvil independiente — ¿queréis que os cuente en dos líneas qué habría que corregir para dejarlo operativo?\n\nUn saludo,\n{sig}\n\n{opt_out}"
        elif not has_site:
            subj = f"Página web para {brand} en {city}"
            b1 = f"Hola equipo de {brand},\n\nAl buscar {brand} en {city} no aparece una página propia donde ver vuestros servicios, horarios y contactar directamente.\n\nSoy Mhide, desarrollador web y móvil independiente. ¿Os gustaría recibir una idea breve en 3 puntos de cómo estructurarlo?\n\nUn saludo,\n{sig}\n\n{opt_out}"
        else:
            subj = f"Idea rápida para {brand}"
            b1 = f"Hola equipo de {brand},\n\nAl revisar la web de {brand} en {city} desde el móvil vi un detalle concreto que facilitaría mucho las consultas y reservas.\n\nSoy Mhide, desarrollador web y móvil independiente. ¿Queréis que os comparta dos sugerencias breves?\n\nUn saludo,\n{sig}\n\n{opt_out}"
        b2 = f"Hola de nuevo,\n\nRetomo mi mensaje sobre {brand}. Facilitar el contacto desde el móvil suele marcar la diferencia para quienes buscan en {city}. ¿Os envío ese breve esquema?\n\nUn saludo,\n{sig}"
        b3 = f"Hola,\n\nCierro aquí para no saturar vuestro correo. Si más adelante os interesa mejorar la web o lanzar una app para {brand}, solo tenéis que responder.\n\nUn saludo,\n{sig}"
        return subj, b1, b2, b3

    if lang == "de":
        if is_app:
            subj = f"Eigene App für {brand}"
            b1 = f"Hallo {brand}-Team,\n\nIhre Website in {city} wirkt bereits sehr stimmig. Haben Sie schon über eine schlanke eigene App für Stammkunden nachgedacht, um Termine in zwei Tipps zu buchen?\n\nIch bin Mhide, selbstständiger Web- & App-Entwickler. Soll ich Ihnen 2–3 kurze Ideen per E-Mail skizzieren?\n\nViele Grüße,\n{sig}\n\n{opt_out}"
        elif is_broken:
            subj = f"Kurzer Hinweis zu {brand}"
            b1 = f"Hallo {brand}-Team,\n\nkurzer Hinweis: Der hinterlegte Website-Link für {brand} in {city} öffnet sich derzeit nicht richtig.\n\nIch bin Mhide, selbstständiger Web- & App-Entwickler — soll ich Ihnen kurz schreiben, woran es liegt und wie man das sauber behebt?\n\nViele Grüße,\n{sig}\n\n{opt_out}"
        elif not has_site:
            subj = f"Website für {brand} in {city}"
            b1 = f"Hallo {brand}-Team,\n\nbei der Suche nach {brand} in {city} findet man aktuell keine eigene Seite mit Leistungen, Öffnungszeiten und direkter Kontaktmöglichkeit.\n\nIch bin Mhide, selbstständiger Web- & App-Entwickler. Wären 3 kurze Ideen für eine klare, schnelle Seite hilfreich?\n\nViele Grüße,\n{sig}\n\n{opt_out}"
        else:
            subj = f"Kurze Idee für {brand}"
            b1 = f"Hallo {brand}-Team,\n\nauf dem Smartphone fiel mir bei {brand} in {city} ein konkreter Punkt auf, mit dem Anfragen für Besucher noch einfacher würden.\n\nIch bin Mhide, selbstständiger Web- & App-Entwickler. Soll ich Ihnen zwei kurze Hinweise dazu schicken?\n\nViele Grüße,\n{sig}\n\n{opt_out}"
        b2 = f"Hallo,\n\nkurze Nachfrage zu meiner Nachricht über {brand}. Eine klare mobile Anfrageführung macht bei lokalen Suchanfragen in {city} oft einen spürbaren Unterschied. Soll ich die 2 Punkte kurz senden?\n\nViele Grüße,\n{sig}"
        b3 = f"Hallo,\n\nich belasse es dabei, um Ihr Postfach nicht zu füllen. Melden Sie sich gern jederzeit, falls ein Web- oder App-Projekt für {brand} ansteht.\n\nViele Grüße,\n{sig}"
        return subj, b1, b2, b3

    if lang == "nl":
        subj = f"Kort idee voor {brand}" if has_site else f"Website voor {brand} in {city}"
        b1 = (
            f"Hallo team van {brand},\n\nBij het opzoeken van {brand} in {city} "
            + ("viel me mobiel een klein verbeterpunt op waardoor klanten makkelijker contact opnemen." if has_site else "zag ik nog geen eigen website met diensten, openingstijden en direct contact.")
            + f"\n\nIk ben Mhide, zelfstandig web- & app-ontwikkelaar. Zal ik 2–3 concrete ideeën in het kort doorsturen?\n\nMet vriendelijke groet,\n{sig}\n\n{opt_out}"
        )
        b2 = f"Hallo,\n\nEven een korte opvolging over {brand}. Een duidelijke mobiele contactflow helpt bezoekers uit {city} sneller een afspraak of aanvraag te doen. Zal ik het korte overzicht delen?\n\nMet vriendelijke groet,\n{sig}"
        b3 = f"Hallo,\n\nIk laat het hierbij om uw inbox rustig te houden. Laat gerust iets weten als een web- of app-project voor {brand} speelt.\n\nMet vriendelijke groet,\n{sig}"
        return subj, b1, b2, b3

    if lang == "it":
        subj = f"Idea rapida per {brand}" if has_site else f"Sito web per {brand} a {city}"
        b1 = (
            f"Ciao team di {brand},\n\nCercando {brand} a {city} "
            + ("da smartphone ho notato un piccolo dettaglio migliorabile per rendere il contatto più semplice." if has_site else "non risulta ancora un sito dedicato con servizi, orari e contatto diretto.")
            + f"\n\nSono Mhide, sviluppatore web e app indipendente. Vi farebbe piacere ricevere 2–3 idee brevi per iscritto?\n\nUn cordiale saluto,\n{sig}\n\n{opt_out}"
        )
        b2 = f"Ciao,\n\nUn breve seguito sul mio messaggio per {brand}. Rendere immediato il contatto da telefono aiuta chi cerca servizi a {city}. Vi invio lo schema in 2 punti?\n\nUn cordiale saluto,\n{sig}"
        b3 = f"Ciao,\n\nChiudo qui per non riempire la vostra casella. Scrivetemi pure se in futuro vorrete lavorare sul sito o un'app per {brand}.\n\nUn cordiale saluto,\n{sig}"
        return subj, b1, b2, b3

    if lang == "pt":
        subj = f"Ideia rápida para {brand}" if has_site else f"Site para {brand} em {city}"
        b1 = (
            f"Olá equipa {brand},\n\nAo procurar {brand} em {city} "
            + ("no telemóvel notei um ponto simples que facilitaria o contacto direto dos clientes." if has_site else "ainda não aparece um site próprio com serviços, horários e contacto direto.")
            + f"\n\nSou o Mhide, programador web e mobile independente. Quer que lhe envie 2–3 ideias curtas por escrito?\n\nCumprimentos,\n{sig}\n\n{opt_out}"
        )
        b2 = f"Olá,\n\nSeguimento rápido sobre {brand}. Um contacto simples no telemóvel faz diferença para quem procura em {city}. Envio esse resumo em 2 pontos?\n\nCumprimentos,\n{sig}"
        b3 = f"Olá,\n\nFico por aqui para não encher a sua caixa de entrada. Responda quando quiser se surgir algum projeto web ou app para {brand}.\n\nCumprimentos,\n{sig}"
        return subj, b1, b2, b3

    if lang == "ar":
        subj = f"فكرة سريعة لـ {brand}" if has_site else f"موقع إلكتروني لـ {brand} في {city}"
        b1 = (
            f"مرحباً فريق {brand}،\n\nعند البحث عن {brand} في {city} "
            + ("من الهاتف لاحظت تفصيلاً بسيطاً يمكن تحسينه لتسهيل تواصل العملاء معكم." if has_site else "لم أجد موقعاً مخصصاً يعرض خدماتكم ومواعيد العمل وطريقة التواصل المباشر.")
            + f"\n\nأنا Mhide، مطوّر مواقع وتطبيقات مستقل. هل تودّون أن أرسل لكم فكرتين مختصرتين مكتوبتين؟\n\nمع التحية،\n{sig}\n\n{opt_out}"
        )
        b2 = f"مرحباً،\n\nمتابعة سريعة بخصوص رسالتي عن {brand}. تسهيل الحجز والتواصل من الجوال يختصر الوقت على العملاء في {city}. هل أرسل لكم الملخص القصير؟\n\nمع التحية،\n{sig}"
        b3 = f"مرحباً،\n\nسأتوقف هنا حتى لا أزدحم بريدكم. يسعدني تواصلكم في أي وقت إن احتجتم لموقع أو تطبيق لـ {brand}.\n\nمع التحية،\n{sig}"
        return subj, b1, b2, b3
    return None

_INTERNAL_NOTE_MARKERS = (
    "verify speed manually",
    "verify manually",
    "automated check",
    "timed out during check",
    "cloudflare/bot verification",
)


def _short_brand(name: str) -> str:
    clean = re.sub(r"\s+", " ", (name or "").strip())
    if " - " in clean and len(clean) > 28:
        clean = clean.split(" - ", 1)[0].strip()
    if " | " in clean:
        clean = clean.split(" | ", 1)[0].strip()
    if len(clean) <= 42:
        return clean
    return clean[:42].rsplit(" ", 1)[0].strip() or clean[:42].strip()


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


_APP_READY_KEYWORDS = (
    "gym", "fitness", "pilates", "yoga", "sports", "padel", "tennis",
    "med-spa", "medspa", "aesthetic", "salon", "barber", "spa", "nail", "tan",
    "hotel", "boutique", "guest", "restaurant", "cafe",
    "clinic", "dent", "orthodont", "physio", "medical", "chiro", "wellness",
    "vet", "pet", "real estate", "agency", "auto", "detailing",
)


def is_mobile_app_opportunity(ctx: CopyContext) -> bool:
    """True when an established repeat-client business already has a good website and fits a custom mobile booking/loyalty app."""
    if not ctx.website_url:
        return False
    joined = " ".join(_filter_usable_reasons(ctx.audit_reasons)).lower()
    if "mobile_app_opportunity" in joined:
        return True
    spec = f"{ctx.inferred_specialty or ''} {ctx.niche_label or ''}".lower()
    if not any(k in spec for k in _APP_READY_KEYWORDS):
        return False
    rating = ctx.google_rating or 0.0
    reviews = ctx.google_review_count or 0
    return rating >= 4.0 and reviews >= 10


def classify_situation(ctx: CopyContext) -> str:
    """Classify prospect situation (A–F or APP) before selecting communication structure."""
    usable = _filter_usable_reasons(ctx.audit_reasons)
    joined = " ".join(usable).lower()

    if "mobile_app_opportunity" in joined:
        return "APP"
    if not ctx.website_url:
        return "A"
    # Only classify as social-only / no-website when website_url itself is social/marketplace or missing
    low_site = ctx.website_url.lower()
    if any(
        s in low_site
        for s in (
            "facebook.com", "instagram.com", "linktr.ee", "beacons.ai", "bio.site",
            "treatwell.", "fresha.com", "booksy.com", "vagaro.com", "styleseat.com",
        )
    ):
        return "A"
    if any(
        k in joined
        for k in (
            "parked",
            "expired",
            "coming soon",
            "http error",
            "page not found",
            "returned http 404",
            "returned http 410",
            "could not be reached",
            "broken ssl",
            "invalid or expired ssl",
            "ssl certificate issue",
            "no longer resolves in dns",
            "discontinued .business.site",
        )
    ):
        return "D"
    if any(
        k in joined
        for k in (
            "not secure",
            "http",
            "ssl",
            "viewport",
            "booking",
            "contact form",
            "customers mention",
        )
    ) or (ctx.mobile_pagespeed_score is not None and ctx.mobile_pagespeed_score < 65):
        return "C"
    if any(k in joined for k in ("copyright", "legacy builder")):
        return "B"
    if is_mobile_app_opportunity(ctx):
        return "APP"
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
    if ctx.decision_maker_name:
        greeting = f"Hi {ctx.decision_maker_name},"
    else:
        greeting = ("Hi there,", f"Hi {brand} team,", f"Hello {brand},", f"Hi {brand} team,")[style]
    proof_note = (
        f" I recently built a similar clean site for {ctx.matching_project_proof.split(' (', 1)[0]} and can share examples if helpful."
        if ctx.matching_project_proof
        else ""
    )

    # ---------- SITUATION A: Missing website, Marketplace-Only, or Social-Only ----------
    if situation == "A":
        is_marketplace = any(
            m in joined
            for m in ("treatwell", "fresha", "booksy", "vagaro", "styleseat", "marketplace")
        )
        is_social = "social/link-in-bio" in joined or "redirects straight to a social" in joined

        if is_marketplace:
            mp_name = "a booking marketplace"
            for cand in ("Treatwell", "Fresha", "Booksy", "Vagaro", "StyleSeat"):
                if cand.lower() in joined:
                    mp_name = cand
                    break
            subject_1 = f"{brand} — direct bookings vs {mp_name}?"
            body_1 = (
                f"{greeting}\n\n"
                f"Looked up {brand} in {city} and noticed your booking link uses {mp_name}. A separate branded page could explain your services and point visitors to that same booking link.\n\n"
                f"I'm Mhide, an independent web developer. Would a short 3-bullet outline of how those pieces could fit together be useful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
            body_2 = (
                f"{greeting}\n\n"
                f"Quick follow-up on pairing a branded service page with {brand}'s existing {mp_name} booking link.{proof_note} "
                f"Would a short outline be useful?\n\n"
                f"Best,\n{sig}"
            )
        elif is_social:
            if style == 0:
                # Pattern-interrupt: direct curiosity observation -> 1-tap reply
                subject_1 = f"{brand} — own site vs social?"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Looked up {brand} in {city} and the link goes straight to social rather than your own page.\n\n"
                    f"I build clean, fast sites and mobile apps so new clients can {customer_action} in seconds — want me to reply with a 3-bullet homepage sketch idea?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 1:
                subject_1 = f"Quick idea for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Quick thought: {brand}'s online link lands on social media rather than a standalone page for services and {customer_action}.\n\n"
                    f"I'm Mhide — I build custom business websites directly. Worth sending a short written layout idea for {brand}?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 2:
                subject_1 = f"Booking & services page for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"When someone searches for a {noun} in {city}, clicking {brand} opens a social profile instead of one focused page to {customer_action}.\n\n"
                    f"Would you like me to send a quick written homepage outline showing how simple that could look?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} outside social media"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Have you thought about giving {brand} its own standalone site alongside social? I build modern web and mobile app experiences so local clients can {customer_action} without digging through posts.\n\n"
                    f"Would a quick 3-bullet homepage concept in plain text be useful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )

            body_2 = (
                f"{greeting}\n\n"
                f"Quick bump on a standalone page for {brand} so visitors can {customer_action} in one tap.{proof_note} "
                f"Just reply 'send it' if you'd like the 3-bullet layout note.\n\n"
                f"Best,\n{sig}"
            )
        else:
            if style == 0:
                subject_1 = f"Quick idea for {brand} in {city}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Noticed {brand}'s {city} listing doesn't have a website attached yet. Having even one crisp, mobile-first page lets new visitors {customer_action} right from Google.\n\n"
                    f"I build those directly for independent businesses — reply 'yes' if a 3-bullet written outline would be helpful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 1:
                subject_1 = f"{brand} — simple site idea"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Couldn't find a standalone website for {brand} in {city}. I'm Mhide, an independent web developer, and I build simple pages where a {noun} can explain services and help clients {customer_action}.\n\n"
                    f"Would a short written starting outline for {brand} be useful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            elif style == 2:
                subject_1 = f"Google search page for {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"When people in {city} search for a {noun}, having your own page gives them an immediate way to {customer_action}. Right now {brand} has no website listed.\n\n"
                    f"Want me to send a quick 3-bullet outline of what I'd put on page one?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} website in {city}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Reaching out directly — {brand} in {city} doesn't list a website yet. I build fast, custom sites and booking apps with zero agency overhead so visitors can {customer_action}.\n\n"
                    f"Just reply 'yes' if you'd like a brief written outline tailored to {brand}?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )

            body_2 = (
                f"{greeting}\n\n"
                f"Checking back briefly on a simple website for {brand}.{proof_note} "
                f"If launching one is on your radar, reply 'yes' and I'll send a clear 3-bullet starting plan.\n\n"
                f"Best,\n{sig}"
            )

    # ---------- SITUATION D: Urgent broken / SSL-dead / DNS-expired / parked / .business.site ----------
    elif situation == "D":
        subjects_d = (
            f"Quick heads-up on {brand}'s site",
            f"Heads-up: {brand} website link",
            f"{brand}'s website link in {city}",
            f"Broken link on {brand}'s listing",
        )
        subject_1 = subjects_d[style]
        if "business.site" in joined:
            detail = f"Quick heads-up — {brand}'s listing in {city} still links to an old Google business-site address, which Google shut down so visitors hit an error page."
        elif "no longer resolves in dns" in joined:
            detail = f"Quick heads-up — {brand}'s website domain isn't resolving in DNS right now, so anyone clicking through in {city} hits a browser connection error."
        elif "ssl" in joined:
            detail = f"Quick heads-up — opening {brand}'s website triggers a browser SSL certificate security warning before the page can load."
        elif "parked" in joined or "expired" in joined or "coming soon" in joined:
            detail = f"Quick heads-up — the website link listed for {brand} currently opens to a parked placeholder page rather than a live site."
        else:
            detail = f"Quick heads-up — when I tried opening {brand}'s website earlier, it returned an error page instead of loading."
        rev_context = (
            f" With {ctx.google_review_count:,} local reviews, plenty of people look you up first."
            if (ctx.google_rating or 0) >= 4.0 and (ctx.google_review_count or 0) >= 10
            else ""
        )
        body_1 = (
            f"{greeting}\n\n"
            f"{detail}{rev_context} I'm Mhide, an independent web & mobile app developer, so I wanted to flag it in case it wasn't intentional.\n\n"
            f"Would a short written note on getting a clean page for {brand} live again so clients can {customer_action} be useful?\n\n"
            f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
        )
        body_2 = (
            f"{greeting}\n\n"
            f"Following up briefly on {brand}'s broken website link.{proof_note} "
            f"If you'd like a simple 1-page plan to restore the site with a direct way to {customer_action}, just reply here.\n\n"
            f"Best,\n{sig}"
        )

    # ---------- SITUATION C: Customer review pain / usability / security / speed / CTA ----------
    elif situation == "C":
        review_pain = next((r for r in reasons if "customers mention" in r.lower()), None)
        if review_pain:
            subject_1 = f"{brand} — online booking & info" if style % 2 == 0 else f"Quick note on {brand}'s site"
            pain_clean = review_pain[0].lower() + review_pain[1:].rstrip(".")
            body_1 = (
                f"{greeting}\n\n"
                f"While looking up {brand} in {city}, I noticed {pain_clean}. "
                f"I'm Mhide, an independent web & mobile app developer, and I help local businesses make it effortless for visitors to {customer_action} from their phone.\n\n"
                f"Would a short 2-point written outline showing how to streamline that on {brand}'s site be useful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        elif "not secure" in joined or "http" in joined or "ssl" in joined:
            if style % 2 == 0:
                subject_1 = f"HTTPS warning on {brand}"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Your website loads over HTTP right now, so Chrome displays a 'Not Secure' warning to visitors. I'm Mhide, a web developer, and help businesses fix security issues and modernize older sites.\n\n"
                    f"If resolving the HTTPS issue is on your list, would a short written outline of the steps be useful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} site security"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Flagging a quick issue on {brand}'s website: browsers mark it as not secure because it lacks HTTPS. Owners rarely see that on cached devices.\n\n"
                    f"I handle website fixes directly. Would a brief outline of the HTTPS fix be useful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
        elif ctx.mobile_pagespeed_score is not None and ctx.mobile_pagespeed_score < 65:
            subject_1 = f"{brand} mobile load speed"
            body_1 = (
                f"{greeting}\n\n"
                f"I ran a speed check on {brand}'s site and mobile performance came back at {ctx.mobile_pagespeed_score}/100. I'm a web developer and focus on fast, clear sites that load cleanly on phones.\n\n"
                f"Would a short written list of the main mobile bottlenecks be useful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        elif "viewport" in joined:
            subject_1 = f"{brand} mobile layout"
            body_1 = (
                f"{greeting}\n\n"
                f"{brand}'s site doesn't appear to adapt properly for phone screens, which makes it harder for mobile visitors to {customer_action}.\n\n"
                f"I update business sites so they read cleanly on desktop and phones alike. Would a brief outline of the mobile updates be useful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        else:
            if style % 2 == 0:
                subject_1 = f"Navigating {brand}'s homepage"
                body_1 = (
                    f"{greeting}\n\n"
                    f"I'm Mhide, a web & mobile app developer who works on service-business sites. On {brand}'s homepage, the main path for someone to {customer_action} isn't very prominent right now.\n\n"
                    f"Tightening that layout would make the main action easier to find. Would a short written outline of that section be useful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )
            else:
                subject_1 = f"{brand} homepage layout"
                body_1 = (
                    f"{greeting}\n\n"
                    f"Opening {brand}'s site, it takes a bit of hunting to figure out how to {customer_action}. I build clean business homepages that make those core actions immediate and clear.\n\n"
                    f"Would a brief written outline for reorganizing the page be useful?\n\n"
                    f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
                )

        body_2 = (
            f"{greeting}\n\n"
            f"Quick follow-up on my note about {brand}'s website.{proof_note} "
            f"Reply if you'd like the short 2-bullet list of updates I'd prioritize so visitors can {customer_action} smoothly.\n\n"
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
            f"Would a brief written homepage outline tailored to {brand} be useful if you decide to refresh the site?\n\n"
            f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
        )
        body_2 = (
            f"{greeting}\n\n"
            f"Following up once on a possible redesign for {brand}. Let me know if you'd like to see a quick direction.\n\n"
            f"Best,\n{sig}"
        )

    # ---------- SITUATION APP: Established good-website repeat-client business -> Custom Mobile App ----------
    elif situation == "APP":
        rev_note = (
            f" (especially across {ctx.google_review_count:,} client reviews)"
            if (ctx.google_review_count or 0) >= 10
            else ""
        )
        if style == 0:
            subject_1 = f"Branded mobile app for {brand}"
            body_1 = (
                f"{greeting}\n\n"
                f"I'm Mhide, an independent web and iOS/Android mobile app developer. {brand}'s website already covers first-time visitors well{rev_note}, so your web setup looks solid.\n\n"
                f"Have you thought about giving your regular clients in {city} a simple branded mobile app to {customer_action} and get repeat-visit reminders in one tap?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        elif style == 1:
            subject_1 = f"{brand} — client booking mobile app"
            body_1 = (
                f"{greeting}\n\n"
                f"{brand} already has a strong reputation in {city}{rev_note} and a clean website. I develop custom web and native mobile apps for independent {noun}s.\n\n"
                f"Would a brief 3-bullet outline for a lightweight {brand} iOS & Android client app be useful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        elif style == 2:
            subject_1 = f"iOS & Android app idea for {brand}"
            body_1 = (
                f"{greeting}\n\n"
                f"Since {brand}'s website already handles new enquiries nicely{rev_note}, the natural next step for repeat clients in {city} is having {brand} right on their phone's home screen.\n\n"
                f"I build custom mobile apps directly without agency overhead. Would a short feature outline showing 1-tap booking and client reminders for {brand} be helpful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        else:
            subject_1 = f"Direct client mobile app for {brand}"
            body_1 = (
                f"{greeting}\n\n"
                f"I'm Mhide, a web and mobile app developer. {brand}'s site in {city} already looks great{rev_note}, and a lightweight branded mobile app makes it effortless for regulars to {customer_action} directly without third-party marketplace fees.\n\n"
                f"Would a short written outline of how a {brand} mobile app could work be useful?\n\n"
                f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
            )
        body_2 = (
            f"{greeting}\n\n"
            f"Quick follow-up on a lightweight branded iOS & Android app for {brand} — push appointment reminders and 1-tap rebooking usually make the biggest difference for regulars.{proof_note} "
            f"Would a short 3-bullet scope note be useful?\n\n"
            f"Best,\n{sig}"
        )

    # ---------- SITUATION E / F: Good site or thin research ----------
    else:
        subject_1 = f"{brand} website updates"
        body_1 = (
            f"{greeting}\n\n"
            f"I'm an independent web developer working with businesses in {city}. Since {brand}'s site is already up and running, I won't invent problems with it.\n\n"
            f"Are you planning any site updates, landing pages, or booking features where a developer could help?\n\n"
            f"Best,\n{sig}\n\n{OPT_OUT_LINE}"
        )
        body_2 = (
            f"{greeting}\n\n"
            f"Checking back briefly — keep my contact handy if {brand} needs web development work later on.\n\n"
            f"Best,\n{sig}"
        )

    body_3_topic = "a mobile app or web project" if situation == "APP" else "a website or app project"
    body_3 = (
        f"{greeting}\n\n"
        f"I'll wrap up here so I'm not filling your inbox. Reply anytime if {body_3_topic} for {brand} comes up.\n\n"
        f"Best,\n{sig}"
    )

    return subject_1, body_1, body_2, body_3


class TemplateCopywriter(CopywriterAdapter):
    """Non-repetitive, transparent, human-first copywriter grounded in verified facts."""

    name = "template"

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        localized = _compose_localized_template(ctx)
        if localized is not None:
            subject_1, body_1, body_2, body_3 = localized
        else:
            subject_1, body_1, body_2, body_3 = _compose_distinct_email(ctx)
        reply_subject = f"Re: {subject_1}"
        return [
            DraftEmail(step=1, subject=subject_1, body=body_1),
            DraftEmail(step=2, subject=reply_subject, body=body_2),
            DraftEmail(step=3, subject=reply_subject, body=body_3),
        ]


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
    elif situation == "APP":
        opportunity = f"Offer a lightweight branded iOS/mobile booking & client-retention app so repeat clients can {customer_action} in one tap."
        rec, reason = "CONTACT", "Established repeat-client business with active website — strong custom mobile app candidate."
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


def _check_drafts_consistency(drafts: list[DraftEmail], ctx: CopyContext) -> list[str]:
    """Second-pass factual & business-type consistency validator across all 3 emails."""
    from app.services.copywriter import lint_draft

    problems: list[str] = []
    spec_low = (ctx.inferred_specialty or ctx.niche_label or "").lower()

    forbidden_cross_nouns: tuple[str, ...] = ()
    if any(k in spec_low for k in ("salon", "barber", "nail", "tan")):
        forbidden_cross_nouns = ("clinic", "patients", "medical practice", "dental", "dentist", "med-spa", "medspa")
    elif any(k in spec_low for k in ("dent", "orthodont", "allergy", "asthma", "medical")):
        forbidden_cross_nouns = ("salon", "barbershop", "haircut", "roofing", "contractor")
    elif any(k in spec_low for k in ("roof", "contract", "plumb", "hvac")):
        forbidden_cross_nouns = ("salon", "clinic", "patients", "med-spa", "dentist")
    elif any(k in spec_low for k in ("gym", "fitness", "pilates", "yoga", "sports")):
        forbidden_cross_nouns = ("clinic", "patients", "salon", "dentist", "roofing")

    for d in drafts:
        lint = lint_draft(d.step, d.subject, d.body, language_code=ctx.language_code)
        if not lint.passed:
            problems.extend(f"Step {d.step}: {iss}" for iss in lint.issues)
        if d.step == 1:
            if ctx.business_name.casefold() not in d.body.casefold():
                problems.append("Step 1 must mention this business by name in the body.")
            if _PREMADE_OFFER_RE.search(d.body):
                problems.append("Do not claim an audit, outline, mock-up, or concept is already prepared.")
            if "\n\n" not in d.body.strip():
                problems.append("Step 1 must use short readable paragraphs separated by blank lines (never one wall of text).")
            if not re.match(
                r"^(?:hi|hello|hey|dear|bonjour|bonsoir|hola|buenos|buenas|hallo|guten|ciao|buongiorno|olá|ola|مرحباً|مرحبا|merhaba|cześć|dzień dobry|こんにちは|いつも|안녕하세요|您好|你好)\b",
                d.body.strip(),
                re.IGNORECASE,
            ):
                problems.append("Step 1 must begin with a brief, natural greeting in the target language.")
            if re.search(r"\bi am writing (?:to you )?(?:regarding|about|to)\b", d.body, re.IGNORECASE):
                problems.append("Avoid stiff formal openers like 'I am writing to you regarding...' — write like a real human.")
            first_para = d.body.strip().split("\n\n")[1] if "\n\n" in d.body.strip() else d.body.strip()
            if re.match(r"^(?:i'm|i’m|i am|my name is|je suis|ich bin|soy|sono|sou|ik ben|أنا)\s+mhide\b", first_para.strip(), re.IGNORECASE):
                problems.append(
                    "Do NOT start your opening sentence after the greeting by introducing yourself ('I'm Mhide...') — open sentence 1 with a specific observation about THEIR business, and introduce yourself naturally in paragraph 2."
                )
            if re.search(r"\b(?:h1 headings?|h1 tags?|meta tags?|seo basics)\b", f"{d.subject} {d.body}", re.IGNORECASE):
                problems.append(
                    "Do NOT use technical SEO/HTML jargon ('H1 heading', 'meta tags', 'SEO basics') — speak in plain customer and booking outcomes."
                )
            if classify_situation(ctx) == "A" and re.search(
                r"\b(?:website improvements?|practical improvements?|improve your (?:current )?website)\b",
                d.body,
                re.IGNORECASE,
            ):
                problems.append(
                    "This business has NO standalone website — never offer 'website improvements'; offer a simple first website/homepage outline instead."
                )
            usable_findings = _filter_usable_reasons(ctx.audit_reasons)
            if ctx.language_code.lower().split("-", 1)[0] == "en" and usable_findings and not any(
                _finding_is_referenced(finding, d.body) for finding in usable_findings
            ):
                problems.append(
                    "Step 1 must name one specific finding from the verified audit, then connect it to one practical fix."
                )
        low_body = f"{d.subject} {d.body}".lower()
        for bad_noun in forbidden_cross_nouns:
            if re.search(rf"\b{re.escape(bad_noun)}\b", low_body):
                problems.append(
                    f"Step {d.step} wrongly refers to '{bad_noun}' even though this business is a '{ctx.inferred_specialty}'."
                )
    return problems


def _finding_is_referenced(finding: str, body: str) -> bool:
    """Check that the opening email actually mentions a verified finding, not just the business."""
    reason = finding.lower()
    text = re.sub(r"\s+", " ", body.lower())

    score = re.search(r"\b\d{1,3}\s*/\s*100\b", reason)
    if score:
        return re.sub(r"\s+", "", score.group(0)) in re.sub(r"\s+", "", text)
    if any(term in reason for term in ("http", "ssl", "tls", "not secure", "certificate")):
        return any(term in text for term in ("http", "https", "ssl", "tls", "not secure", "certificate"))
    if any(term in reason for term in ("viewport", "mobile layout", "phone screen")):
        return any(term in text for term in ("mobile", "phone", "responsive", "smartphone", "móvil", "téléphone", "handy", "携帯"))
    if any(term in reason for term in ("pagespeed", "page speed", "loading speed", "slow mobile")):
        return any(term in text for term in ("speed", "slow", "loading", "load time", "performance", "velocidad", "vitesse", "ladezeit"))
    if any(term in reason for term in ("booking", "contact form", "enquiry", "inquiry", "cta", "quote")):
        return any(term in text for term in ("booking", "book", "enquir", "inquir", "contact", "quote", "appointment", "consulta", "réserv", "anfrage", "kontakt"))
    if any(term in reason for term in ("no website", "standalone website", "website listed", "social/link-in-bio", "social profile")):
        has_web_reference = any(term in text for term in ("website", "web site", "site", "página web", "sitio", "website"))
        has_absence_reference = any(
            term in text
            for term in (
                "no ",
                "not ",
                "doesn't",
                "does not",
                "don't",
                "do not",
                "couldn't find",
                "could not find",
                "didn't find",
                "without",
                "rather than",
                "sin ",
                "pas de ",
                "keine ",
                "non ho trovato",
            )
        )
        return has_web_reference and has_absence_reference

    meaningful = [
        token
        for token in re.findall(r"[a-z0-9]{5,}", reason)
        if token not in {"website", "business", "detected", "verified", "appears", "during", "check", "found"}
    ]
    return any(token in text for token in meaningful)


def _draft_sequence_issues(drafts: list[DraftEmail], ctx: CopyContext) -> list[str]:
    """Apply shared factual, grounding, and unsupported-claim checks to any provider output."""
    from app.services.ai_reliability import check_unsupported_claims

    issues = _check_drafts_consistency(drafts, ctx)
    website_status = ctx.website_status or ("NO_WEBSITE_FOUND" if not ctx.website_url else "UNKNOWN")
    for draft in drafts:
        issues.extend(
            f"Step {draft.step}: {issue}"
            for issue in check_unsupported_claims(
                f"{draft.subject}\n{draft.body}",
                website_status=website_status,
            )
        )
    return list(dict.fromkeys(issues))


def _situation_offer_hint(situation: str, raw_offer: str | None) -> str:
    """Adapt the offer direction to the prospect's actual website condition (never 'website improvements' for no-site leads)."""
    if situation == "A":
        return "a simple 1-page homepage outline showing how services, hours, and enquiries could sit in one clear place"
    if situation == "D":
        return "a quick written note on what's breaking the link and how to get a clean page live again"
    if situation == "APP":
        return "a short 3-bullet outline for a lightweight branded iOS/mobile booking and loyalty app for repeat clients (since their website is already solid)"
    if raw_offer and raw_offer.strip():
        return raw_offer.strip()
    return "a short 2-bullet note on the exact fix worth tackling first"


def _build_llm_prompt(ctx: CopyContext) -> str:
    usable_reasons = _filter_usable_reasons(ctx.audit_reasons)
    situation = classify_situation(ctx)
    adaptive_offer = _situation_offer_hint(situation, ctx.offer_summary)
    lang_code = (ctx.language_code or "en").strip().lower().split("-", 1)[0].split("_", 1)[0] or "en"
    lang_name = (ctx.language_name or "English").strip() or "English"
    opt_out_line = get_opt_out_line(lang_code)
    sign_off = LOCALIZED_BEST_SIGN_OFF.get(lang_code, "Best,")
    country_upper = (ctx.country_code or "").upper()
    if lang_code != "en":
        language_directive = (
            f"LANGUAGE REQUIREMENT — CRITICAL: Write ALL 3 emails (subject lines, greetings, bodies, CTAs, sign-offs, and opt-out line) "
            f"in 100% natural, idiomatic {lang_name} ({lang_code}) as a native business writer would — NOT word-for-word translation from English! "
            f"Use culturally appropriate polite register (e.g. 'vous' in French, 'Sie' in German, 'u' in Dutch, polite です/ます in Japanese). "
            f"Keep the business name, street name, and 'Mhide' exact. Use sign-off '{sign_off}' and end Step 1 with: \"{opt_out_line}\""
        )
    elif country_upper in ("GB", "IE", "AU", "NZ"):
        language_directive = (
            f"REGIONAL TONE ({country_upper}): Write in crisp, understated British/Commonwealth English "
            f"(e.g. 'enquiries', 'optimise', 'colour') — warm, polite, never salesy or hyped. "
            f"End Step 1 with: \"{opt_out_line}\""
        )
    elif country_upper == "AE":
        language_directive = (
            f"REGIONAL TONE (UAE): Write in clear, polished, concise international business English "
            f"suited for Dubai/Abu Dhabi business owners — direct, respectful, zero fluff. "
            f"End Step 1 with: \"{opt_out_line}\""
        )
    else:
        language_directive = (
            f"REGIONAL TONE ({country_upper or 'US'}): Write in crisp, conversational American English "
            f"with short sentences that pass the 'thumb test' on a phone screen. End Step 1 with: \"{opt_out_line}\""
        )

    portfolio_rule = (
        f"MATCHED LIVE PROJECT PROOF (Step 2 ONLY, plain text — NO URLs!): {ctx.matching_project_proof}. "
        f"Mention this briefly ONLY in Step 2 because it directly matches this prospect's industry."
        if ctx.matching_project_proof
        else "PORTFOLIO PROOF RULE: NO scanned portfolio project matches this prospect's exact industry — DO NOT mention any past project name, client, or link anywhere in Steps 1–3!"
    )
    facts = {
        "business_name": ctx.business_name,
        "verified_business_type": ctx.inferred_specialty or ctx.niche_label,
        "verified_decision_maker_name": ctx.decision_maker_name,
        "city": ctx.city,
        "country_code": ctx.country_code,
        "outreach_language_code": lang_code,
        "outreach_language_name": lang_name,
        "street_or_area_address": ctx.address,
        "opening_hours": ctx.opening_hours,
        "has_phone_listed": ctx.has_phone,
        "website_url": ctx.website_url,
        "website_status": ctx.website_status,
        "resolved_final_url": ctx.final_url,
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
        "suggested_offer_angle_paraphrase_do_not_copy": adaptive_offer,
        "relevant_past_project_proof_plain_text": ctx.matching_project_proof,
        "portfolio_proof_directive": portfolio_rule,
        "sender_name": ctx.sender_name,
        "sender_title": ctx.sender_title,
    }
    return (
        "You are Mhide, an independent web & mobile app developer and elite B2B cold outreach strategist "
        "writing a personal 1-to-1 note to a real business owner after actually visiting their business online.\n\n"
        "Your #1 goal is EARNING A REAL HUMAN REPLY — NOT sounding like a cold-email agency or SEO salesperson.\n"
        f"{language_directive}\n"
        f"{portfolio_rule}\n\n"
        f"VERIFIED DOSSIER ON THIS BUSINESS (ground EVERY single word in these facts — invent NOTHING):\n"
        f"{json.dumps(facts, indent=2)}\n\n"
        "PHASE 1 — PICK ONE BEST CONVERSION-FOCUSED STRATEGY (never combine every strategy into one email):\n"
        "- A. Website Redesign Opportunity (outdated/poorly presented site): spotlight one presentation gap and offer to put together a tailored redesign concept.\n"
        "- B. Mobile Experience Improvement (verified mobile usability gap): explain how smoother phone browsing helps customers and offer a quick mobile improvement concept.\n"
        "- C. Conversion Improvement (verified missing/weak enquiry, quote, or booking path): explain the customer-journey impact and offer a clearer enquiry-flow idea.\n"
        "- D. Website Performance Improvement (verified slow loading): explain user-experience impact in plain English (zero jargon) and offer practical speed adjustments.\n"
        "- E. Online Presence Opportunity (no standalone website OR booking-platform-only like Treatwell/Fresha/Booksy): show how one dedicated site brings services, pricing, and direct enquiries together.\n"
        "- F. Specific Technical Improvement (verified SSL/HTTP/offline/DNS/metadata issue): explain the issue simply in business terms and propose one focused fix.\n"
        "- SKIP / APP: If `situation_classification` == 'APP' (strong site + repeat-client 4★+ business), pitch a lightweight branded iOS & Android app for 2-tap repeat bookings. If strong website with no verified gap or non-SMB entity, set `recommendation` to 'SKIP'.\n\n"
        "PHASE 2 — HUMAN PATTERN-INTERRUPT OPENING (CRITICAL FOR REPLIES):\n"
        "1. NEVER START WITH 'I'm Mhide, an independent web developer' OR 'I came across your website'! "
        "In mobile inbox previews, starting with 'I'm Mhide, a web developer' screams cold-sales spam and gets deleted instantly.\n"
        "2. START LINE 1 WITH THEIR REAL WORLD: Right after a natural greeting (`Hi Dr. Patel,` if `verified_decision_maker_name` is set, otherwise `Hi <Business> team,` or `Hi there,`), "
        "open directly with ONE specific, unmistakable observation from their dossier — e.g. a real service/project/treatment mentioned in `website_visible_text_excerpt`, their exact street/neighborhood, their strong review reputation, their Treatwell/Fresha booking setup, or what actually happened when opening their link on a phone.\n"
        "   If `verified_audit_findings` contains a specific issue, Step 1 MUST state one of those findings accurately in plain language and offer one practical fix for it. Never substitute a generic observation or infer a defect. If there is no verified issue, use a cautious question instead of inventing one.\n"
        "3. INTRODUCE YOURSELF NATURALLY IN PARAGRAPH 2: Weave in casually in the second short paragraph who you are and what you could fix or build (`I'm Mhide — I build fast booking sites & mobile apps for...` or `I build custom sites & booking flows as an independent web/app developer...`).\n"
        "4. BUSINESS-CONTEXT-FIRST REASONING — SPEAK OWNER OUTCOMES, NEVER DEV JARGON:\n"
        "   First understand what makes this exact business distinctive, who its customers are, and what action visitors need to take (e.g. booking a specialist session, comparing detailing packages, requesting a viewing/quote). "
        "NEVER pitch missing metadata, 'structural basics', missing schema, 'H1 headings', 'meta tags', 'SEO basics', or an outdated footer copyright year ALONE as the primary outreach reason. "
        "Translate any verified technical issue into plain customer reality (and skip when only weak signals exist):\n"
        "   - No mobile viewport -> 'on an iPhone, visitors have to pinch-zoom to read services and tap your number'\n"
        "   - HTTP Not Secure / SSL error -> 'browsers flash a Not Secure warning right next to your address when people tap your link'\n"
        "   - Treatwell / Fresha / Booksy -> mention the verified booking platform by name; you may suggest a separate branded information page that keeps the existing booking link, but do not claim fees, commissions, or competitor placement unless those facts are explicitly verified.\n"
        "   - No website / social-only -> 'searching your name in <City> lands on social/maps without one clean page showing services, pricing, and a 1-tap enquiry/booking button'\n"
        "   - `situation_classification` == 'APP' (strong existing site + 4★+ repeat-client business) -> compliment their existing site honestly (NEVER say 'redesign', 'rebuild', or 'outdated'!) and ask if they've considered a lightweight branded iOS & Android app for 2-tap repeat bookings & reminders.\n"
        "5. STRICT BUSINESS TYPE CONSISTENCY & SKIP GATE: Use `verified_business_type` accurately across all 3 steps. "
        "Set `recommendation` to 'SKIP' if they are a B2B wholesaler, government/school page, franchise, or have an already strong site without a clear 'APP' or verified defect opportunity.\n\n"
        "PHASE 3 — CURIOSITY-DRIVEN, LOW-FRICTION CTA & STRICT BANS:\n"
        "- SELL THE NEXT CONVERSATION, NOT WEBSITE DEVELOPMENT: Never use generic CTAs ('Would you be interested in my services?', 'Are you looking for a developer?', 'Can I help you with your website?', 'Would you like to schedule a meeting?').\n"
        "- Match the CTA to the chosen strategy — e.g., offering to put together a quick redesign concept, mobile flow concept, clearer enquiry path, or two practical written ideas (always conditional: 'I could put together...' or 'Would you be open to...').\n"
        "- Never imply that an outline, audit, demo, redesign concept, mock-up, or prototype has already been created unless verified, and never offer a video, Loom, or walkthrough (0 links in Step 1).\n"
        "- Do not invent prices, delivery timelines, commission savings, conversion lifts, customer losses, or performance guarantees. Describe a possible improvement, not a promised result.\n"
        "- In Step 2 (Day 4), add ONE fresh, practical customer-facing idea for their specific niche (NOT 'H1 tags'!) — ONLY mention `relevant_past_project_proof_plain_text` if it is non-null (no `.com` or URLs).\n"
        "- STRICT BANS (automatic rejection if violated):\n"
        "  * NEVER use generic subjects like 'your website', 'your website error', 'quick question', or 'Digital presence for ...'. Keep Step 1 subject 2–5 natural lowercase/title words naming their business, street, or exact topic (e.g. 'Kind and Dental HTTP warning', 'Direct bookings for Glow Salon', 'Quick question re: Webber + Studio mobile gallery').\n"
        "  * NEVER claim they are 'missing out on', 'losing customers/clients/patients', 'costing you', or 'scaring off customers'.\n"
        "  * NEVER claim their site is 'stuck on a verification screen'.\n"
        "  * NEVER state or guess Mhide's location ('based in ...', 'local to ...').\n"
        "  * NEVER use AI clichés ('online visibility', 'digital presence', 'unlock potential', 'high-converting', 'performance-focused', 'bridge that gap', 'one easy win', 'I noticed an opportunity', 'no pitch either way', 'just curious', 'worth sending over?', 'before committing to anything', 'I hope this email finds you well', 'I came across your', 'I would love to', 'in today's digital landscape', 'take your business to the next level', 'unlock your business potential', 'revolutionise your online presence').\n"
        "  * COPYRIGHT & ORIGINALITY: Write 100% original wording for THIS business. NEVER copy 8+ consecutive words from `website_visible_text_excerpt`.\n"
        "  * ZERO URLs, links, or domains with dots (`http`, `www`, `.com`, `.co.uk`, `.au`) in ANY of the 3 emails.\n\n"
        "PHASE 4 — 3-STEP SEQUENCE SPECS:\n"
        f"- Step 1 (Day 0): 45–65 words total across 2–3 short airy paragraphs (`\\n\\n`). Open with the verified business detail (NOT 'I'm Mhide'), weave in Mhide + practical fix/app angle in paragraph 2, end with one easy reply question. Sign off:\n{sign_off}\nMhide\nWeb & Mobile App Developer\n\n"
        f"And include this exact opt-out line at the very end of Step 1: \"{opt_out_line}\"\n"
        "- Step 2 (Day 4): 26–52 words. Subject starts with 'Re: '. Do NOT repeat Step 1 — add ONE brand-new practical customer-facing idea + plain-text mention of matching past project + easy reply question.\n"
        "- Step 3 (Day 9): 18–30 words. Subject starts with 'Re: '. Warm, zero-pressure close-out.\n\n"
        "Output VALID JSON ONLY with this exact object shape:\n"
        "{\n"
        '  "business_understanding": "1 specific sentence about what this exact business offers and to whom",\n'
        '  "research_findings": "1 specific sentence of verified facts from their site/listing",\n'
        '  "opportunity": "1 practical sentence on what a new/updated site or branded app would realistically improve",\n'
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


class _UnsafeDraftError(ValueError):
    pass


class GeminiCopywriter(CopywriterAdapter):
    """Optional Gemini REST API copywriter with automatic model failover and template fallback."""

    name = "gemini"
    FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite",
        "gemini-2.5-flash",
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
        self.last_model_used: str | None = None
        self.last_fallback_reason: str | None = None

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        self.last_brief = None
        self.last_model_used = None
        self.last_fallback_reason = None
        if not self.api_key.strip():
            self.last_brief = build_factual_brief(ctx)
            self.last_fallback_reason = "Gemini API key is missing."
            return await self._fallback.generate_sequence(ctx)

        models_to_try: list[str] = [self.model]
        for fm in self.FALLBACK_MODELS:
            if fm not in models_to_try:
                models_to_try.append(fm)

        import time as _time
        from app.services.ai_reliability import (
            OUTREACH_GEMINI_SCHEMA,
            OutreachSequenceResponseSchema,
            ai_telemetry,
            check_unsupported_claims,
            extract_gemini_usage,
        )

        payload = {
            "contents": [{"parts": [{"text": _build_llm_prompt(ctx)}]}],
            "generationConfig": {
                "temperature": 0.45,
                "responseMimeType": "application/json",
                "responseSchema": OUTREACH_GEMINI_SCHEMA,
                "thinkingConfig": {"thinkingBudget": 1024},
            },
        }
        last_exc: Exception | None = None
        async with httpx.AsyncClient(
            timeout=self.timeout_seconds, transport=self._transport
        ) as client:
            retry_count = 0
            for model_idx, model_name in enumerate(models_to_try):
                if model_idx > 0:
                    retry_count += 1
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_name}:generateContent"
                )
                t0 = _time.monotonic()
                in_tok = 0
                out_tok = 0
                val_failed = False
                halluc_flagged = False
                rep_attempted = False
                rep_succeeded = False
                try:
                    resp = await client.post(
                        url, headers={"x-goog-api-key": self.api_key}, json=payload
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    in_tok, out_tok = extract_gemini_usage(data)
                    parts = data["candidates"][0]["content"]["parts"]
                    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))

                    # Strict Pydantic validation (with legacy list fallback only if dict missing brief)
                    parsed_obj = json.loads(
                        re.sub(r"\s*```$", "", re.sub(r"^```(?:json)?\s*", "", text.strip()))
                    )
                    if isinstance(parsed_obj, dict) and "emails" in parsed_obj:
                        try:
                            validated = OutreachSequenceResponseSchema.model_validate(parsed_obj)
                            drafts = [DraftEmail(step=e.step, subject=e.subject, body=e.body) for e in validated.emails]
                            brief = {
                                "business_understanding": validated.business_understanding,
                                "research_findings": validated.research_findings,
                                "opportunity": validated.opportunity,
                                "recommendation": validated.recommendation,
                                "recommendation_reason": validated.recommendation_reason,
                            }
                        except Exception as v_exc:
                            val_failed = True
                            raise ValueError(f"Schema validation failed: {v_exc}") from v_exc
                    else:
                        drafts, brief = _parse_llm_response(text)

                    # Second-pass Fact, Hallucination & Consistency Verifier (AT MOST 1 repair attempt!)
                    problems = _draft_sequence_issues(drafts, ctx)
                    halluc_flagged = any(
                        "Unsupported" in issue or "Unverified" in issue or "Fabricated" in issue
                        for issue in problems
                    )

                    if problems and (not brief or brief.get("recommendation") != "SKIP"):
                        rep_attempted = True
                        repair_prompt = (
                            _build_llm_prompt(ctx)
                            + "\n\nSECOND-PASS FACT & LINT CRITIQUE — FIX THESE EXACT VIOLATIONS WITHOUT INVENTING NEW FACTS:\n"
                            + "\n".join(f"- {p}" for p in problems)
                            + f"\n\nPREVIOUS JSON TO FIX:\n{text}"
                        )
                        rep_resp = await client.post(
                            url,
                            headers={"x-goog-api-key": self.api_key},
                            json={
                                "contents": [{"parts": [{"text": repair_prompt}]}],
                                "generationConfig": {
                                    "temperature": 0.35,
                                    "responseMimeType": "application/json",
                                    "responseSchema": OUTREACH_GEMINI_SCHEMA,
                                    "thinkingConfig": {"thinkingBudget": 512},
                                },
                            },
                        )
                        if rep_resp.status_code == 200:
                            rep_data = rep_resp.json()
                            r_in, r_out = extract_gemini_usage(rep_data)
                            in_tok += r_in
                            out_tok += r_out
                            rep_parts = rep_data["candidates"][0]["content"]["parts"]
                            rep_text = "".join(p.get("text", "") for p in rep_parts if isinstance(p, dict))
                            rep_drafts, brief_rep = _parse_llm_response(rep_text)
                            rep_probs = _draft_sequence_issues(rep_drafts, ctx)
                            if rep_probs:
                                raise _UnsafeDraftError(
                                    "The repaired sequence still failed evidence checks: "
                                    + "; ".join(rep_probs[:3])
                                )
                            rep_succeeded = True
                            drafts = rep_drafts
                            problems = rep_probs
                            if brief_rep:
                                brief = brief_rep
                        else:
                            raise _UnsafeDraftError(
                                f"The repair request failed with HTTP {rep_resp.status_code}."
                            )

                    if problems:
                        raise _UnsafeDraftError(
                            "Generated sequence failed evidence checks: " + "; ".join(problems[:3])
                        )
                    self.last_brief = brief or build_factual_brief(ctx)
                    self.last_model_used = model_name
                    ai_telemetry.record(
                        operation="outreach_sequence",
                        model=model_name,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        latency_ms=(_time.monotonic() - t0) * 1000.0,
                        success=True,
                        validation_failed=val_failed,
                        hallucination_flagged=halluc_flagged,
                        repair_attempted=rep_attempted,
                        repair_succeeded=rep_succeeded,
                        retry_count=retry_count,
                    )
                    return drafts
                except Exception as exc:
                    last_exc = exc
                    err_cat = "rate_limit" if "429" in str(exc) else ("timeout" if isinstance(exc, httpx.TimeoutException) else ("validation" if val_failed else "api_error"))
                    ai_telemetry.record(
                        operation="outreach_sequence",
                        model=model_name,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        latency_ms=(_time.monotonic() - t0) * 1000.0,
                        success=False,
                        validation_failed=val_failed,
                        hallucination_flagged=halluc_flagged,
                        repair_attempted=rep_attempted,
                        repair_succeeded=False,
                        retry_count=1 if model_idx > 0 else 0,
                        used_fallback=(model_idx == len(models_to_try) - 1),
                        error_category=err_cat,
                    )
                    error = str(exc).replace(self.api_key, "[redacted]")[:240]
                    logger.info("Gemini model '%s' failed (%s); trying next.", model_name, error)
                    if isinstance(exc, _UnsafeDraftError):
                        break
                    continue

        self.last_fallback_reason = (
            str(last_exc).replace(self.api_key, "[redacted]")[:240]
            if last_exc
            else "All configured Gemini models failed."
        )
        logger.warning(
            "Gemini copywriter failed (%s); falling back to template.",
            self.last_fallback_reason,
        )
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
        self.last_fallback_reason: str | None = None

    async def generate_sequence(self, ctx: CopyContext) -> list[DraftEmail]:
        self.last_brief = None
        self.last_fallback_reason = None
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
                    "content": "You are Mhide, an independent web & mobile app developer writing clear, varied, human B2B emails.",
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
            issues = _draft_sequence_issues(drafts, ctx)
            if issues:
                raise _UnsafeDraftError(
                    "Generated sequence failed evidence checks: " + "; ".join(issues[:3])
                )
            self.last_brief = brief or build_factual_brief(ctx)
            return drafts
        except Exception as exc:
            logger.warning("OpenAI copywriter failed (%s); falling back to template.", exc)
            self.last_fallback_reason = str(exc)[:240]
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
            resp = await client.post(
                url,
                headers={"x-goog-api-key": clean_key},
                json=payload,
            )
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
