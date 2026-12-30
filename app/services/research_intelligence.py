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
    "fr": ("accueil", "services", "rendez-vous", "contactez", "notre", "nous", "avec", "pour", "dans", "cabinet"),
    "es": ("inicio", "servicios", "contacto", "nosotros", "cita", "para", "nuestros", "clínica", "reservar"),
    "de": ("startseite", "leistungen", "kontakt", "über uns", "termin", "impressum", "datenschutz", "unsere", "praxis"),
    "it": ("contatti", "servizi", "prenota", "siamo", "nostri", "studio", "informazioni", "appuntamento"),
    "pt": ("início", "serviços", "contato", "agendar", "nosso", "nossa", "sobre", "atendimento"),
    "nl": ("diensten", "contact", "over ons", "afspraak", "onze", "welkom", "meer informatie"),
    "tr": ("iletişim", "hizmetler", "randevu", "hakkımızda", "merhaba", "klinik"),
    "pl": ("kontakt", "usługi", "umów", "wizytę", "nasz", "gabinet"),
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


def detect_communication_language(
    *,
    country_code: str = "",
    html_lang: str | None = None,
    page_text: str = "",
    manual_override: str | None = None,
) -> dict[str, Any]:
    """Determine appropriate outreach language from manual override, HTML lang, actual content, or country."""
    if manual_override and manual_override.strip():
        code = manual_override.strip().lower()[:5]
        return {
            "code": code,
            "name": _LANGUAGE_NAMES.get(code, code.upper()),
            "source": "manual_override",
            "confidence": 1.0,
        }

    text = (page_text or "")[:3000]
    if text:
        arabic_chars = len(_ARABIC_CHAR_RE.findall(text))
        if arabic_chars >= 25:
            return {"code": "ar", "name": "Arabic", "source": "website_script", "confidence": 0.92}
        if len(_JAPANESE_CHAR_RE.findall(text)) >= 15:
            return {"code": "ja", "name": "Japanese", "source": "website_script", "confidence": 0.92}
        if len(_KOREAN_CHAR_RE.findall(text)) >= 15:
            return {"code": "ko", "name": "Korean", "source": "website_script", "confidence": 0.92}
        if len(_CJK_CHAR_RE.findall(text)) >= 20:
            return {"code": "zh", "name": "Chinese", "source": "website_script", "confidence": 0.90}

    if html_lang:
        code = re.split(r"[-_]", html_lang.strip().lower(), maxsplit=1)[0]
        if code in _LANGUAGE_NAMES:
            return {
                "code": code,
                "name": _LANGUAGE_NAMES[code],
                "source": "html_lang",
                "confidence": 0.9,
            }

    if text:
        low_words = set(re.findall(r"[a-zà-ÿ]+", text.lower()))
        best_code, best_hits = "", 0
        for code, markers in _STOPWORD_MARKERS.items():
            hits = sum(1 for m in markers if m in low_words or (" " in m and m in text.lower()))
            if hits > best_hits:
                best_code, best_hits = code, hits
        if best_hits >= 3:
            return {
                "code": best_code,
                "name": _LANGUAGE_NAMES.get(best_code, best_code.upper()),
                "source": "website_content",
                "confidence": 0.78,
            }

    cc = (country_code or "").strip().upper()
    code, name = COUNTRY_DEFAULT_LANGUAGE.get(cc, ("en", "English"))
    return {
        "code": code,
        "name": name,
        "source": "country_default",
        "confidence": 0.55,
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
