"""Structured business research intelligence: JSON-LD extraction, opportunity analysis & language detection."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from bs4 import BeautifulSoup

# Default primary country language (used ONLY as a fallback when no website/social language signal exists).
COUNTRY_DEFAULT_LANGUAGE: dict[str, tuple[str, str]] = {
    "US": ("en", "English"),
    "GB": ("en", "English"),
    "CA": ("en", "English"),
    "AU": ("en", "English"),
    "NZ": ("en", "English"),
    "IE": ("en", "English"),
    "SG": ("en", "English"),
    "MY": ("en", "English"),  # Kuala Lumpur businesses commonly use English, Malay, or Chinese
    "CN": ("zh", "Chinese"),
    "TW": ("zh", "Chinese"),
    "HK": ("en", "English"),
    "NG": ("en", "English"),
    "GH": ("en", "English"),
    "KE": ("en", "English"),
    "ZA": ("en", "English"),
    "IN": ("en", "English"),
    "PH": ("en", "English"),
    "AE": ("en", "English"),  # Business/clinic communication in UAE is commonly English or Arabic
    "QA": ("en", "English"),
    "FR": ("fr", "French"),
    "BE": ("fr", "French"),
    "ES": ("es", "Spanish"),
    "MX": ("es", "Spanish"),
    "CO": ("es", "Spanish"),
    "CL": ("es", "Spanish"),
    "AR": ("es", "Spanish"),
    "DE": ("de", "German"),
    "AT": ("de", "German"),
    "CH": ("de", "German"),
    "IT": ("it", "Italian"),
    "PT": ("pt", "Portuguese"),
    "BR": ("pt", "Portuguese"),
    "NL": ("nl", "Dutch"),
    "SA": ("ar", "Arabic"),
    "EG": ("ar", "Arabic"),
    "MA": ("fr", "French"),
    "SE": ("sv", "Swedish"),
    "NO": ("no", "Norwegian"),
    "DK": ("da", "Danish"),
    "FI": ("fi", "Finnish"),
    "PL": ("pl", "Polish"),
    "TR": ("tr", "Turkish"),
    "JP": ("ja", "Japanese"),
    "KR": ("ko", "Korean"),
    "ZH": ("zh", "Chinese"),
    "MS": ("ms", "Malay"),
}

_LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "fr": "French",
    "es": "Spanish",
    "de": "German",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "ar": "Arabic",
    "ms": "Malay",
    "sv": "Swedish",
    "no": "Norwegian",
    "da": "Danish",
    "fi": "Finnish",
    "pl": "Polish",
    "tr": "Turkish",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
}

_STOPWORD_MARKERS: dict[str, tuple[str, ...]] = {
    "en": ("the", "and", "our", "your", "services", "about", "contact", "book", "welcome", "appointment", "hours"),
    "fr": ("accueil", "services", "rendez-vous", "contactez", "notre", "nous", "avec", "pour", "dans", "cabinet", "bienvenue", "tarifs", "coiffure", "salon", "equipe", "équipe"),
    "es": ("inicio", "servicios", "contacto", "nosotros", "cita", "para", "nuestros", "clínica", "reservar", "bienvenidos", "precios", "tratamientos"),
    "de": ("startseite", "leistungen", "kontakt", "über uns", "termin", "impressum", "datenschutz", "unsere", "praxis", "willkommen", "behandlung", "sprechstunde"),
    "it": ("contatti", "servizi", "prenota", "siamo", "nostri", "studio", "informazioni", "appuntamento", "benvenuti", "chi siamo"),
    "pt": ("início", "serviços", "contato", "agendar", "nosso", "nossa", "sobre", "atendimento", "bem-vindo", "preços"),
    "nl": ("diensten", "contact", "over ons", "afspraak", "onze", "welkom", "meer informatie", "behandelingen", "tarieven"),
    "ms": ("hubungi", "perkhidmatan", "kami", "tempahan", "tentang", "selamat datang", "rawatan", "kedai", "harga"),
    "tr": ("iletişim", "hizmetler", "randevu", "hakkımızda", "merhaba", "klinik", "tedavi"),
    "pl": ("kontakt", "usługi", "umów", "wizytę", "nasz", "gabinet", "cennik"),
}

_CITY_LANGUAGE_HINTS: dict[str, tuple[str, str]] = {
    "montreal": ("fr", "Montreal audience is predominantly French-speaking"),
    "montréal": ("fr", "Montreal audience is predominantly French-speaking"),
    "quebec": ("fr", "Quebec City audience is predominantly French-speaking"),
    "québec": ("fr", "Quebec City audience is predominantly French-speaking"),
    "geneva": ("fr", "Geneva business audience commonly communicates in French"),
    "lausanne": ("fr", "Lausanne business audience commonly communicates in French"),
    "zurich": ("de", "Zurich business audience commonly communicates in German"),
    "zürich": ("de", "Zurich business audience commonly communicates in German"),
    "antwerp": ("nl", "Antwerp audience is predominantly Dutch-speaking"),
    "ghent": ("nl", "Ghent audience is predominantly Dutch-speaking"),
    "brussels": ("fr", "Brussels business audience commonly uses French or Dutch; defaulting to dominant French"),
    "paris": ("fr", "Paris local business audience communicates primarily in French"),
    "lyon": ("fr", "Lyon local business audience communicates primarily in French"),
    "berlin": ("de", "Berlin local business audience communicates primarily in German"),
    "munich": ("de", "Munich local business audience communicates primarily in German"),
    "hamburg": ("de", "Hamburg local business audience communicates primarily in German"),
    "madrid": ("es", "Madrid local business audience communicates primarily in Spanish"),
    "barcelona": ("es", "Barcelona local business audience communicates primarily in Spanish"),
    "amsterdam": ("nl", "Amsterdam local business audience communicates in Dutch"),
    "rotterdam": ("nl", "Rotterdam local business audience communicates in Dutch"),
    "milan": ("it", "Milan local business audience communicates primarily in Italian"),
    "rome": ("it", "Rome local business audience communicates primarily in Italian"),
    "lisbon": ("pt", "Lisbon local business audience communicates primarily in Portuguese"),
    "doha": ("en", "Doha businesses serve international & Arabic audiences; English is the safest business fallback without website script evidence"),
    "dubai": ("en", "Dubai businesses serve international & Arabic audiences; English is the safest business fallback without website script evidence"),
    "abu dhabi": ("en", "Abu Dhabi businesses commonly communicate in English or Arabic; English is the safest fallback without script evidence"),
    "kuala lumpur": ("en", "Kuala Lumpur businesses commonly use English, Malay, or Chinese; English is the widest fallback without website text"),
}

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_JAPANESE_CHAR_RE = re.compile(r"[\u3040-\u30FF]")
_KOREAN_CHAR_RE = re.compile(r"[\uAC00-\uD7AF]")
_CJK_CHAR_RE = re.compile(r"[\u4E00-\u9FFF]")

_SERVICE_HEADING_RE = re.compile(
    r"\b(services?|treatments?|procedures?|solutions?|specialties?|practice areas?|"
    r"pricing|packages?|menu|book(?:ing)?|appointments?|consultation|about|contact|"
    r"leistungen|servicios|servizi|serviços|soins|behandlungen)\b",
    re.IGNORECASE,
)

_ENTERPRISE_TEXT_RE = re.compile(
    r"\b(investor relations|franchise opportunities|global headquarters|"
    r"nyse:|nasdaq:|publicly traded|50\+\s+locations|100\+\s+locations|"
    r"multinational|fortune 500|press room|subsidiaries)\b",
    re.IGNORECASE,
)


@dataclass
class StructuredSiteEvidence:
    """Factual structured signals extracted from HTML & JSON-LD (never fabricated)."""

    html_lang: str | None = None
    canonical_url: str | None = None
    page_title: str = ""
    meta_description: str = ""
    jsonld_names: list[str] = field(default_factory=list)
    jsonld_phones: list[str] = field(default_factory=list)
    jsonld_addresses: list[str] = field(default_factory=list)
    jsonld_same_as: list[str] = field(default_factory=list)
    services_found: list[str] = field(default_factory=list)
    has_pricing_page: bool = False
    has_location_info: bool = False
    has_faq: bool = False
    has_team_page: bool = False
    has_testimonials_or_trust: bool = False
    is_js_app_shell: bool = False
    is_enterprise_signal: bool = False
    internal_candidate_links: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _walk_jsonld(node: Any, out: StructuredSiteEvidence) -> None:
    if isinstance(node, list):
        for item in node:
            _walk_jsonld(item, out)
        return
    if not isinstance(node, dict):
        return
    name = node.get("name")
    if isinstance(name, str) and name.strip() and name.strip() not in out.jsonld_names:
        out.jsonld_names.append(name.strip()[:160])
    phone = node.get("telephone")
    if isinstance(phone, str) and phone.strip() and phone.strip() not in out.jsonld_phones:
        out.jsonld_phones.append(phone.strip()[:64])
    same_as = node.get("sameAs")
    if isinstance(same_as, str) and same_as.startswith("http"):
        if same_as not in out.jsonld_same_as:
            out.jsonld_same_as.append(same_as)
    elif isinstance(same_as, list):
        for s in same_as:
            if isinstance(s, str) and s.startswith("http") and s not in out.jsonld_same_as:
                out.jsonld_same_as.append(s)
    addr = node.get("address")
    if isinstance(addr, dict):
        parts = [
            str(addr.get(k) or "").strip()
            for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry")
        ]
        joined = ", ".join(p for p in parts if p)
        if joined and joined not in out.jsonld_addresses:
            out.jsonld_addresses.append(joined[:240])
            out.has_location_info = True
    elif isinstance(addr, str) and addr.strip():
        if addr.strip() not in out.jsonld_addresses:
            out.jsonld_addresses.append(addr.strip()[:240])
            out.has_location_info = True
    if "@graph" in node:
        _walk_jsonld(node["@graph"], out)
    for key in ("mainEntity", "department", "parentOrganization", "subOrganization"):
        if key in node:
            _walk_jsonld(node[key], out)


def extract_structured_business_evidence(
    html: str | None,
    *,
    base_url: str = "",
) -> StructuredSiteEvidence:
    """Parse JSON-LD, meta tags, language, service headings, trust signals, and JS-shell markers."""
    from urllib.parse import urljoin, urlparse

    ev = StructuredSiteEvidence()
    if not html:
        return ev

    soup = BeautifulSoup(html, "html.parser")
    html_tag = soup.find("html")
    if html_tag and html_tag.get("lang"):
        raw_lang = str(html_tag.get("lang")).strip().lower()
        code = re.split(r"[-_]", raw_lang, maxsplit=1)[0]
        if 2 <= len(code) <= 3:
            ev.html_lang = code

    canon = soup.find("link", attrs={"rel": lambda r: r and "canonical" in (r if isinstance(r, list) else [r])})
    if canon and canon.get("href"):
        ev.canonical_url = str(canon.get("href")).strip()[:400]

    if soup.title and soup.title.string:
        ev.page_title = re.sub(r"\s+", " ", soup.title.string).strip()[:240]

    meta_desc = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    if meta_desc and meta_desc.get("content"):
        ev.meta_description = re.sub(r"\s+", " ", str(meta_desc["content"])).strip()[:320]

    for script in soup.find_all("script", attrs={"type": re.compile(r"application/ld\+json", re.I)}):
        raw_json = (script.string or script.get_text() or "").strip()
        if not raw_json:
            continue
        try:
            _walk_jsonld(json.loads(raw_json), ev)
        except Exception:
            continue

    # Detect SPA / JS-rendered empty shells so we don't mistakenly call them "basic" or "empty"
    body_text = soup.body.get_text(" ", strip=True) if soup.body else ""
    low_html = html.lower()
    if len(body_text) < 180 and (
        'id="root"' in low_html
        or 'id="__next"' in low_html
        or 'id="app"' in low_html
        or "__nuxt" in low_html
        or "enable javascript" in body_text.lower()
    ):
        ev.is_js_app_shell = True

    if _ENTERPRISE_TEXT_RE.search(body_text[:4000]):
        ev.is_enterprise_signal = True

    if re.search(r"\b(reviews?|testimonials?|what our (?:clients|patients) say|rated \d\.\d|google reviews)\b", body_text, re.I):
        ev.has_testimonials_or_trust = True

    # Collect concise service/topic headings
    for h in soup.find_all(["h1", "h2", "h3"]):
        txt = re.sub(r"\s+", " ", h.get_text(" ", strip=True)).strip()
        if 3 <= len(txt) <= 72 and _SERVICE_HEADING_RE.search(txt):
            if txt not in ev.services_found:
                ev.services_found.append(txt)
        if len(ev.services_found) >= 8:
            break

    # Collect up to 5 high-value same-domain internal links (Contact, About, Services, Pricing, Team, FAQ)
    base_host = (urlparse(base_url).hostname or "").lower().removeprefix("www.") if base_url else ""
    priority_hints = ("contact", "kontakt", "contacto", "about", "services", "treatment", "pricing", "book", "team", "doctor", "location", "faq")
    seen_links: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        link_txt = (a.get_text(" ", strip=True) or "").lower()
        abs_url = urljoin(base_url, href) if base_url else href
        parsed = urlparse(abs_url)
        if parsed.scheme not in ("http", "https"):
            continue
        host = (parsed.hostname or "").lower().removeprefix("www.")
        if base_host and host != base_host and not host.endswith(f".{base_host}"):
            continue
        path_low = (parsed.path or "").lower()
        if any(k in path_low or k in link_txt for k in ("pricing", "price", "fees", "packages")):
            ev.has_pricing_page = True
        if any(k in path_low or k in link_txt for k in ("faq", "frequently asked")):
            ev.has_faq = True
        if any(k in path_low or k in link_txt for k in ("team", "doctor", "specialist", "staff", "attorney")):
            ev.has_team_page = True
        if any(k in path_low or k in link_txt for k in ("location", "directions", "find us", "branches")):
            ev.has_location_info = True
        clean_abs = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        if (
            clean_abs not in seen_links
            and any(h in path_low or h in link_txt for h in priority_hints)
            and path_low not in ("", "/")
            and not any(path_low.endswith(ext) for ext in (".pdf", ".jpg", ".png", ".svg", ".zip"))
        ):
            seen_links.add(clean_abs)
            ev.internal_candidate_links.append(clean_abs)
        if len(ev.internal_candidate_links) >= 5:
            break

    return ev


def _detect_script_language(text: str, min_ratio_hits: int = 12) -> tuple[str, int] | None:
    if not text:
        return None
    ar_n = len(_ARABIC_CHAR_RE.findall(text))
    ja_n = len(_JAPANESE_CHAR_RE.findall(text))
    ko_n = len(_KOREAN_CHAR_RE.findall(text))
    zh_n = len(_CJK_CHAR_RE.findall(text))
    candidates = [
        ("ar", ar_n),
        ("ja", ja_n),
        ("ko", ko_n),
        ("zh", zh_n),
    ]
    candidates.sort(key=lambda x: x[1], reverse=True)
    top_code, top_n = candidates[0]
    if top_n >= min_ratio_hits:
        return top_code, top_n
    return None


def _detect_stopword_language(text: str, *, min_hits: int = 2) -> tuple[str, int] | None:
    if not text:
        return None
    low = text.lower()
    low_words = set(re.findall(r"[a-zà-ÿœçß]+", low))
    scores: list[tuple[str, int]] = []
    for code, markers in _STOPWORD_MARKERS.items():
        hits = sum(1 for m in markers if (m in low if " " in m else m in low_words))
        if hits > 0:
            scores.append((code, hits))
    if not scores:
        return None
    scores.sort(key=lambda x: x[1], reverse=True)
    top_code, top_hits = scores[0]
    # Give slight tie-break away from 'en' only if another language ties strongly (e.g. 'services', 'contact' are shared FR/EN words)
    if len(scores) >= 2 and scores[0][0] == "en" and scores[1][1] >= scores[0][1] - 1 and scores[1][1] >= 2:
        top_code, top_hits = scores[1]
    if top_hits >= min_hits:
        return top_code, top_hits
    return None


def detect_communication_language(
    *,
    country_code: str = "",
    city: str = "",
    html_lang: str | None = None,
    page_text: str = "",
    social_text: str = "",
    listing_text: str = "",
    manual_override: str | None = None,
) -> dict[str, Any]:
    """Automatically determine best outreach language using strict 5-tier signal priority.

    Priority:
      1. Official website language & content (HTML lang + visible body script/keywords)
      2. Official social profile descriptions
      3. Google Business Profile / directory listings / business name & services
      4. Target customer audience language for the city
      5. Country official/common language (supporting fallback only — never blind country-only rule)
    """
    if manual_override and manual_override.strip():
        code = re.split(r"[-_]", manual_override.strip().lower(), maxsplit=1)[0]
        if code in _LANGUAGE_NAMES:
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "manual_override",
                "confidence": 1.0,
                "confidence_score": 100,
                "detection_reason": f"Explicit language override ({_LANGUAGE_NAMES[code]})",
            }

    # --- Tier 1: Official Website Content & HTML Lang ---
    web_txt = (page_text or "")[:3500]
    if web_txt:
        script_hit = _detect_script_language(web_txt, min_ratio_hits=15)
        if script_hit:
            code, hits = script_hit
            score = min(98, 86 + min(12, hits // 8))
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "website_script",
                "confidence": round(score / 100.0, 2),
                "confidence_score": score,
                "detection_reason": f"Official website content is predominantly written in {_LANGUAGE_NAMES[code]} script",
            }

    html_code = ""
    if html_lang:
        cand = re.split(r"[-_]", html_lang.strip().lower(), maxsplit=1)[0]
        if cand in _LANGUAGE_NAMES:
            html_code = cand

    web_kw = _detect_stopword_language(web_txt, min_hits=2) if web_txt else None
    if html_code and web_kw:
        kw_code, kw_hits = web_kw
        if kw_code == html_code:
            score = min(98, 90 + min(8, kw_hits))
            return {
                "code": html_code,
                "name": _LANGUAGE_NAMES[html_code],
                "source": "website_html_and_content",
                "confidence": round(score / 100.0, 2),
                "confidence_score": score,
                "detection_reason": f"Website HTML lang='{html_code}' and visible copy both use {_LANGUAGE_NAMES[html_code]}",
            }
        # Dominant visible copy wins over stale CMS html lang (common in bilingual sites)
        if kw_hits >= 3:
            score = min(91, 78 + kw_hits * 2)
            return {
                "code": kw_code,
                "name": _LANGUAGE_NAMES[kw_code],
                "source": "website_content",
                "confidence": round(score / 100.0, 2),
                "confidence_score": score,
                "detection_reason": f"Dominant customer-facing website copy is {_LANGUAGE_NAMES[kw_code]} (overriding HTML lang='{html_code}')",
            }

    if html_code:
        return {
            "code": html_code,
            "name": _LANGUAGE_NAMES[html_code],
            "source": "html_lang",
            "confidence": 0.88,
            "confidence_score": 88,
            "detection_reason": f"Official website declares HTML lang='{html_code}'",
        }

    if web_kw:
        kw_code, kw_hits = web_kw
        score = min(90, 74 + kw_hits * 3)
        return {
            "code": kw_code,
            "name": _LANGUAGE_NAMES[kw_code],
            "source": "website_content",
            "confidence": round(score / 100.0, 2),
            "confidence_score": score,
            "detection_reason": f"Official website text uses {_LANGUAGE_NAMES[kw_code]} customer-facing wording",
        }

    # --- Tier 2: Social Media Profile & Bio Descriptions ---
    soc_txt = (social_text or "")[:1500]
    if soc_txt:
        soc_script = _detect_script_language(soc_txt, min_ratio_hits=8)
        if soc_script:
            code, _ = soc_script
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "social_profile",
                "confidence": 0.84,
                "confidence_score": 84,
                "detection_reason": f"Official social profile description uses {_LANGUAGE_NAMES[code]} script",
            }
        soc_kw = _detect_stopword_language(soc_txt, min_hits=2)
        if soc_kw:
            code, _ = soc_kw
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "social_profile",
                "confidence": 0.80,
                "confidence_score": 80,
                "detection_reason": f"Official social profile copy is written in {_LANGUAGE_NAMES[code]}",
            }

    # --- Tier 3: Google Business Profile / Directory Listing / Business Name ---
    lst_txt = (listing_text or "")[:1500]
    if lst_txt:
        lst_script = _detect_script_language(lst_txt, min_ratio_hits=4)
        if lst_script:
            code, _ = lst_script
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "business_listing",
                "confidence": 0.78,
                "confidence_score": 78,
                "detection_reason": f"Business profile / listing name uses {_LANGUAGE_NAMES[code]} script",
            }
        lst_kw = _detect_stopword_language(lst_txt, min_hits=2)
        if lst_kw:
            code, _ = lst_kw
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "business_listing",
                "confidence": 0.74,
                "confidence_score": 74,
                "detection_reason": f"Business profile / directory description uses {_LANGUAGE_NAMES[code]}",
            }

    # --- Tier 4: Target Customer Audience in the City ---
    city_low = (city or "").strip().lower()
    if city_low in _CITY_LANGUAGE_HINTS:
        code, reason = _CITY_LANGUAGE_HINTS[city_low]
        return {
            "code": code,
            "name": _LANGUAGE_NAMES[code],
            "source": "city_audience",
            "confidence": 0.66,
            "confidence_score": 66,
            "detection_reason": reason,
        }

    # --- Tier 5: Country Supporting Context Fallback ---
    cc = (country_code or "").strip().upper()
    code, name = COUNTRY_DEFAULT_LANGUAGE.get(cc, ("en", "English"))
    reason = (
        f"No website/social language signal yet; using {name} as the widely understood business fallback for {cc or 'this location'}"
    )
    return {
        "code": code,
        "name": name,
        "source": "country_default",
        "confidence": 0.55,
        "confidence_score": 55,
        "detection_reason": reason,
    }


def classify_website_opportunity(
    *,
    existence_status: str,
    availability_status: str,
    is_corporate_chain: bool = False,
    is_enterprise_signal: bool = False,
    is_js_app_shell: bool = False,
    has_https: bool = False,
    ssl_valid: bool | None = None,
    has_mobile_viewport: bool | None = None,
    mobile_pagespeed_score: int | None = None,
    has_contact_form: bool | None = None,
    has_booking_cta: bool | None = None,
    copyright_year: int | None = None,
    has_title: bool | None = None,
    has_meta_description: bool | None = None,
    has_h1: bool | None = None,
    detected_tech: str | None = None,
    services_count: int = 0,
    has_testimonials: bool = False,
    has_team_page: bool = False,
    has_faq: bool = False,
    current_year: int = 2026,
) -> tuple[str, list[str], str]:
    """Return (opportunity_type, specific_opportunities, recommendation['CONTACT'|'SKIP'|'REVIEW']).

    Never manufactures flaws on well-built websites or inconclusive checks.
    """
    if is_corporate_chain or is_enterprise_signal:
        return (
            "ENTERPRISE_OR_CHAIN",
            ["Enterprise or multi-location chain — outside ideal independent SMB scope."],
            "SKIP",
        )

    if existence_status == "DISCOVERY_INCONCLUSIVE" or existence_status == "NEEDS_MANUAL_REVIEW":
        return (
            "INSUFFICIENT_EVIDENCE",
            ["Website discovery could not finish conclusively — review manually before outreach."],
            "REVIEW",
        )

    if existence_status in ("NO_WEBSITE_FOUND", "SOCIAL_ONLY", "DIRECTORY_ONLY"):
        return (
            "NO_WEBSITE",
            ["No verified standalone official website found after discovery."],
            "CONTACT",
        )

    if availability_status in ("TEMPORARILY_UNAVAILABLE", "BLOCKED_BY_HOST", "UNKNOWN"):
        return (
            "INSUFFICIENT_EVIDENCE",
            ["Official website exists, but automated check could not inspect its full contents."],
            "REVIEW",
        )

    if is_js_app_shell:
        return (
            "INSUFFICIENT_EVIDENCE",
            ["Site appears to be a JavaScript-rendered app shell; static HTML alone is insufficient to judge quality."],
            "REVIEW",
        )

    if availability_status in ("DNS_ERROR", "SSL_ERROR", "HTTP_ERROR"):
        label = {
            "DNS_ERROR": "Official domain is failing DNS resolution.",
            "SSL_ERROR": "Official website has an SSL/TLS certificate issue.",
            "HTTP_ERROR": "Official website returned a server/client error.",
        }[availability_status]
        return ("WEBSITE_WITH_OPPORTUNITIES", [label], "CONTACT")

    opps: list[str] = []
    if not has_https or ssl_valid is False:
        opps.append("Loads over insecure HTTP rather than HTTPS.")
    if has_mobile_viewport is False:
        opps.append("Missing mobile viewport tag for responsive phone layouts.")
    if mobile_pagespeed_score is not None and mobile_pagespeed_score < 60:
        opps.append(f"Slow mobile PageSpeed score ({mobile_pagespeed_score}/100).")
    if copyright_year is not None and current_year - copyright_year >= 3:
        opps.append(f"Outdated footer copyright year ({copyright_year}).")
    if has_contact_form is False and has_booking_cta is False:
        opps.append("No clear booking link or contact form detected on inspected pages.")
    missing_seo = sum(1 for x in (has_title, has_meta_description, has_h1) if x is False)
    if missing_seo >= 2:
        opps.append("Multiple SEO basics missing (title, meta description, or H1).")
    if detected_tech in ("GoDaddy Website Builder", "Weebly", "Jimdo"):
        opps.append(f"Built on basic legacy site builder ({detected_tech}).")

    if len(opps) >= 2 and (has_mobile_viewport is False or detected_tech in ("GoDaddy Website Builder", "Weebly", "Jimdo")):
        return ("BASIC_WEBSITE", opps, "CONTACT")
    if opps:
        return ("WEBSITE_WITH_OPPORTUNITIES", opps, "CONTACT")

    # Zero concrete defects on an online verified site -> honest WELL_BUILT_WEBSITE -> SKIP!
    strength_notes: list[str] = ["Verified modern HTTPS website with no obvious technical defects."]
    if has_booking_cta or has_contact_form:
        strength_notes.append("Includes working booking or contact CTA.")
    if services_count > 0 or has_team_page or has_faq or has_testimonials:
        strength_notes.append("Well-structured content (services, trust signals, or info pages present).")
    return ("WELL_BUILT_WEBSITE", strength_notes, "SKIP")
