"""Phase 5: Structured AI Reliability, Strict Pydantic Validation, Hallucination Guard & Telemetry.

Design constraints:
  - Zero extra external infrastructure (lightweight thread-safe in-process ring buffer + counters).
  - Privacy-safe: NEVER stores raw prompts, emails, phone numbers, or customer PII in telemetry.
  - Strict validation: rejects malformed JSON, missing required fields, invalid enums, and unsupported claims.
"""

from __future__ import annotations

import re
import threading
import time
from collections import defaultdict, deque
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# 1. Strict Pydantic v2 Schemas
# ---------------------------------------------------------------------------


class DraftEmailSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    step: Literal[1, 2, 3]
    subject: str = Field(min_length=2, max_length=220)
    body: str = Field(min_length=15, max_length=3500)


class OutreachSequenceResponseSchema(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    business_understanding: str = Field(min_length=5, max_length=500)
    research_findings: str = Field(min_length=5, max_length=600)
    opportunity: str = Field(min_length=5, max_length=500)
    recommendation: Literal["CONTACT", "SKIP"]
    recommendation_reason: str = Field(min_length=3, max_length=400)
    emails: list[DraftEmailSchema] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def _validate_steps(self) -> "OutreachSequenceResponseSchema":
        steps = sorted(e.step for e in self.emails)
        if steps != [1, 2, 3]:
            raise ValueError(f"Expected email steps [1, 2, 3], got {steps}.")
        return self


class DossierEnrichmentSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    what_they_do_summary: str = Field(min_length=5, max_length=360)
    target_customers_refined: str = Field(min_length=3, max_length=240)
    why_service_is_relevant: str = Field(min_length=8, max_length=420)
    additional_uncertainty: str | None = Field(default=None, max_length=260)

    @field_validator("additional_uncertainty", mode="before")
    @classmethod
    def _blank_to_none(cls, val: Any) -> Any:
        if isinstance(val, str) and not val.strip():
            return None
        return val


# ---------------------------------------------------------------------------
# 2. Gemini REST responseSchema Definitions
# ---------------------------------------------------------------------------

OUTREACH_GEMINI_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": [
        "business_understanding",
        "research_findings",
        "opportunity",
        "recommendation",
        "recommendation_reason",
        "emails",
    ],
    "properties": {
        "business_understanding": {"type": "STRING"},
        "research_findings": {"type": "STRING"},
        "opportunity": {"type": "STRING"},
        "recommendation": {"type": "STRING", "enum": ["CONTACT", "SKIP"]},
        "recommendation_reason": {"type": "STRING"},
        "emails": {
            "type": "ARRAY",
            "minItems": 3,
            "maxItems": 3,
            "items": {
                "type": "OBJECT",
                "required": ["step", "subject", "body"],
                "properties": {
                    "step": {"type": "INTEGER"},
                    "subject": {"type": "STRING"},
                    "body": {"type": "STRING"},
                },
            },
        },
    },
}

DOSSIER_GEMINI_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "required": [
        "what_they_do_summary",
        "target_customers_refined",
        "why_service_is_relevant",
    ],
    "properties": {
        "what_they_do_summary": {"type": "STRING"},
        "target_customers_refined": {"type": "STRING"},
        "why_service_is_relevant": {"type": "STRING"},
        "additional_uncertainty": {"type": "STRING", "nullable": True},
    },
}


# ---------------------------------------------------------------------------
# 3. Hallucination & Unsupported Claim Validator
# ---------------------------------------------------------------------------

_UNSUPPORTED_CLAIM_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\b#1 on google\b", "Guaranteed #1 Google ranking claim"),
    (r"\bguaranteed\s+(?:sales|revenue|leads|clients|bookings|rankings?|\d+%)\b", "Guaranteed commercial result claim"),
    (r"\b\d+x\s+(?:more|your)\s+(?:sales|revenue|bookings|clients|leads)\b", "Fabricated ROI multiplier claim"),
    (r"\bincrease\s+(?:your\s+)?(?:revenue|bookings|sales)\s+by\s+\d+%", "Fabricated percentage uplift claim"),
    (r"\byour\s+(?:customers|clients|patients)\s+are\s+complaining\b", "Fabricated customer complaint"),
    (r"\breviews?\s+dropped\b", "Fabricated review trend claim"),
    (r"\bwe\s+spoke\s+(?:earlier|last week|previously)\b", "Fabricated prior conversation"),
    (r"\b(?:steep|high|large|expensive)\s+(?:new[- ]client\s+)?commissions?\b", "Unverified booking commission claim"),
    (r"\b(?:zero|0)\s*%?\s*[- ]?commission\b", "Unverified zero-commission claim"),
    (r"\b(?:one|1|two|2|three|3)[- ]week\s+(?:website|site|build|delivery)\b", "Unverified delivery timeline"),
    (r"\b(?:in|within)\s+(?:one|1|two|2|three|3)\s+weeks?\b", "Unverified delivery timeline"),
)

