"""Multi-stage, identity-driven website discovery & candidate ranking engine.

Core rule: A business must NEVER be labeled NO_WEBSITE_FOUND simply because one query
failed, a Search API quota was exhausted, or no search provider was configured.
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

from app.adapters.search_api import SearchAPIAdapter
from app.services.identity_verifier import (
    _distinctive_tokens,
    is_directory_or_booking_domain,
    is_regulatory_or_government_domain,
    verify_business_website_identity,
)
from app.services.normalization import (
    extract_root_domain,
    is_social_or_linkbio_domain,
    normalize_business_name,
    split_website_and_social,
)
from app.services.scanner import CORPORATE_CHAIN_DOMAINS, is_generic_facility_name
from app.services.web_enricher import infer_website_from_email, lookup_domain_clearbit

logger = logging.getLogger(__name__)

_SUFFIX_STRIP_RE = re.compile(
    r"\b(?:llc|l\.l\.c|inc|incorporated|ltd|limited|llp|pllc|plc|corp|corporation|"
    r"pty|co|company|group|holdings|fz-llc|fze|dmcc)\b\.?",
    re.IGNORECASE,
)

_LOCAL_WEBSITE_TERMS: dict[str, str] = {
    "FR": "site officiel",
    "BE": "site officiel",
    "ES": "sitio web oficial",
    "MX": "sitio web oficial",
    "CO": "sitio web oficial",
    "CL": "sitio web oficial",
    "AR": "sitio web oficial",
    "DE": "offizielle website",
    "AT": "offizielle website",
    "CH": "offizielle website",
    "IT": "sito ufficiale",
    "PT": "site oficial",
    "BR": "site oficial",
    "NL": "officiële website",
    "SA": "الموقع الرسمي",
    "EG": "الموقع الرسمي",
    "AE": "official website",
}


@dataclass
class CandidateEvaluation:
    """Ranked evaluation for one discovered candidate domain."""

    url: str
    root_domain: str
    source: str
    title: str = ""
    snippet: str = ""
    score: float = 0.0
    accepted: bool = False
    category: str = "official_candidate"  # official_candidate | directory | social | regulatory | chain | rejected
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DiscoveryReport:
    """Full explainable audit trail for a business website discovery run."""

    business_name: str
    city: str
    country_code: str
    accepted_url: str | None = None
    accepted_root: str | None = None
    discovery_source: str | None = None
    # WEBSITE_VERIFIED | WEBSITE_LIKELY | DIRECTORY_ONLY | SOCIAL_ONLY
    # | NO_WEBSITE_FOUND | DISCOVERY_INCONCLUSIVE | NEEDS_MANUAL_REVIEW
    existence_status: str = "DISCOVERY_INCONCLUSIVE"
    adequate_coverage: bool = False
    queries_performed: list[str] = field(default_factory=list)
    provider_statuses: dict[str, str] = field(default_factory=dict)
    candidates_examined: int = 0
    accepted_evidence: list[str] = field(default_factory=list)
    rejected_candidates: list[dict[str, Any]] = field(default_factory=list)
    social_url_found: str | None = None
    directory_urls_found: list[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def generate_discovery_queries(
    *,
    business_name: str,
    city: str = "",
    country_code: str = "",
    phone: str | None = None,
    address: str | None = None,
    niche_key: str = "",
    social_url: str | None = None,
    max_queries: int = 6,
) -> list[str]:
    """Generate diverse multi-signal search queries (deduplicated, ordered highest precision first)."""
    name = re.sub(r"\s+", " ", (business_name or "").strip())
    if not name:
        return []
    stripped_name = re.sub(r"\s+", " ", _SUFFIX_STRIP_RE.sub("", name)).strip(" ,-") or name
    city_clean = (city or "").strip()
    cc = (country_code or "").strip().upper()
    niche_term = (niche_key or "").replace("_", " ").strip()
    local_term = _LOCAL_WEBSITE_TERMS.get(cc, "official website")

    raw_queries: list[str] = [
        f'"{name}" {city_clean}'.strip(),
        f'"{stripped_name}" {city_clean} {local_term}'.strip(),
    ]
    if phone:
        clean_phone = re.sub(r"\s+", " ", phone.strip())
        if len(re.sub(r"\D", "", clean_phone)) >= 7:
            raw_queries.append(f'"{name}" "{clean_phone}"')
    if address:
        short_addr = address.split(",", 1)[0].strip()[:48]
        if len(short_addr) >= 5:
            raw_queries.append(f'"{stripped_name}" {short_addr} {city_clean}'.strip())
    if niche_term:
        raw_queries.append(f'"{stripped_name}" {niche_term} {city_clean}'.strip())
    if cc:
        raw_queries.append(f'"{stripped_name}" {cc} contact'.strip())
    if social_url:
        handle = social_url.rstrip("/").rsplit("/", 1)[-1]
        if handle and len(handle) >= 3:
            raw_queries.append(f'"{handle}" website {city_clean}'.strip())
    if stripped_name.lower() != name.lower():
        raw_queries.append(f"{stripped_name} {city_clean} website".strip())

    seen: set[str] = set()
    out: list[str] = []
    for q in raw_queries:
        norm_q = q.lower().strip()
        if norm_q and norm_q not in seen:
            seen.add(norm_q)
            out.append(q)
        if len(out) >= max_queries:
            break
    return out


def score_website_candidate(
    *,
    business_name: str,
    city: str,
    country_code: str,
    niche_key: str,
    phone: str | None,
    address: str | None,
    social_url: str | None,
    existing_email_domains: set[str],
    url: str,
    title: str = "",
    snippet: str = "",
    source: str = "search",
) -> CandidateEvaluation:
    """Explainably score a candidate domain without matching on one generic keyword."""
    site, root, found_social = split_website_and_social(url)
    raw_host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    effective_root = root or extract_root_domain(raw_host) or raw_host

    if not effective_root:
        return CandidateEvaluation(
            url=url,
            root_domain="",
            source=source,
            title=title,
            category="rejected",
            reasons=["Invalid URL or empty hostname."],
        )

    if is_regulatory_or_government_domain(effective_root):
        return CandidateEvaluation(
            url=url,
            root_domain=effective_root,
            source=source,
            title=title,
            category="regulatory",
            reasons=[f"Regulatory/government/reference domain ({effective_root}) rejected."],
        )

    if effective_root in CORPORATE_CHAIN_DOMAINS or any(
        effective_root.endswith(f".{d}") for d in CORPORATE_CHAIN_DOMAINS
    ):
        return CandidateEvaluation(
            url=url,
            root_domain=effective_root,
            source=source,
            title=title,
            category="chain",
            reasons=[f"Corporate chain/aggregator domain ({effective_root}) skipped."],
        )

    if is_directory_or_booking_domain(effective_root):
        return CandidateEvaluation(
            url=url,
            root_domain=effective_root,
            source=source,
            title=title,
            category="directory",
            reasons=[f"Directory or booking marketplace ({effective_root}) — NOT an official website."],
        )

    if found_social or is_social_or_linkbio_domain(effective_root, raw_host):
        return CandidateEvaluation(
            url=found_social or url,
            root_domain=effective_root,
            source=source,
            title=title,
            category="social",
            reasons=["Social media/link-in-bio profile — NOT a standalone official website."],
        )

    id_res = verify_business_website_identity(
        business_name=business_name,
        city=city,
        country_code=country_code,
        niche_key=niche_key,
        phone=phone,
        address=address,
        social_url=social_url,
        website_url=site or url,
        page_title=title,
        page_excerpt=snippet,
        email_domain=next(iter(existing_email_domains), None) if existing_email_domains else None,
    )

    reasons = list(id_res.evidence) + list(id_res.conflicts)
    score = id_res.confidence

    # Guard against matching a competitor using only one generic word (e.g. "Blue Valley" -> "bluestar.com")
    distinct = _distinctive_tokens(business_name, city)
    dom_label = re.sub(r"[^a-z0-9]", "", effective_root.split(".", 1)[0])
    hay_norm = normalize_business_name(f"{title} {snippet}")
    dom_distinct_hits = [t for t in distinct if len(t) >= 4 and t in dom_label]
    hay_distinct_hits = [t for t in distinct if t in hay_norm.split()]
    all_distinct_hits = set(dom_distinct_hits) | set(hay_distinct_hits)
    has_strong_corroboration = any(
        any(k in e.lower() for k in ("exact matching business phone", "physical street", "social profile", "exact business name"))
        for e in id_res.evidence
    ) or (effective_root in existing_email_domains)
    if source.startswith("search") and distinct and not all_distinct_hits:
        return CandidateEvaluation(
            url=site or url,
            root_domain=effective_root,
            source=source,
            title=title,
            snippet=snippet[:240],
            score=round(min(score, 0.2), 2),
            accepted=False,
            category="rejected",
            reasons=reasons + ["Rejected: no distinctive business name token matched domain, title, or snippet."],
        )
    if (
        source.startswith("search")
        and len(distinct) >= 2
        and len(all_distinct_hits) < 2
        and not has_strong_corroboration
    ):
        return CandidateEvaluation(
            url=site or url,
            root_domain=effective_root,
            source=source,
            title=title,
            snippet=snippet[:240],
            score=round(min(score, 0.35), 2),
            accepted=False,
            category="rejected",
            reasons=reasons
            + [
                f"Rejected: only matched {len(all_distinct_hits)}/{len(distinct)} distinctive brand tokens "
                f"({', '.join(sorted(all_distinct_hits))}) without phone/address/social confirmation."
            ],
        )

    # Extra boost when candidate matches known official email domain directly
    if effective_root in existing_email_domains:
        score = min(1.0, score + 0.25)
        reasons.append(f"Matches business's known custom email domain ({effective_root}).")

    # Source trust weights
    if source == "existing_listing":
        score = min(1.0, score + 0.15)
    elif source == "email_domain":
        score = min(1.0, score + 0.10)

    accepted = id_res.status != "IDENTITY_MISMATCH" and id_res.status != "REJECTED" and score >= 0.42
    return CandidateEvaluation(
        url=site or url,
        root_domain=effective_root,
        source=source,
        title=title[:160],
        snippet=snippet[:240],
        score=round(score, 2),
        accepted=accepted,
        category="official_candidate" if accepted else "rejected",
        reasons=reasons,
    )


async def run_multi_stage_website_discovery(
    *,
    business_name: str,
    city: str = "",
    country_code: str = "",
    niche_key: str = "",
    phone: str | None = None,
    address: str | None = None,
    existing_website_url: str | None = None,
    existing_social_url: str | None = None,
    existing_emails: list[str] | None = None,
    search_adapters: list[SearchAPIAdapter] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    max_queries: int = 4,
) -> DiscoveryReport:
    """Discover, deduplicate, and rank a business's official website with full audit trail."""
    report = DiscoveryReport(
        business_name=business_name,
        city=city,
        country_code=(country_code or "").upper(),
        social_url_found=existing_social_url,
    )

    if is_generic_facility_name(business_name):
        report.existence_status = "NEEDS_MANUAL_REVIEW"
        report.summary = "Generic/placeholder business name — skipped automatic website search."
        return report

    email_domains: set[str] = set()
    for em in existing_emails or []:
        _site, root = infer_website_from_email(em, country_code=country_code)
        if root:
            email_domains.add(root)

    candidates_by_root: dict[str, CandidateEvaluation] = {}
    any_social_seen = bool(existing_social_url)
    any_directory_seen = False

    def _record_candidate(ev: CandidateEvaluation) -> None:
        nonlocal any_social_seen, any_directory_seen
        if ev.category == "social":
            any_social_seen = True
            if not report.social_url_found:
                report.social_url_found = ev.url
            report.rejected_candidates.append(ev.to_dict())
            return
        if ev.category == "directory":
            any_directory_seen = True
            if ev.url not in report.directory_urls_found:
                report.directory_urls_found.append(ev.url)
            report.rejected_candidates.append(ev.to_dict())
            return
        if not ev.root_domain:
            report.rejected_candidates.append(ev.to_dict())
            return
        prev = candidates_by_root.get(ev.root_domain)
        if prev is None or ev.score > prev.score:
            candidates_by_root[ev.root_domain] = ev

    # Stage 1: Existing listed website URL (never throw away without verification!)
    if existing_website_url:
        _record_candidate(
            score_website_candidate(
                business_name=business_name,
                city=city,
                country_code=country_code,
                niche_key=niche_key,
                phone=phone,
                address=address,
                social_url=existing_social_url,
                existing_email_domains=email_domains,
                url=existing_website_url,
                source="existing_listing",
            )
        )

    # Stage 2: Custom non-free email domain inference
    for em in existing_emails or []:
        inferred_site, inferred_root = infer_website_from_email(em, country_code=country_code)
        if inferred_site and inferred_root:
            _record_candidate(
                score_website_candidate(
                    business_name=business_name,
                    city=city,
                    country_code=country_code,
                    niche_key=niche_key,
                    phone=phone,
                    address=address,
                    social_url=existing_social_url,
                    existing_email_domains=email_domains,
                    url=inferred_site,
                    title=business_name,
                    source="email_domain",
                )
            )

    # Stage 3: Multi-query search across configured provider(s)
    adapters = search_adapters if search_adapters is not None else [SearchAPIAdapter()]
    queries = generate_discovery_queries(
        business_name=business_name,
        city=city,
        country_code=country_code,
        phone=phone,
        address=address,
        niche_key=niche_key,
        social_url=existing_social_url,
        max_queries=max_queries,
    )
    successful_search_queries = 0
    for adapter in adapters:
        if not adapter.is_configured:
            report.provider_statuses[adapter.provider or "none"] = "disabled"
            continue
        for q in queries:
            report.queries_performed.append(q)
            items, status, detail = await adapter.search_with_status(q, count=8)
            report.provider_statuses[adapter.provider] = status
            if status in ("ok", "empty"):
                successful_search_queries += 1
                for item in items:
                    u = (item.get("url") or "").strip()
                    if not u:
                        continue
                    _record_candidate(
                        score_website_candidate(
                            business_name=business_name,
                            city=city,
                            country_code=country_code,
                            niche_key=niche_key,
                            phone=phone,
                            address=address,
                            social_url=existing_social_url,
                            existing_email_domains=email_domains,
                            url=u,
                            title=str(item.get("title") or ""),
                            snippet=str(item.get("snippet") or ""),
                            source=f"search_{adapter.provider}",
                        )
                    )
                # Stop querying early once we already have a strong verified match!
                best_now = max((c.score for c in candidates_by_root.values() if c.accepted), default=0.0)
                if best_now >= 0.78:
                    break
            elif status in ("quota_exhausted", "auth_error", "disabled"):
                logger.info(
                    "Search provider '%s' unavailable (%s: %s) during discovery for '%s'.",
                    adapter.provider,
                    status,
                    detail,
                    business_name,
                )
                break
            elif status in ("rate_limited", "timeout", "error"):
                logger.info(
                    "Search provider '%s' query failed (%s: %s) for '%s'.",
                    adapter.provider,
                    status,
                    detail,
                    business_name,
                )
                continue

    # Stage 4: Free Clearbit domain suggestion if still no strong candidate
    best_accepted_score = max((c.score for c in candidates_by_root.values() if c.accepted), default=0.0)
    if best_accepted_score < 0.7:
        cb_site, cb_root = await lookup_domain_clearbit(
            business_name, country_code=country_code, transport=transport
        )
        if cb_site and cb_root:
            _record_candidate(
                score_website_candidate(
                    business_name=business_name,
                    city=city,
                    country_code=country_code,
                    niche_key=niche_key,
                    phone=phone,
                    address=address,
                    social_url=existing_social_url,
                    existing_email_domains=email_domains,
                    url=cb_site,
                    title=business_name,
                    source="clearbit",
                )
            )

    all_cands = sorted(candidates_by_root.values(), key=lambda c: c.score, reverse=True)
    report.candidates_examined = len(all_cands) + len(report.rejected_candidates)
    # Require >= 2 independent successful discovery queries before claiming NO_WEBSITE_FOUND
    report.adequate_coverage = successful_search_queries >= 2 or (
        bool(email_domains) and successful_search_queries >= 1
    )

    accepted_cands = [c for c in all_cands if c.accepted]
    rejected_official = [c.to_dict() for c in all_cands if not c.accepted]
    report.rejected_candidates.extend(rejected_official)

    if accepted_cands:
        top = accepted_cands[0]
        report.accepted_url = top.url
        report.accepted_root = top.root_domain
        report.discovery_source = top.source
        report.accepted_evidence = top.reasons
        report.existence_status = "WEBSITE_VERIFIED" if top.score >= 0.72 else "WEBSITE_LIKELY"
        report.summary = (
            f"Found {report.existence_status} candidate '{top.root_domain}' via {top.source} "
            f"(score={top.score})."
        )
        return report

    # Honest no-website classification: ONLY when adequate search coverage actually ran!
    if report.adequate_coverage:
        if any_social_seen and not any_directory_seen:
            report.existence_status = "SOCIAL_ONLY"
            report.summary = "Adequate search ran with zero standalone official websites; only social profiles found."
        elif any_directory_seen and not any_social_seen:
            report.existence_status = "DIRECTORY_ONLY"
            report.summary = "Adequate search ran with zero standalone official websites; only directory/marketplace listings found."
        else:
            report.existence_status = "NO_WEBSITE_FOUND"
            report.summary = "Adequate multi-query discovery found no credible standalone official website."
    else:
        if any_social_seen:
            report.existence_status = "DISCOVERY_INCONCLUSIVE"
            report.summary = (
                "Search providers unavailable or quota-exhausted — social profile found, "
                "cannot confirm absence of standalone website."
            )
        else:
            report.existence_status = "DISCOVERY_INCONCLUSIVE"
            report.summary = (
                "Search providers unavailable, disabled, or quota-exhausted — "
                "refusing to falsely mark NO_WEBSITE_FOUND."
            )
    return report
