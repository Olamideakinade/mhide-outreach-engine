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


def build_multichannel_scripts(lead: Lead) -> dict[str, object]:
    """Generate native-language personalized messages for Email, Instagram DM, Facebook & WhatsApp.

    Attaches a scanned portfolio reference ONLY when it genuinely matches the lead's industry.
    """
    lang_info = _resolve_lead_lang(lead)
    lang_code = str(lang_info["code"]).split("-", 1)[0]
    lang_name = str(lang_info["name"])
    confidence_score = int(lang_info.get("confidence_score") or 55)
    detection_reason = str(lang_info.get("detection_reason") or "")
    brand = _short_display_brand(lead.business_name)
    city = (lead.city or "").strip()
    reasons = _clean_lead_reasons(lead)
    first_reason = reasons[0].strip().rstrip(".") if reasons else ""
    low_reason = first_reason.lower()
    is_app = (lead.opportunity_type or "").upper() == "MOBILE_APP_OPPORTUNITY"
    is_broken = bool(
        lead.website_url
        and (
            ".business.site" in lead.website_url.lower()
            or (lead.audit and (lead.audit.is_parked_or_dead or lead.audit.ssl_valid is False))
            or (lead.audit and lead.audit.website_status in ("CONFIRMED_OFFLINE", "DNS_FAILURE", "SSL_OR_TLS_ERROR"))
        )
    )
    is_http = bool(lead.website_url and lead.audit and lead.audit.has_https is False and lead.audit.reachable)
    has_site = bool(lead.website_url)
    has_social = bool(lead.social_url)

    proj = match_portfolio_project(
        niche_key=lead.niche_key,
        business_name=lead.business_name,
        specialty=lead.brand_summary or "",
        is_mobile_app_pitch=is_app,
    )
    proj_note_en = f" I recently worked on a similar setup for {proj.name} ({proj.url})." if proj else ""
    proj_note_plain = f" Similar live reference: {proj.name} ({proj.url}) — {proj.short_description}." if proj else ""

    if is_app:
        angle = "APP"
    elif not has_site and has_social:
        angle = "CASE_D_SOCIAL_ONLY"
    elif not has_site:
        angle = "CASE_A_NO_WEBSITE"
    elif is_broken:
        angle = "CASE_B_WEBSITE_DOWN"
    elif is_http or first_reason:
        angle = "CASE_C_OUTDATED"
    else:
        angle = "CASE_E_GOOD_WEBSITE"

    # ---- Localized WhatsApp, Instagram DM, Facebook Message, and Email Preview ----
    if lang_code == "fr":
        if angle == "CASE_B_WEBSITE_DOWN":
            wa = f"Bonjour {brand}, petit signalement : votre lien web à {city} ne s'ouvre pas correctement. Je suis Mhide, développeur web & app — voulez-vous que je vous indique ce qui bloque ?"
        elif not has_site:
            wa = f"Bonjour {brand}, en cherchant votre activité à {city}, je n'ai pas trouvé de site dédié pour vos services et prises de contact. Je suis Mhide, développeur web & app — seriez-vous ouvert à 2 idées rapides ?"
        else:
            wa = f"Bonjour {brand}, j'ai regardé votre page à {city} et repéré un point simple pour faciliter les réservations sur mobile. Je suis Mhide, développeur web — ça vous dit un résumé en 2 lignes ?"
        ig = f"Bonjour {brand} 👋 Petite question : gérez-vous toutes vos demandes à {city} ici ou avez-vous aussi un site dédié ? Je conçois des sites clairs pour les entreprises locales."
        fb = f"Bonjour l'équipe {brand}, je suis tombé sur votre page à {city}. Je suis Mhide, développeur web et mobile indépendant.{proj_note_en} Souhaitez-vous que je vous envoie 2 pistes simples pour faciliter vos demandes en ligne ?"
        em_subj = f"Idée rapide pour {brand}"
        em_body = fb
    elif lang_code == "de":
        if angle == "CASE_B_WEBSITE_DOWN":
            wa = f"Hallo {brand}, kurzer Hinweis: Ihr Website-Link in {city} öffnet sich derzeit nicht richtig. Ich bin Mhide, Web- & App-Entwickler — soll ich Ihnen kurz schreiben, woran es liegt?"
        elif not has_site:
            wa = f"Hallo {brand}, bei der Suche in {city} habe ich keine eigene Website für Leistungen & Anfragen gefunden. Ich bin Mhide, Web- & App-Entwickler — wären 2 kurze Ideen hilfreich?"
        else:
            wa = f"Hallo {brand}, ich habe mir Ihre Seite in {city} mobil angesehen und einen kleinen Punkt entdeckt, der Anfragen erleichtert. Soll ich ihn kurz teilen?"
        ig = f"Hallo {brand} 👋 Kurze Frage: laufen Buchungen/Anfragen in {city} bei euch nur über Social Media oder habt ihr eine eigene Seite? Ich baue schlanke Websites für lokale Betriebe."
        fb = f"Hallo {brand}-Team, ich habe mir Ihren Auftritt in {city} angesehen. Ich bin Mhide, selbstständiger Web- & App-Entwickler.{proj_note_en} Soll ich Ihnen 2 kurze, unverbindliche Hinweise schicken?"
        em_subj = f"Kurze Idee für {brand}"
        em_body = fb
    elif lang_code == "es":
        if angle == "CASE_B_WEBSITE_DOWN":
            wa = f"Hola {brand}, aviso rápido: el enlace web de {city} no abre bien ahora mismo. Soy Mhide, desarrollador web y app — ¿te comento brevemente qué habría que corregir?"
        elif not has_site:
            wa = f"Hola {brand}, buscando tu negocio en {city} no vi una web propia con servicios y contacto directo. Soy Mhide, desarrollador web — ¿te mando 2 ideas cortas?"
        else:
            wa = f"Hola {brand}, revisé tu página de {city} en móvil y vi un ajuste sencillo para facilitar reservas. ¿Quieres que te lo pase en dos líneas?"
        ig = f"¡Hola {brand}! Pregunta rápida: ¿en {city} gestionáis reservas solo por aquí o tenéis web propia? Diseño páginas sencillas y rápidas para negocios locales."
        fb = f"Hola equipo de {brand}, estuve viendo vuestro perfil en {city}. Soy Mhide, desarrollador web y móvil independiente.{proj_note_en} ¿Os envío 2 sugerencias breves?"
        em_subj = f"Idea rápida para {brand}"
        em_body = fb
    elif lang_code == "nl":
        if not has_site:
            wa = f"Hallo {brand}, bij het opzoeken in {city} zag ik nog geen eigen website met diensten en contact. Ik ben Mhide, web- & app-ontwikkelaar — zal ik 2 korte ideeën sturen?"
        else:
            wa = f"Hallo {brand}, ik bekeek jullie site in {city} op mobiel en zag een simpel punt om aanvragen makkelijker te maken. Zal ik het kort delen?"
        ig = f"Hoi {brand}! Korte vraag: doen jullie afspraken in {city} alleen via socials of ook via een eigen website?"
        fb = f"Hallo team van {brand}, ik bekeek jullie pagina in {city}. Ik ben Mhide, zelfstandig web- & app-ontwikkelaar.{proj_note_en} Zal ik 2 korte verbeterideeën sturen?"
        em_subj = f"Kort idee voor {brand}"
        em_body = fb
    elif lang_code == "ar":
        if not has_site:
            wa = f"مرحباً {brand}، عند البحث عنكم في {city} لم أجد موقعاً خاصاً يعرض الخدمات وطريقة الحجز المباشر. أنا Mhide مطوّر مواقع وتطبيقات — هل أرسل لكم فكرتين مختصرتين؟"
        else:
            wa = f"مرحباً {brand}، اطلعت على صفحتكم في {city} من الجوال ولاحظت تفصيلاً بسيطاً يسهل تواصل العملاء. هل تودّون أن أشاركه معكم باختصار؟"
        ig = f"مرحباً {brand} 👋 سؤال سريع: هل تعتمدون في {city} على السوشيال ميديا فقط أم يوجد لديكم موقع خاص بالحجوزات؟"
        fb = f"مرحباً فريق {brand}، أنا Mhide مطوّر مواقع وتطبيقات مستقل.{proj_note_en} يسعدني إرسال فكرتين مختصرتين لتسهيل الحجوزات والتواصل في {city}."
        em_subj = f"فكرة سريعة لـ {brand}"
        em_body = fb
    elif lang_code == "ms":
        if not has_site:
            wa = f"Hai {brand}, saya mencari perniagaan anda di {city} tetapi belum jumpa laman web khusus untuk senarai servis & pertanyaan terus. Saya Mhide, pembangun web & aplikasi — boleh saya kongsikan 2 idea ringkas?"
        else:
            wa = f"Hai {brand}, saya semak laman anda di {city} melalui telefon dan nampak satu penambahbaikan ringkas untuk mudahkan pelanggan hubungi anda. Boleh saya kongsikan?"
        ig = f"Hai {brand} — soalan ringkas: untuk lokasi di {city}, tempahan dibuat melalui DM sahaja atau ada laman web sendiri?"
        fb = f"Salam pasukan {brand}, saya Mhide, pembangun web & aplikasi bebas.{proj_note_en} Boleh saya hantar 2 cadangan ringkas untuk memudahkan tempahan dalam talian di {city}?"
        em_subj = f"Idea ringkas untuk {brand}"
        em_body = fb
    elif lang_code == "zh":
        if not has_site:
            wa = f"您好 {brand}，我在搜索您位于{city}的业务时，暂未找到专门展示服务与预约的官网。我是 Mhide，独立网站与 App 开发者 — 方便我发 2 个简洁的想法吗？"
        else:
            wa = f"您好 {brand}，我在手机上查看了您{city}的页面，发现一个小优化可以让客户咨询更顺畅。方便我简单说明吗？"
        ig = f"您好 {brand} — 请问您在{city}目前主要通过社交媒体接单，还是也有独立官网呢？"
        fb = f"您好 {brand} 团队，我是 Mhide，独立网站与移动应用开发者。{proj_note_en}如果方便，我可以发 2 条简洁建议供您参考。"
        em_subj = f"关于 {brand} 的一个小建议"
        em_body = fb
    elif lang_code == "it":
        if not has_site:
            wa = f"Ciao {brand}, cercando la vostra attività a {city} non ho trovato un sito dedicato con servizi e contatti rapidi. Sono Mhide, sviluppatore web e app — vi mando 2 idee brevi?"
        else:
            wa = f"Ciao {brand}, ho guardato il vostro sito a {city} da smartphone e ho notato un piccolo dettaglio per facilitare le richieste. Posso condividerlo in breve?"
        ig = f"Ciao {brand}! Domanda veloce: a {city} gestite le prenotazioni solo qui o avete anche un sito dedicato?"
        fb = f"Ciao team {brand}, sono Mhide, sviluppatore web e app indipendente.{proj_note_en} Vi va se vi invio 2 spunti pratici per facilitare le prenotazioni a {city}?"
        em_subj = f"Idea veloce per {brand}"
        em_body = fb
    elif lang_code == "pt":
        if not has_site:
            wa = f"Olá {brand}, pesquisei o vosso negócio em {city} e não encontrei um site próprio com serviços e contacto direto. Sou Mhide, programador web e app — posso partilhar 2 ideias rápidas?"
        else:
            wa = f"Olá {brand}, vi o vosso site em {city} no telemóvel e reparei num ajuste simples para facilitar pedidos. Posso enviar em 2 linhas?"
        ig = f"Olá {brand}! Pergunta rápida: em {city} recebem pedidos só por aqui ou também têm site próprio?"
        fb = f"Olá equipa {brand}, sou Mhide, programador web e mobile independente.{proj_note_en} Faz sentido enviar 2 sugestões curtas para facilitar reservas online em {city}?"
        em_subj = f"Ideia rápida para {brand}"
        em_body = fb
    else:
        # English (US/GB/AE/AU/CA/etc.) — crisp, conversational, value-before-selling
        gb = (lead.country_code or "").upper() in ("GB", "AU", "NZ", "IE")
        colour_word = "enquiries" if gb else "inquiries"
        if angle == "CASE_B_WEBSITE_DOWN":
            wa = f"Hey {brand} — quick heads up, the website link listed for your {city} spot isn't loading right now. I'm Mhide, an independent web & app developer. Want me to send a quick note on what's breaking it?"
            ig = f"Hey {brand} — tried checking your website link for {city} and it looks down on my end. Happy to help check what's causing it if you need a hand."
            fb = f"Hi {brand} team — quick heads up that the website link for your {city} location didn't load when I checked it. I'm Mhide, an independent web developer.{proj_note_en} Let me know if you'd like me to look at restoring or replacing it."
            em_subj = f"Heads up on {brand}'s website link"
            em_body = fb
        elif angle == "CASE_D_SOCIAL_ONLY":
            wa = f"Hey {brand} — saw your {city} business runs straight off social/booking platforms without your own website. Imagine clients seeing your services, prices, and booking directly in one spot. I'm Mhide, a web developer — open to 2 quick ideas?"
            ig = f"Hey {brand} — love the {city} page! Do you have a standalone website for prices & direct booking, or mostly running off DMs/links here?"
            fb = f"Hi {brand} team — noticed customers searching for you in {city} land on social/booking platforms instead of your own website. I'm Mhide, an independent web developer.{proj_note_en} Would a quick 2-bullet idea for an independent booking page be useful?"
            em_subj = f"Direct booking page for {brand}"
            em_body = fb
        elif angle == "CASE_A_NO_WEBSITE":
            wa = f"Hey {brand} — searched for your {city} business and couldn't find a dedicated website for services, pricing, or quick {colour_word}. I'm Mhide, an independent web & app developer — want me to share 2 quick ideas for a clean starter site?"
            ig = f"Hey {brand} — quick question: do you have a website for your {city} location I missed, or mostly taking {colour_word} by phone/DM?"
            fb = f"Hi {brand} team — when someone looks up {brand} in {city}, there isn't a standalone website showing your services and making it easy to reach out. I'm Mhide, an independent web developer.{proj_note_en} Happy to send a simple 2-bullet outline if you've considered setting one up."
            em_subj = f"Quick website idea for {brand}"
            em_body = fb
        elif angle == "APP":
            wa = f"Hey {brand} — your {city} website already looks solid. Have you considered a lightweight branded iOS & Android app so repeat clients can rebook in 2 taps? I'm Mhide, a web & mobile app developer — open to a quick outline?"
            ig = f"Hey {brand} — great setup in {city}! Have you ever thought about adding a simple branded booking app for your regulars?"
            fb = f"Hi {brand} team — your {city} website covers first-time visitors well. I'm Mhide, an independent web & mobile app developer.{proj_note_en} Worth sending a 2-bullet thought on a lightweight repeat-booking app?"
            em_subj = f"Mobile booking app idea for {brand}"
            em_body = fb
        elif is_http:
            wa = f"Hey {brand} — quick heads up, your {city} site still loads over HTTP so browsers flag it as 'Not Secure'. I'm Mhide, a web developer — want me to send a quick note on fixing that cleanly?"
            ig = f"Hey {brand} — quick heads up that your {city} website shows a 'Not Secure' warning in Chrome on my end. Happy to share how to fix it if helpful."
            fb = f"Hi {brand} team — noticed your {city} website opens over HTTP ('Not Secure'). I'm Mhide, an independent web developer.{proj_note_en} Want two quick notes on securing it and tidying the mobile contact flow?"
            em_subj = f"Not Secure warning on {brand}"
            em_body = fb
        else:
            wa = f"Hey {brand} — checked your {city} website on my phone ({first_reason[0].lower() + first_reason[1:] if first_reason else 'saw a simple mobile usability tweak'}). I'm Mhide, a web developer — want 2 quick ideas to make {colour_word} easier?"
            ig = f"Hey {brand} — checked your {city} site on mobile and spotted a quick fix that makes booking/contact simpler. Mind if I share it?"
            fb = f"Hi {brand} team — looked through your {city} site on my phone and spotted a small improvement that would make it easier for visitors to see services and enquire. I'm Mhide, an independent web developer.{proj_note_en} Worth a quick 2-line note?"
            em_subj = f"Mobile idea for {brand}"
            em_body = fb

    return {
        "lead_id": lead.id,
        "business_name": lead.business_name,
        "detected_language": lang_name,
        "language_code": lang_code,
        "language_name": lang_name,
        "confidence_score": confidence_score,
        "detection_reason": detection_reason,
        "sales_angle": angle,
        "matched_portfolio": proj.to_dict() if proj else None,
        "matched_portfolio_note": proj_note_plain.strip() if proj_note_plain else None,
        "email_subject": em_subj,
        "email_body": em_body,
        "instagram_dm": ig,
        "facebook_message": fb,
        "whatsapp_message": wa,
    }


def build_dm_script(lead: Lead) -> str:
    """Generate a short, localized, platform-natural WhatsApp/DM message."""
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
