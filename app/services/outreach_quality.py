"""Phase 16: Copyright-safe originality guard, 9-criterion message quality scorer,
multi-channel generator (email / whatsapp / facebook / contact_form), and honest conversion analytics.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Lead, Message, SendLog, Sequence

_SIGNATURE_IGNORE_MARKERS = (
    "if this isn't relevant",
    "won't reach out again",
    "web & mobile app developer",
    "mobile app developer",
    "web developer",
    "best,",
    "regards,",
    "cheers,",
    "mhide",
)

_FORBIDDEN_CLICHE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\bhope this (?:email|message) finds you well\b", "Overused opener ('hope this email finds you well')"),
    (r"\bi came across your (?:amazing|wonderful|incredible|fantastic) business\b", "Excessive generic compliment"),
    (r"\bwould love to collaborate\b", "Generic pitch cliché ('would love to collaborate')"),
    (r"\byour online presence needs improvement\b", "Unsupported vague criticism"),
    (r"\b(?:limited spots?|only \d+ slots?|act fast|today only|last chance)\b", "Fake urgency or scarcity"),
    (r"\b(?:guaranteed (?:sales|clients|leads|revenue|rankings?|results?)|#1 on google)\b", "Guaranteed results claim"),
    (r"\bi am (?:a )?(?:passionate|results-driven|dedicated) (?:freelancer|developer)\b", "Agency/desperate cliché intro"),
    (r"\bunlock your (?:business'?s? )?(?:full )?potential\b", "AI marketing cliché"),
)

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F900-\U0001F9FF"
    "\U00002600-\U000027BF"
    "]+"
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n{2,}")

# Ordinary short professional boilerplate tokens excluded from duplication checks
_COMMON_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "you", "your", "are", "from",
    "have", "has", "can", "will", "not", "but", "about", "what", "how", "when",
    "would", "could", "just", "quick", "site", "website", "page", "hello", "hi",
    "hey", "best", "thanks", "thank", "reply", "send", "like", "more", "into",
    "their", "they", "our", "out", "one", "all", "get", "see", "let", "know",
    "mhide", "developer", "web", "relevant", "reach", "again", "team", "business",
}


def _norm_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9à-ÿ\u0600-\u06FF]+", (text or "").lower())


def _content_sentences(text: str) -> list[str]:
    sents: list[str] = []
    for raw in _SENTENCE_SPLIT_RE.split((text or "").strip()):
        clean = re.sub(r"\s+", " ", raw).strip()
        if len(clean) < 28:
            continue
        low = clean.lower()
        if any(m in low for m in _SIGNATURE_IGNORE_MARKERS) and len(clean) < 90:
            continue
        sents.append(clean)
    return sents


def _distinct_ngrams(words: list[str], n: int = 8) -> set[tuple[str, ...]]:
    if len(words) < n:
        return set()
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


@dataclass
class OriginalityReport:
    """Copyright-safety and repetition check result for a generated message."""

    passed: bool = True
    originality_score: int = 100
    copied_source_phrases: list[str] = field(default_factory=list)
    repeated_sentences: list[str] = field(default_factory=list)
    duplicate_subject: bool = False
    duplicate_opening: bool = False
    max_similarity_to_prior: float = 0.0
    flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_message_originality(
    *,
    subject: str,
    body: str,
    website_excerpt: str | None = None,
    prior_messages: list[tuple[str, str]] | None = None,
    known_templates: list[str] | None = None,
) -> OriginalityReport:
    """Detect verbatim copied website text, duplicate subjects/openings, and excessive repetition.

    Ordinary short professional phrases are intentionally NOT flagged as copyright issues.
    """
    rep = OriginalityReport()
    body_words = _norm_words(body)
    body_sents = _content_sentences(body)
    subj_norm = re.sub(r"\s+", " ", (subject or "").strip().lower())
    opening_norm = body_sents[0].lower() if body_sents else ""

    # 1. Verbatim copied website text check (8+ consecutive word match!)
    if website_excerpt:
        src_ngrams = _distinct_ngrams(_norm_words(website_excerpt), n=8)
        msg_ngrams = _distinct_ngrams(body_words, n=8)
        copied = src_ngrams & msg_ngrams
        if copied:
            sample = " ".join(sorted(copied)[0])
            rep.copied_source_phrases.append(sample)
            rep.flags.append(f"Copied 8+ contiguous words from website copy: '{sample}'")
            rep.originality_score -= min(45, 20 * len(copied))

    # 2. Check against prior generated/sent messages (across campaign / history)
    body_tokens = {w for w in body_words if len(w) >= 4 and w not in _COMMON_STOPWORDS}
    prior_sents_set: set[str] = set()
    max_sim = 0.0
    for p_subj, p_body in prior_messages or []:
        p_subj_norm = re.sub(r"\s+", " ", (p_subj or "").strip().lower())
        if subj_norm and p_subj_norm and subj_norm == p_subj_norm and not subj_norm.startswith("re:"):
            rep.duplicate_subject = True
        p_sents = _content_sentences(p_body)
        if opening_norm and p_sents and opening_norm == p_sents[0].lower():
            rep.duplicate_opening = True
        for ps in p_sents:
            prior_sents_set.add(ps.lower())
        p_tokens = {w for w in _norm_words(p_body) if len(w) >= 4 and w not in _COMMON_STOPWORDS}
        sim = _jaccard(body_tokens, p_tokens)
        if sim > max_sim:
            max_sim = sim

    rep.max_similarity_to_prior = round(max_sim, 2)
    for s in body_sents:
        if s.lower() in prior_sents_set:
            rep.repeated_sentences.append(s[:120])

    if rep.duplicate_subject:
        rep.flags.append("Subject line exactly duplicates a previous outreach message.")
        rep.originality_score -= 18
    if rep.duplicate_opening:
        rep.flags.append("Opening sentence duplicates a previous outreach message.")
        rep.originality_score -= 18
    if rep.repeated_sentences:
        rep.flags.append(f"{len(rep.repeated_sentences)} sentence(s) repeated verbatim from prior messages.")
        rep.originality_score -= min(30, 12 * len(rep.repeated_sentences))
    if max_sim >= 0.72:
        rep.flags.append(f"High lexical similarity ({round(max_sim * 100)}%) to an existing outreach message.")
        rep.originality_score -= 22
    elif max_sim >= 0.58:
        rep.flags.append(f"Moderate similarity ({round(max_sim * 100)}%) to a prior message — consider varying phrasing.")
        rep.originality_score -= 8

    # 3. Check against stored static templates verbatim
    for tpl in known_templates or []:
        tpl_ngrams = _distinct_ngrams(_norm_words(tpl), n=9)
        if tpl_ngrams & _distinct_ngrams(body_words, n=9):
            rep.flags.append("Contains 9+ consecutive words matching a static reference template.")
            rep.originality_score -= 25
            break

    rep.originality_score = max(0, min(100, rep.originality_score))
    rep.passed = (
        len(rep.copied_source_phrases) == 0
        and max_sim < 0.75
        and rep.originality_score >= 65
    )
    return rep


@dataclass
class QualityScoreReport:
    """Explainable 9-criterion outreach quality evaluation."""

    total_score: int
    tier: str  # strong | acceptable | regenerate_or_review
    passed_gate: bool
    hard_blocked: bool
    criteria: dict[str, int]
    issues: list[str]
    originality: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def score_outreach_message(
    *,
    channel: str,
    step: int,
    subject: str,
    body: str,
    business_name: str,
    city: str = "",
    website_excerpt: str | None = None,
    has_verified_identity: bool = True,
    has_evidence_for_defect: bool = True,
    opportunity_type: str | None = None,
    language_code: str = "en",
    expected_language: str = "en",
    prior_messages: list[tuple[str, str]] | None = None,
) -> QualityScoreReport:
    """Evaluate a message across all 9 Phase 16 criteria (0–100)."""
    issues: list[str] = []
    hard_blocked = False
    text = (body or "").strip()
    low = f"{subject}\n{text}".lower()
    words = text.split()
    wc = len(words)

    # 1. Originality
    orig = check_message_originality(
        subject=subject,
        body=text,
        website_excerpt=website_excerpt,
        prior_messages=prior_messages,
    )
    s_originality = orig.originality_score
    if orig.copied_source_phrases:
        hard_blocked = True
    issues.extend(orig.flags)

    # 2. Accuracy (hard-gated!)
    s_accuracy = 100
    if not has_verified_identity:
        s_accuracy = 35
        hard_blocked = True
        issues.append("Business identity is not verified — cannot pass quality gate.")
    if not has_evidence_for_defect:
        s_accuracy = min(s_accuracy, 40)
        hard_blocked = True
        issues.append("Message claims a defect without supporting audit evidence.")
    if re.search(r"\b(guaranteed|losing customers|costing you money|scaring off)\b", low):
        s_accuracy = min(s_accuracy, 45)
        issues.append("Contains unsupported outcome or revenue-loss claim.")

    # 3. Personalization
    s_personal = 50
    brand_toks = [t for t in _norm_words(business_name) if len(t) >= 3]
    if brand_toks and any(t in low for t in brand_toks[:3]):
        s_personal += 30
    else:
        issues.append("Message does not clearly reference the specific business name.")
    if city and city.lower() in low:
        s_personal += 20
    elif channel == "email":
        s_personal += 10
    s_personal = min(100, s_personal)

    # 4. Relevance
    s_relevance = 95
    opp_upper = (opportunity_type or "").upper()
    if opp_upper == "ENTERPRISE_OR_CHAIN":
        if re.search(r"\b(redesign|rebuild|replace your site|outdated)\b", low):
            s_relevance = 30
            hard_blocked = True
            issues.append("Pitches redesign to a WELL_BUILT_WEBSITE or ENTERPRISE_OR_CHAIN lead.")
    elif opp_upper == "WELL_BUILT_WEBSITE":
        is_app_pitch = bool(re.search(r"\b(mobile app|ios|android|client app|booking app)\b", low))
        is_negated_redesign = bool(re.search(r"\b(?:not|no|without|aren't|isn't)\b[^.!?\n]{0,35}\bredesign\b", low))
        if not is_app_pitch and not is_negated_redesign and re.search(r"\b(redesign|rebuild|replace your site|outdated)\b", low):
            s_relevance = 30
            hard_blocked = True
            issues.append("Pitches redesign to a WELL_BUILT_WEBSITE or ENTERPRISE_OR_CHAIN lead.")

    # 5. Naturalness (penalize AI clichés & excessive emojis)
    s_natural = 100
    for pattern, desc in _FORBIDDEN_CLICHE_PATTERNS:
        if re.search(pattern, low, flags=re.IGNORECASE):
            s_natural -= 25
            issues.append(desc)
    emojis = _EMOJI_RE.findall(text)
    if sum(len(e) for e in emojis) > 2:
        s_natural -= 20
        issues.append("Too many emojis for credible B2B outreach.")
    s_natural = max(0, s_natural)

    # 6. Clarity
    s_clarity = 95 if ("\n" in text or wc <= 65) else 72
    if len(re.findall(r"\b(synergy|paradigm|omnichannel|conversion funnel optimization|roi amplification)\b", low)):
        s_clarity -= 20
        issues.append("Contains unnecessary marketing jargon.")

    # 7. Conciseness (channel-aware bounds)
    bounds = {
        "email": (25, 130) if step == 1 else (15, 95),
        "whatsapp": (12, 55),
        "facebook": (12, 65),
        "contact_form": (15, 85),
    }
    min_w, max_w = bounds.get(channel, (15, 130))
    if min_w <= wc <= max_w:
        s_concise = 100
    elif wc < min_w:
        s_concise = 65
        issues.append(f"Message too short for {channel} ({wc} words; target {min_w}–{max_w}).")
    else:
        s_concise = 62
        issues.append(f"Message too long for {channel} ({wc} words; target {min_w}–{max_w}).")

    # 8. CTA (single low-pressure question or reply prompt)
    q_count = text.count("?")
    if q_count == 1 or (channel != "email" and q_count <= 1 and any(k in low for k in ("let me know", "happy to share", "ok if", "okay if"))):
        s_cta = 100
    elif q_count == 0:
        s_cta = 72
        if step == 1:
            issues.append("Missing a simple low-pressure CTA question.")
    else:
        s_cta = 65
        issues.append(f"Multiple questions ({q_count}) — keep to one easy CTA.")

    # 9. Localization
    s_local = 100
    if expected_language and language_code and language_code.lower()[:2] != expected_language.lower()[:2]:
        s_local = 55
        issues.append(
            f"Language mismatch: message is '{language_code}' while business expects '{expected_language}'."
        )

    criteria = {
        "accuracy": s_accuracy,
        "personalization": s_personal,
        "relevance": s_relevance,
        "naturalness": s_natural,
        "clarity": s_clarity,
        "conciseness": s_concise,
        "originality": s_originality,
        "cta": s_cta,
        "localization": s_local,
    }

    # Weighted average emphasizing accuracy, originality & personalization
    weights = {
        "accuracy": 0.16,
        "personalization": 0.13,
        "relevance": 0.12,
        "naturalness": 0.13,
        "clarity": 0.08,
        "conciseness": 0.09,
        "originality": 0.14,
        "cta": 0.08,
        "localization": 0.07,
    }
    total = round(sum(criteria[k] * weights[k] for k in weights))
    if hard_blocked:
        total = min(total, 60)

    if total >= 90 and not hard_blocked:
        tier = "strong"
    elif total >= 75 and not hard_blocked:
        tier = "acceptable"
    else:
        tier = "regenerate_or_review"

    return QualityScoreReport(
        total_score=total,
        tier=tier,
        passed_gate=(total >= 75 and not hard_blocked),
        hard_blocked=hard_blocked,
        criteria=criteria,
        issues=issues,
        originality=orig.to_dict(),
    )


def _localized_greeting(lang: str, brand: str, casual: bool = False) -> str:
    code = (lang or "en").lower()[:2]
    if code == "fr":
        return f"Bonjour {brand}," if not casual else f"Bonjour l'équipe {brand},"
    if code == "es":
        return f"Hola {brand}," if not casual else f"Hola equipo de {brand},"
    if code == "de":
        return f"Hallo {brand}-Team,"
    if code == "it":
        return f"Ciao {brand},"
    if code == "pt":
        return f"Olá {brand},"
    if code == "nl":
        return f"Hallo {brand},"
    if code == "ar":
        return f"مرحباً فريق {brand}،"
    return f"Hi {brand}," if casual else f"Hi {brand} team,"


def generate_channel_message(
    lead: Lead,
    *,
    channel: str = "whatsapp",
    language_override: str | None = None,
) -> dict[str, Any]:
    """Generate distinct, native-feeling, copyright-safe outreach for whatsapp / facebook / contact_form.

    Never simply truncates an email. Adapts cleanly to website condition and language.
    """
    cfg = get_settings()
    brand = lead.business_name.strip()
    city = lead.city.strip()
    audit = lead.audit
    meta = dict(lead.metadata_json or {})
    opp = ((audit.opportunity_type if audit else None) or lead.opportunity_type or "").upper()
    ex = ((audit.existence_status if audit else None) or lead.discovery_status or "").upper()
    lang = (
        language_override
        or (audit.detected_language if audit else None)
        or lead.preferred_language
        or "en"
    ).lower()[:2]
    reasons = (audit.reasons_json if (audit and audit.reasons_json) else []) or []
    seed = int(hashlib.sha256(f"{channel}|{lead.id}|{brand}".encode("utf-8")).hexdigest()[:8], 16)
    v = seed % 3

    # Skip forcing a redesign pitch on strong/enterprise websites!
    if opp in ("WELL_BUILT_WEBSITE", "ENTERPRISE_OR_CHAIN"):
        return {
            "channel": channel,
            "language_code": lang,
            "recommended_action": "SKIP",
            "reason": f"Lead classified as {opp} — no forced pitch generated.",
            "subject": "",
            "body": "",
            "quality": None,
        }

    # Build grounded single observation phrase
    first_obs = ""
    if ex in ("SOCIAL_ONLY",):
        first_obs = f"your {city} listing links straight to social right now"
    elif ex in ("NO_WEBSITE_FOUND", "DIRECTORY_ONLY") or not lead.website_url:
        first_obs = f"there isn't a standalone website attached to your {city} listing"
    elif reasons:
        clean_r = reasons[0].strip().rstrip(".")
        low_r = clean_r.lower()
        if not any(m in low_r for m in ("verify manually", "automated check", "cloudflare", "quota")):
            first_obs = clean_r[0].lower() + clean_r[1:]

    if not first_obs:
        return {
            "channel": channel,
            "language_code": lang,
            "recommended_action": "REVIEW",
            "reason": "No verified specific observation available yet — run research before messaging.",
            "subject": "",
            "body": "",
            "quality": None,
        }

    # Local-language concise WhatsApp / DM variations
    if channel == "whatsapp":
        greeting = _localized_greeting(lang, brand, casual=True)
        if lang == "fr":
            body = f"{greeting} je suis {cfg.sender_name}, développeur web. J'ai remarqué un point concret pour {brand} à {city} — puis-je vous envoyer une brève idée d'amélioration ?"
        elif lang == "es":
            body = f"{greeting} soy {cfg.sender_name}, desarrollador web. Vi un detalle concreto sobre la web de {brand} en {city}. ¿Te parece bien si te comparto una idea breve?"
        elif lang == "de":
            body = f"{greeting} ich bin {cfg.sender_name}, Webentwickler. Mir ist ein konkreter Punkt bei {brand} in {city} aufgefallen — darf ich Ihnen eine kurze Idee schicken?"
        elif lang == "ar":
            body = f"{greeting} أنا {cfg.sender_name} مطوّر مواقع. لاحظت نقطة عملية تخص موقع {brand} في {city}. هل يناسبكم أن أشارككم فكرة مختصرة؟"
        else:
            openers = (
                f"{greeting} I'm {cfg.sender_name}, a web developer. Noticed {first_obs}.",
                f"{greeting} quick note from {cfg.sender_name} (web developer) — {first_obs}.",
                f"{greeting} {cfg.sender_name} here, I build business sites. Saw {first_obs}.",
            )
            ctas = (
                "Okay if I share a quick 1-page idea?",
                "Want me to send a short written outline?",
                "Is updating that on your list this month?",
            )
            body = f"{openers[v]} {ctas[v]}"
        subject = ""
    elif channel == "facebook":
        greeting = _localized_greeting(lang, brand, casual=True)
        body = (
            f"{greeting} I'm {cfg.sender_name}, an independent web developer. "
            f"While checking {brand} in {city}, I saw {first_obs}. "
            f"Happy to send over a simple direction if improving it is on your radar — would that be helpful?"
        )
        subject = ""
    else:  # contact_form
        greeting = _localized_greeting(lang, brand, casual=False)
        subject = f"{brand} — quick web note"
        body = (
            f"{greeting}\n\n"
            f"I'm {cfg.sender_name}, a web developer ({cfg.sender_portfolio_url}). "
            f"Noticed {first_obs}. If making services and enquiries clearer for {city} visitors is a priority, "
            f"would you like a brief outline of how I'd approach it?"
        )

    qual = score_outreach_message(
        channel=channel,
        step=1,
        subject=subject,
        body=body,
        business_name=brand,
        city=city,
        website_excerpt=(audit.raw_excerpt if audit else None),
        has_verified_identity=(lead.identity_status not in ("IDENTITY_MISMATCH", "REJECTED")),
        has_evidence_for_defect=True,
        opportunity_type=opp or None,
        language_code=lang,
        expected_language=lang,
    )
    return {
        "channel": channel,
        "language_code": lang,
        "recommended_action": "SEND_CANDIDATE" if qual.passed_gate else "REVIEW",
        "reason": "Original, concise message generated from verified lead context.",
        "subject": subject,
        "body": body,
        "quality": qual.to_dict(),
    }


def build_conversion_analytics(db: Session) -> dict[str, Any]:
    """Compute honest conversion analytics strictly from real recorded DB rows (zero fabricated stats)."""
    leads = db.execute(select(Lead)).scalars().all()
    lead_map = {l.id: l for l in leads}
    messages = db.execute(select(Message)).scalars().all()
    logs = db.execute(select(SendLog)).scalars().all()

    def _bucket() -> dict[str, int]:
        return {
            "generated": 0,
            "approved": 0,
            "sent": 0,
            "failed": 0,
            "replies": 0,
            "positive_replies": 0,
            "negative_replies": 0,
            "unsubscribes": 0,
            "won": 0,
        }

    totals = _bucket()
    by_industry: dict[str, dict[str, int]] = {}
    by_country: dict[str, dict[str, int]] = {}
    by_language: dict[str, dict[str, int]] = {}
    by_channel: dict[str, dict[str, int]] = {}
    by_condition: dict[str, dict[str, int]] = {}

    def _inc(group: dict[str, dict[str, int]], key: str, field_name: str) -> None:
        k = (key or "unknown").strip() or "unknown"
        if k not in group:
            group[k] = _bucket()
        group[k][field_name] += 1

    for m in messages:
        lead = lead_map.get(m.lead_id)
        if lead is None:
            continue
        ind = lead.niche_key or "unknown"
        cc = lead.country_code or "unknown"
        lang = m.language_code or lead.preferred_language or "en"
        ch = m.channel or "email"
        cond = lead.opportunity_type or lead.discovery_status or "UNKNOWN"

        if m.direction == "out":
            for grp, key in (
                (by_industry, ind),
                (by_country, cc),
                (by_language, lang),
                (by_channel, ch),
                (by_condition, cond),
            ):
                _inc(grp, key, "generated")
            totals["generated"] += 1
            if m.status == "approved":
                totals["approved"] += 1
                for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                    _inc(grp, key, "approved")
            elif m.status == "sent" and not m.dry_run:
                totals["sent"] += 1
                for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                    _inc(grp, key, "sent")
            elif m.status == "failed":
                totals["failed"] += 1
                for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                    _inc(grp, key, "failed")
        elif m.direction == "in" and m.status == "received":
            totals["replies"] += 1
            sent = (m.sentiment or "").lower()
            for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                _inc(grp, key, "replies")
            if sent == "positive":
                totals["positive_replies"] += 1
                for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                    _inc(grp, key, "positive_replies")
            elif sent in ("not_interested",):
                totals["negative_replies"] += 1
                for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                    _inc(grp, key, "negative_replies")
            elif sent == "unsubscribe":
                totals["unsubscribes"] += 1
                for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_channel, ch), (by_condition, cond)):
                    _inc(grp, key, "unsubscribes")

    for l in leads:
        if l.status == "won":
            totals["won"] += 1
            ind = l.niche_key or "unknown"
            cc = l.country_code or "unknown"
            lang = l.preferred_language or "en"
            cond = l.opportunity_type or l.discovery_status or "UNKNOWN"
            for grp, key in ((by_industry, ind), (by_country, cc), (by_language, lang), (by_condition, cond)):
                _inc(grp, key, "won")

    # Include real logged WhatsApp sends
    wa_sent = sum(1 for lg in logs if lg.event_type == "whatsapp_sent")
    if wa_sent:
        _inc(by_channel, "whatsapp", "sent")
        by_channel["whatsapp"]["sent"] = wa_sent

    sent_total = totals["sent"]
    reply_rate = round((totals["replies"] / sent_total) * 100, 1) if sent_total > 0 else 0.0
    positive_rate = round((totals["positive_replies"] / sent_total) * 100, 1) if sent_total > 0 else 0.0

    return {
        "totals": totals,
        "rates": {
            "reply_rate_pct": reply_rate,
            "positive_reply_rate_pct": positive_rate,
            "note": "Computed strictly from real confirmed outbound sends and recorded replies (dry-run sends excluded).",
        },
        "by_industry": by_industry,
        "by_country": by_country,
        "by_language": by_language,
        "by_channel": by_channel,
        "by_website_condition": by_condition,
        "campaign_learning": _build_campaign_learning(leads, messages, logs),
    }


def _build_campaign_learning(
    leads: list[Lead],
    messages: list[Message],
    logs: list[SendLog],
    *,
    minimum_sample_size: int = 10,
) -> dict[str, Any]:
    """Return descriptive segment signals from distinct leads with confirmed real outreach."""
    lead_map = {lead.id: lead for lead in leads}
    segments: dict[str, dict[str, dict[str, set[int]]]] = {}
    sent_channels_by_lead: dict[int, set[str]] = {}

    def values_for(lead: Lead, channel: str) -> tuple[tuple[str, str], ...]:
        values = (
            ("niche", lead.niche_key or ""),
            ("country", lead.country_code or ""),
            ("website_condition", lead.opportunity_type or lead.discovery_status or ""),
            ("channel", channel),
        )
        return tuple(
            (dimension, value.strip())
            for dimension, value in values
            if value and value.strip().lower() not in ("unknown", "none")
        )

    def add(lead: Lead, channel: str, metric: str) -> None:
        for dimension, value in values_for(lead, channel):
            bucket = (
                segments.setdefault(dimension, {})
                .setdefault(value, {})
                .setdefault(metric, set())
            )
            bucket.add(lead.id)

    for message in messages:
        if (
            message.direction == "out"
            and message.status == "sent"
            and not message.dry_run
        ):
            lead = lead_map.get(message.lead_id)
            if lead is None:
                continue
            channel = (message.channel or "email").strip().lower()
            sent_channels_by_lead.setdefault(lead.id, set()).add(channel)
            add(lead, channel, "contacted")

    for log in logs:
        if log.event_type != "whatsapp_sent" or log.lead_id not in lead_map:
            continue
        lead = lead_map[log.lead_id]
        sent_channels_by_lead.setdefault(lead.id, set()).add("whatsapp")
        add(lead, "whatsapp", "contacted")

    for message in messages:
        if message.direction != "in" or message.status != "received":
            continue
        lead = lead_map.get(message.lead_id)
        if lead is None:
            continue
        channel = (message.channel or "email").strip().lower()
        if channel not in sent_channels_by_lead.get(lead.id, set()):
            continue
        add(lead, channel, "replies")
        if (message.sentiment or "").lower() == "positive":
            add(lead, channel, "positive_replies")

    for lead in leads:
        if lead.status != "won":
            continue
        for channel in sent_channels_by_lead.get(lead.id, set()):
            add(lead, channel, "wins")

    observations: list[dict[str, Any]] = []
    for dimension, groups in segments.items():
        for value, metrics in groups.items():
            contacted = len(metrics.get("contacted", set()))
            if contacted < minimum_sample_size:
                continue
            replies = len(metrics.get("replies", set()))
            positive_replies = len(metrics.get("positive_replies", set()))
            wins = len(metrics.get("wins", set()))
            observations.append(
                {
                    "dimension": dimension,
                    "segment": value,
                    "contacted": contacted,
                    "replies": replies,
                    "positive_replies": positive_replies,
                    "wins": wins,
                    "reply_rate_pct": round(replies / contacted * 100, 1),
                    "positive_reply_rate_pct": round(positive_replies / contacted * 100, 1),
                    "win_rate_pct": round(wins / contacted * 100, 1),
                }
            )

    observations.sort(
        key=lambda item: (
            item["reply_rate_pct"],
            item["positive_reply_rate_pct"],
            item["win_rate_pct"],
            item["contacted"],
        ),
        reverse=True,
    )
    has_directional_sample = bool(observations)
    summary = (
        "These are descriptive observations from 10+ distinct contacted businesses per segment, not proof of causation. "
        "Compare replies and wins before repeating a test; campaign settings are not changed automatically."
        if has_directional_sample
        else f"No segment has {minimum_sample_size} distinct real contacts yet. Keep collecting outcomes before changing targeting; campaign settings are not changed automatically."
    )
    return {
        "status": "directional" if has_directional_sample else "insufficient_data",
        "minimum_sample_size": minimum_sample_size,
        "unique_contacted": len(sent_channels_by_lead),
        "eligible_segment_count": len(observations),
        "summary": summary,
        "leaders": observations[:6],
    }