_UNCERTAIN_STATUSES = {
    "BOT_PROTECTED",
    "ACCESS_RESTRICTED",
    "CONNECTION_TIMEOUT",
    "TEMPORARILY_UNAVAILABLE",
    "UNKNOWN",
    "DISCOVERY_INCONCLUSIVE",
    "NEEDS_MANUAL_REVIEW",
}

_BROKEN_CLAIM_PATTERNS = (
    r"\byour\s+(?:website|site)\s+is\s+(?:down|broken|dead|offline)\b",
    r"\bisn'?t\s+loading\b",
    r"\bfailed\s+to\s+load\b",
    r"\bwhat'?s\s+breaking\s+it\b",
)


def check_unsupported_claims(
    text: str,
    *,
    website_status: str | None = None,
) -> list[str]:
    """Return list of unsupported/hallucinated claim violations detected in AI-generated text."""
    if not text:
        return []
    low = text.lower()
    issues: list[str] = []
    for pat, label in _UNSUPPORTED_CLAIM_PATTERNS:
        if re.search(pat, low):
            issues.append(label)
    ws = (website_status or "").upper()
    if ws in _UNCERTAIN_STATUSES:
        for pat in _BROKEN_CLAIM_PATTERNS:
            if re.search(pat, low):
                issues.append(f"Unsupported broken-site claim while status is {ws}")
                break
    return issues


# ---------------------------------------------------------------------------
# 4. Token Cost Estimation (USD per 1M tokens — transparent Gemini pricing table)
# ---------------------------------------------------------------------------

_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    # (input_usd_per_1m, output_usd_per_1m)
    "gemini-3-flash-preview": (0.15, 0.60),
    "gemini-3.1-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-flash-latest": (0.15, 0.60),
    "gpt-4o-mini": (0.15, 0.60),
}


def estimate_cost_usd(
    model: str | None,
    input_tokens: int,
    output_tokens: int,
) -> float:
    """Estimate API cost in USD from model name and token counts."""
    key = (model or "gemini-2.5-flash").strip().lower()
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(key, (0.15, 0.60))
    cost = (max(0, int(input_tokens)) / 1_000_000.0) * in_rate + (
        max(0, int(output_tokens)) / 1_000_000.0
    ) * out_rate
    return round(cost, 6)


def extract_gemini_usage(resp_json: dict[str, Any]) -> tuple[int, int]:
    """Safely extract (prompt_tokens, output_tokens) from Gemini generateContent JSON."""
    usage = resp_json.get("usageMetadata") or {}
    in_tok = int(usage.get("promptTokenCount") or 0)
    out_tok = int(usage.get("candidatesTokenCount") or 0)
    return max(0, in_tok), max(0, out_tok)


# ---------------------------------------------------------------------------
# 5. Thread-Safe, Privacy-Safe AI Telemetry Tracker
# ---------------------------------------------------------------------------


@dataclass
class AIEvent:
    ts: float
    operation: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    success: bool = True
    validation_failed: bool = False
    hallucination_flagged: bool = False
    repair_attempted: bool = False
    repair_succeeded: bool = False
    retry_count: int = 0
    used_fallback: bool = False
    cache_hit: bool = False
    error_category: str | None = None


