# ADR-011: Runtime incident ingestion (`POST /webhooks/incidents`)
- **Status:** Accepted
- **Owner:** Justin Mafie

## Context

EXP-24 (Autonomous Reliability Moat plan): the failure-signature library
records *remediation outcomes*, but nothing feeds it *runtime* failure
signal — outages and tickets from Sentry/Datadog/PagerDuty/generic
webhooks. Without ingestion, non-schema failure domains
(`runtime_error`, `dependency`, `latency`, `config`) stay empty and the
knowledge layer cannot learn what actually breaks in production.

## Decision

Add `src/selfheal_api/incidents.py` and `POST /webhooks/incidents`:

- **Contract**: `IncidentWebhookRequest` — `title` required; optional
  `error_type`, `message`, `service`, `model`, `payload`, `source`
  (generic/sentry/datadog/pagerduty), `level`, `count`, client
  `fingerprint`, `occurred_at`, `environment`. `extra="forbid"`.
- **Auth**: identical to `/webhooks/drift` — `X-SelfHeal-Org` + HMAC
  signature over the raw body, per-tenant `webhook_secret`, tenant
  rate limiter.
- **Classification**: `classify_incident()` applies ordered deterministic
  regex rules (timeout→latency, conn-refused/5xx→dependency,
  schema-language→schema_drift, 4xx→runtime client_error,
  config-language→config, else runtime_error/exception) *before* any
  AI-assisted reasoning — matching the moat constraint.
- **Learning**: every accepted incident calls
  `SignatureLibrary.record_outcome(outcome=INGESTED, occurrences=count)`.
  Raw messages are never stored — only a normalized sha256 fingerprint,
  coarse kind, surface, and bounded detail (source/level/count/env).
- **Auto-patch**: only when `model` + `payload` are both present is the
  payload offered to `AutoHealWorker.maybe_enqueue`. The worker/runner
  then re-verifies drift in the sandbox and enforces *all* existing
  customer limits itself: `auto_heal_enabled` opt-in, kill switch,
  `auto_heal_allowed_kinds`, quota limits, per-(org,repo,model) dedup,
  and the signature-history repeat-failure brake. Incidents without a
  reproducing payload can never trigger a patch.

`SignatureOutcome.INGESTED` and an `occurrences` weight parameter were
added to `record_outcome` (batched incident counts).

## Alternatives Considered

- **Native Sentry/Datadog webhook parsing** — rejected for v1: provider
  payloads are verbose and PII-adjacent; a thin normalized contract plus
  documented mapping keeps the zero-PII boundary enforceable in one place.
- **Auto-patch runtime errors directly** — rejected: the remediation
  pipeline synthesizes *schema* patches verified against payloads;
  runtime fixes need code context we don't have. Incident→payload→drift
  pipeline is the honest path.
- **Separate incidents table** — rejected: signatures already provide
  cross-tenant aggregation, org fan-out, and outcome counters; a parallel
  store would duplicate the moat.

## Consequences & Failure Modes

- Incident volume is bounded by the tenant rate limiter and the
  `max_body_bytes` cap; `count` is clamped to 10k per event.
- Misclassification is safe-by-default: unmatched reports land in
  `runtime_error/exception` — recorded, never auto-patched.
- A forged-but-validly-signed incident can only enqueue work the org
  already authorized; signature pollution is bounded by signature
  coarseness (kind+surface, no payloads).
- `INGESTED` outcomes do not increment remediation counters, so
  `remediation_rate` remains honest (decided = pr_opened + escalated).
