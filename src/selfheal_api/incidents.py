"""Runtime incident ingestion — EXP-24.

Normalizes outage/ticket reports (Sentry, Datadog, PagerDuty, generic
webhooks) into the failure-signature knowledge layer, and routes
incidents that carry a reproducing payload for a monitored model into
the policy-gated auto-heal pipeline.

Zero-PII contract: raw messages are used only to derive a normalized
fingerprint and coarse kind — never stored. Signatures record domain,
kind, surface, counts, and outcomes only (same contract as the drift
ledger and signature library).
"""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from selfheal_api.knowledge import FailureDomain

IncidentSource = Literal["generic", "sentry", "datadog", "pagerduty"]
IncidentLevel = Literal["debug", "info", "warning", "error", "critical"]


class IncidentWebhookRequest(BaseModel):
    """Normalized incident report accepted by ``POST /webhooks/incidents``.

    ``title`` is required; ``error_type``/``message`` are optional
    classification hints. ``model`` + ``payload`` together form an
    optional reproducing case: when both are present and the model is
    bound to a repo, the payload is offered to the auto-heal pipeline
    (which re-verifies drift and enforces every policy gate itself).
    """

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    error_type: str | None = Field(default=None, max_length=128)
    message: str | None = Field(default=None, max_length=4000)
    service: str | None = Field(default=None, max_length=128)
    model: str | None = Field(default=None, max_length=128)
    payload: dict[str, object] | None = None
    source: IncidentSource = "generic"
    level: IncidentLevel = "error"
    count: int = Field(default=1, ge=1, le=10_000)
    fingerprint: str | None = Field(default=None, max_length=128)
    occurred_at: float | None = None
    environment: str | None = Field(default=None, max_length=64)


class IncidentClassification(BaseModel):
    """Deterministic classification of one incident report."""

    model_config = ConfigDict(frozen=True)

    domain: FailureDomain
    kind: str
    surface: str


_WS_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# Ordered deterministic rules: (domain, kind, pattern). First match wins.
_CLASSIFICATION_RULES: tuple[tuple[FailureDomain, str, re.Pattern[str]], ...] = (
    (
        FailureDomain.LATENCY,
        "timeout",
        re.compile(r"timeout|timed out|deadline exceeded|readtimeout"),
    ),
    (
        FailureDomain.CONFIG,
        "config_error",
        re.compile(
            r"missing env|env var|configuration|misconfig|invalid api key"
            r"|secret not found|unauthorized client"
        ),
    ),
    (
        FailureDomain.DEPENDENCY,
        "connection_error",
        re.compile(
            r"econnrefused|econnreset|connection refused|connection reset"
            r"|could not connect|name or service not known|dns"
            r"|socket|network is unreachable"
        ),
    ),
    (
        FailureDomain.DEPENDENCY,
        "upstream_error",
        re.compile(
            r"\b5\d\d\b|bad gateway|service unavailable|upstream"
            r"|internal server error|gateway timeout"
        ),
    ),
    (
        FailureDomain.SCHEMA_DRIFT,
        "contract_error",
        re.compile(
            r"schema|contract|drift|missing field|unexpected field"
            r"|validation failed|invalid payload|failed to parse"
        ),
    ),
    (
        FailureDomain.RUNTIME_ERROR,
        "client_error",
        re.compile(r"\b4\d\d\b|unauthorized|forbidden|not found"),
    ),
    (
        FailureDomain.RUNTIME_ERROR,
        "null_error",
        re.compile(r"nonetype|null pointer|null reference|attributeerror"),
    ),
)

_DEFAULT_KIND_BY_DOMAIN: dict[FailureDomain, str] = {
    FailureDomain.RUNTIME_ERROR: "exception",
    FailureDomain.DEPENDENCY: "dependency_error",
    FailureDomain.LATENCY: "latency_regression",
    FailureDomain.CONFIG: "config_error",
    FailureDomain.SCHEMA_DRIFT: "contract_error",
    FailureDomain.UNKNOWN: "unknown",
}


def _normalize_text(*parts: str | None) -> str:
    """Lowercase, collapse whitespace — classification input only."""
    joined = " ".join(p for p in parts if p)
    return _WS_RE.sub(" ", joined).strip().lower()


def classify_incident(req: IncidentWebhookRequest) -> IncidentClassification:
    """Map an incident report to (domain, kind, surface) deterministically.

    Rules run before any AI-assisted reasoning; unmatched reports land in
    ``runtime_error/exception`` — the honest default for an error report.
    """
    haystack = _normalize_text(req.title, req.error_type, req.message)
    for domain, kind, pattern in _CLASSIFICATION_RULES:
        if pattern.search(haystack):
            return IncidentClassification(
                domain=domain,
                kind=kind,
                surface=(req.model or req.service or "unknown").strip().lower(),
            )
    domain = FailureDomain.RUNTIME_ERROR
    return IncidentClassification(
        domain=domain,
        kind=_DEFAULT_KIND_BY_DOMAIN[domain],
        surface=(req.model or req.service or "unknown").strip().lower(),
    )


def incident_fingerprint(req: IncidentWebhookRequest) -> str:
    """Stable dedup key: client-supplied fingerprint wins; otherwise a
    hash of the normalized error identity (type + first line of title).

    The raw title/message never leaves this function.
    """
    if req.fingerprint and req.fingerprint.strip():
        return f"cli:{req.fingerprint.strip()[:96]}"
    first_line = req.title.strip().splitlines()[0] if req.title else ""
    identity = "|".join(
        p
        for p in (
            (req.error_type or "").strip().lower(),
            _NON_ALNUM_RE.sub(" ", first_line.lower()).strip(),
        )
        if p
    )
    return "sha256:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