class AITelemetryTracker:
    """Lightweight privacy-safe telemetry (zero customer PII, zero raw prompts)."""

    def __init__(self, *, max_events: int = 500) -> None:
        self._lock = threading.Lock()
        self._events: deque[AIEvent] = deque(maxlen=max_events)
        self._by_op: dict[str, dict[str, Any]] = {}
        self._by_model: dict[str, dict[str, Any]] = {}
        self._cache_hits = 0
        self._cache_misses = 0

    def _new_bucket(self) -> dict[str, Any]:
        return {
            "requests": 0,
            "successes": 0,
            "failures": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "estimated_cost_usd": 0.0,
            "total_latency_ms": 0.0,
            "validation_failures": 0,
            "hallucination_flags": 0,
            "repair_attempts": 0,
            "repair_successes": 0,
            "retries": 0,
            "fallbacks": 0,
        }

    def record_cache(self, operation: str, *, hit: bool) -> None:
        with self._lock:
            if hit:
                self._cache_hits += 1
            else:
                self._cache_misses += 1

    def record(
        self,
        *,
        operation: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: float = 0.0,
        success: bool = True,
        validation_failed: bool = False,
        hallucination_flagged: bool = False,
        repair_attempted: bool = False,
        repair_succeeded: bool = False,
        retry_count: int = 0,
        used_fallback: bool = False,
        cache_hit: bool = False,
        error_category: str | None = None,
    ) -> AIEvent:
        cost = estimate_cost_usd(model, input_tokens, output_tokens)
        ev = AIEvent(
            ts=time.time(),
            operation=operation,
            model=model or "unknown",
            input_tokens=max(0, int(input_tokens)),
            output_tokens=max(0, int(output_tokens)),
            estimated_cost_usd=cost,
            latency_ms=round(max(0.0, float(latency_ms)), 1),
            success=success,
            validation_failed=validation_failed,
            hallucination_flagged=hallucination_flagged,
            repair_attempted=repair_attempted,
            repair_succeeded=repair_succeeded,
            retry_count=max(0, int(retry_count)),
            used_fallback=used_fallback,
            cache_hit=cache_hit,
            error_category=error_category,
        )
        with self._lock:
            self._events.append(ev)
            for store, key in ((self._by_op, ev.operation), (self._by_model, ev.model)):
                b = store.setdefault(key, self._new_bucket())
                b["requests"] += 1
                if ev.success:
                    b["successes"] += 1
                else:
                    b["failures"] += 1
                b["input_tokens"] += ev.input_tokens
                b["output_tokens"] += ev.output_tokens
                b["estimated_cost_usd"] = round(b["estimated_cost_usd"] + ev.estimated_cost_usd, 6)
                b["total_latency_ms"] = round(b["total_latency_ms"] + ev.latency_ms, 1)
                if ev.validation_failed:
                    b["validation_failures"] += 1
                if ev.hallucination_flagged:
                    b["hallucination_flags"] += 1
                if ev.repair_attempted:
                    b["repair_attempts"] += 1
                if ev.repair_succeeded:
                    b["repair_successes"] += 1
                b["retries"] += ev.retry_count
                if ev.used_fallback:
                    b["fallbacks"] += 1
        return ev

    def reset(self) -> None:
        with self._lock:
            self._events.clear()
            self._by_op.clear()
            self._by_model.clear()
            self._cache_hits = 0
            self._cache_misses = 0

    def summary(self) -> dict[str, Any]:
        with self._lock:
            total = sum(b["requests"] for b in self._by_op.values())
            in_tok = sum(b["input_tokens"] for b in self._by_op.values())
            out_tok = sum(b["output_tokens"] for b in self._by_op.values())
            cost = round(sum(b["estimated_cost_usd"] for b in self._by_op.values()), 6)
            total_lat = sum(b["total_latency_ms"] for b in self._by_op.values())
            val_fails = sum(b["validation_failures"] for b in self._by_op.values())
            halluc = sum(b["hallucination_flags"] for b in self._by_op.values())
            rep_att = sum(b["repair_attempts"] for b in self._by_op.values())
            rep_ok = sum(b["repair_successes"] for b in self._by_op.values())
            retries = sum(b["retries"] for b in self._by_op.values())
            fallbacks = sum(b["fallbacks"] for b in self._by_op.values())
            cache_total = self._cache_hits + self._cache_misses

            def _fmt(buckets: dict[str, dict[str, Any]]) -> dict[str, Any]:
                out = {}
                for k, b in buckets.items():
                    reqs = b["requests"]
                    out[k] = {
                        **b,
                        "avg_latency_ms": round(b["total_latency_ms"] / reqs, 1) if reqs else 0.0,
                        "fallback_rate_pct": round((b["fallbacks"] / reqs) * 100.0, 1) if reqs else 0.0,
                    }
                return out

            return {
                "totals": {
                    "requests": total,
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "estimated_cost_usd": cost,
                    "avg_latency_ms": round(total_lat / total, 1) if total else 0.0,
                    "validation_failures": val_fails,
                    "hallucination_flags": halluc,
                    "repair_attempts": rep_att,
                    "repair_successes": rep_ok,
                    "repair_success_rate_pct": round((rep_ok / rep_att) * 100.0, 1) if rep_att else 0.0,
                    "retries": retries,
                    "fallbacks": fallbacks,
                    "fallback_rate_pct": round((fallbacks / total) * 100.0, 1) if total else 0.0,
                    "cache_hits": self._cache_hits,
                    "cache_misses": self._cache_misses,
                    "cache_hit_rate_pct": round((self._cache_hits / cache_total) * 100.0, 1) if cache_total else 0.0,
                },
                "by_operation": _fmt(self._by_op),
                "by_model": _fmt(self._by_model),
                "privacy_note": "No customer PII, email addresses, or raw prompt text stored.",
            }


ai_telemetry = AITelemetryTracker()
