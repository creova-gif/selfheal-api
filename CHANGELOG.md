# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Runtime incident ingestion** (`POST /webhooks/incidents`, EXP-29 / moat-plan EXP-24): normalized outage and ticket reports (generic, Sentry, Datadog, PagerDuty) are authenticated like drift webhooks, deterministically classified into the failure taxonomy (`runtime_error`, `dependency`, `latency`, `config`, `schema_drift`), and recorded into the failure-signature library with occurrence weighting — raw messages are never stored. Incidents carrying `model` + `payload` are offered to the auto-heal worker, which re-verifies drift and enforces every customer limit (opt-in, kill switch, allowed kinds, quotas, dedup, repeat-failure brake) before any draft PR. See ADR-011.
- **Console sign-in without URL credentials** (RI-1): the sign-in form now POSTs the API key to `POST /console/session` so credentials travel in the request body; printed console links use `/console#key=…` (fragment never sent to the server) which the page lifts into the POST and scrubs from history. `GET /console?key=` remains for backward compatibility with already-printed links. Sign-in failures re-render the form with an inline error.

## [0.7.0] - 2026-12-03

### Added

- **Signature-history-aware remediation** (EXP-24): `HostedAutoHealRunner` now looks up the failure signature before patching and injects prior-outcome context into escalation details and a "Failure Intelligence" section of remediation PR bodies (occurrences, distinct orgs, decided outcomes, remediation rate).
- **Repeat-failure brake**: signatures with ≥3 decided outcomes and a remediation rate below 50% escalate to a human instead of opening another auto-patch PR — historically unreliable strategies stop consuming remediation cycles.
- History lookups are fail-open: knowledge-store errors can never block the remediation path.

## [0.6.0] - 2026-12-03

### Added

- **Failure intelligence surfaced**: `/metrics` JSON now includes `knowledge` (library stats + top signatures); Prometheus output gains `selfheal_failure_signatures`, `selfheal_signature_events_total`, `selfheal_signature_remediation_rate`, and per-signature `selfheal_signature_occurrences`/`selfheal_signature_remediation_ratio` gauges (top 20, escaped labels). `/readyz` now pings the knowledge store. The hosted console renders a **Failure Intelligence** panel — per-org signature events with domain, failure shape, issue kinds, and outcome — org-scoped so no cross-tenant leakage.

## [0.5.0] - 2026-12-03

### Added

- **Failure-signature knowledge library** (`knowledge.py`, EXP-22/23): every auto-heal outcome is normalized into a cross-tenant failure signature (`sha256(domain|kind|surface)`) with outcome counters, distinct-org fan-out, and an append-only event audit — the accumulated failure-intelligence layer. `HostedAutoHealRunner` records signatures on every fingerprinted outcome; recording failures can never break remediation. Works on SQLite and Postgres via the shared `Database` wrapper. See ADR-010.

## [0.4.3] - 2026-12-02

### Fixed

- **Auto-heal now actually pushes the remediation branch.** `HostedAutoHealRunner.run()` opened a PR against `selfheal/<model>-<fp>` but never created the branch or committed the patched source — every real run failed with GitHub 422. The runner now mirrors the `/jobs/revert` git-data flow (branch SHA → blob → tree → commit → ref, with force-update retry on 422) before opening the draft PR.
- GitHub push/PR failures return a structured `github_error` outcome instead of crashing the worker thread.
- Missing `patched_source` from the sandbox now escalates like other unverified patches.

### Changed

- `deploy/cloudrun.yaml`: added `run.googleapis.com/cpu-throttling: "false"` — required because the auto-heal worker, schedulers, and sandbox subprocess run in background threads that starve under Cloud Run's default request-scoped CPU allocation (observed in prod: `sandbox timed out after 30s`). Also raised `SELFHEAL_SANDBOX_TIMEOUT` to 120s for 1-vCPU headroom.

## [0.4.2] - 2026-12-02

### Fixed

- `selfheal doctor --deploy-url` now probes `/healthz` → `/livez` → `/readyz` and reports OK if any returns 200 — required because Cloud Run's edge 404s the literal `/healthz` path before it reaches the app.

## [0.4.1] - 2026-12-02

### Added

- **`GET /livez` + `HEAD /livez`**: process-liveness endpoint, now the canonical public probe path.

### Fixed

- **`/healthz` unreachable on Cloud Run**: Google Cloud Run's edge intercepts the literal path `/healthz` on `*.run.app` URLs and returns its own 404 before the request reaches the app (verified: `/Healthz`, `/healthz.json`, `/api/healthz` all pass through). Platform behavior, not fixable in-app — the container liveness probe moves to `/livez`, `/healthz`/`/readyz` remain for direct-container and non-GCP use, and `selfheal doctor --deploy-url` now probes `/healthz` → `/livez` → `/readyz` automatically.
- `SERVER_VERSION` was hardcoded `"0.2.0"` — now resolves from package metadata (`datapi-selfheal` → `selfheal-api` → `selfheal_api.__version__` → `"unknown"`). Generated OpenAPI docs now stamp the real package version.

## [0.4.0] - 2026-12-02

### Added

- **Self-serve onboarding**: `GET /start` public onboarding page; `/install/link` is public (302 to GitHub for browsers); `/install/callback` verifies the claimed `org_id` against the GitHub installation account (`GET /app/installations/{id}`) — org spoofing is rejected; `/install/done` DataPI page with `selfheal connect --server` instructions.
- **Console browser sessions**: `GET /console?key=<shk_…>` mints an HMAC-signed HttpOnly session cookie (Secure on HTTPS) so the console works in a browser without bearer tokens.
- **Self-serve billing UX**: `/billing/upgrade` + `/billing/manage` GET redirects into Stripe Checkout/Portal; console billing panel (plain links, no JS under CSP); `?billing=success|cancel` notice banner; duplicate-subscription guard (`409 already_subscribed` + portal URL); plan allowlist `{active, trialing, past_due}`.
- **Postgres control-plane store (ADR-009)**: `SELFHEAL_DATABASE_URL` (`postgresql://`, Neon/Supabase/RDS) via new `selfheal_api.db.Database` wrapper — dialect translation for `?`→`%s`, `AUTOINCREMENT`→identity, `INSERT OR IGNORE`→`ON CONFLICT DO NOTHING`, `lastrowid`→`lastval()`, `REAL`→`DOUBLE PRECISION`, `PRAGMA`→`information_schema`. Ships as the `postgres` extra (`psycopg[binary]`); SQLite remains the zero-config default. `deploy/cloudrun.yaml` now binds `database-url` from Secret Manager (gcsfuse volume removed).
- **Scheduler leader-election**: digest + spec-watch schedulers claim `scheduler_leases` rows each cycle (atomic UPDATE-then-INSERT, pooler-safe — works through Neon/Supabase transaction-mode poolers where session advisory locks cannot).
- **Shared hosted rate limiting**: `rate_counters` fixed-window table backs all hosted-route rate limits across instances.
- **DataPI UI/UX alignment**: `/console` + `/dashboard` rebuilt on Paper brand tokens (Instrument Sans/IBM Plex Mono, paper/canvas grounds, hairline pills, dark scheme); marketing landing page (`site/index.html`) restyled to match; GitHub Pages deploy workflow.

### Changed

- `GET /install/link` no longer requires `SELFHEAL_WEBHOOK_SECRET` — verification moved to the callback.
- README connect example and route list corrected; self-serve quickstart documented.

## [0.3.0] - 2026-12-01

> **Distribution rename:** the PyPI package is published as `datapi-selfheal`
> (the `selfheal-api` name is owned by an unrelated project). Import package
> (`selfheal_api`), CLI (`selfheal`, `selfheal-server`), and repo name are
> unchanged — only `pip install <name>` differs.

### Added — Hosted Launch Expansion (EXP-6..EXP-21)

- **GitHub App control plane (EXP-6/EXP-7)**: RS256 app JWT auth (`github_jwt.py`, zero runtime deps), installation-token exchange with caching, install-state nonce flow, org provisioning, `shk_*` org API keys, and repo bindings.
- **CLI onboarding (EXP-8/EXP-9)**: `selfheal connect` exchanges install tokens for org API keys and links repositories; `selfheal models init` generates Pydantic/Zod models from captured JSON payload samples (`modelgen.py`).
- **Billing (EXP-7)**: Stripe checkout/portal/webhook routes, plan enforcement via `BillingStore`, `STRIPE_PRICE_PRO`/`STRIPE_PRICE_TEAM` env config.
- **Notifications & digest (EXP-13)**: Slack + generic webhook notifiers, email alerts, idempotent `POST /jobs/digest` weekly per-org digest with in-process scheduler.
- **Sandboxed auto-heal (EXP-12/EXP-13)**: `autoheal.py` pipeline — drift event → sandboxed synthesizer subprocess (`_sandbox_exec.py`, rlimit isolation) → verified patch → **draft-only** GitHub PR via git-data API; high-impact drift kinds gated behind per-org `auto_heal_allowed_kinds`; below-confidence/no-op patches escalate (notify + hold, no PR); `POST /jobs/revert` opens a revert PR restoring `original_source`; `autoheal_runs` provenance table.
- **Integration health console (EXP-15)**: `/console` server-rendered per-org dashboard — monitored dependencies, drift events, remediation proposals, verification evidence, PR status, spec-watch panels; XSS-safe via `_esc`/`_html` with CSP.
- **Sandbox evaluation (EXP-16)**: `docs/security/sandbox-eval.md` — Boxlet/Keelway vendor evaluation; decision recorded to keep the rlimit-subprocess baseline.
- **Metrics (EXP-17)**: `metrics.py` — detection precision, false-positive rate, patch correctness, regression rate, and time-to-remediation computed from `drift_ledger` + `autoheal_runs`; surfaced on `/metrics` and the console.
- **Contract version tracking (EXP-19)**: `specwatch.py` — `watched_specs`/`spec_events` tables, `POST /jobs/spec-watch` (jobs-token), hourly in-process scheduler, console panels.
- **Commercial & docs package (EXP-20)**: `docs/product/PRD.md`, `docs/architecture/overview.md`, `docs/design/`, `docs/security/data-handling.md`, `docs/operations/runbooks.md`, `docs/commercial/pricing.md`, `research/{market,competitors,technical}/`, dependabot, and PyPI trusted-publishing release workflow (OIDC, no stored secrets).
- **Deploy runbook (EXP-11)**: `deploy/cloudrun.yaml` (single-instance per eng-review D4: `maxScale=1`, SQLite on gcsfuse-mounted `SELFHEAL_DB_PATH`, Secret Manager bindings), `docs/deploy-cloud-run.md`, and `selfheal doctor --deploy-url` hosted env + `/healthz` checks.
- **E2E demo (EXP-21)**: `scripts/demo/run.sh` — one-command seeded upstream drift → detection → affected-code → verified patch → reviewable draft-PR artifact with `evidence.json` under `evaluations/demo/`.

### Added
- **Milestone 9 (CLI Scaffolding & Schema Export)**:
  - Added `selfheal init` (`--dir`, `--force`) to scaffold `selfheal.config.json` and `.github/workflows/selfheal.yml` without clobbering existing files unless `--force` is passed.
  - Added `selfheal schema` (`--model`, `--format jsonschema|openapi|zod`, `--out`) to export Pydantic model schemas to stdout or an atomic output file.
- **Milestone 8 (Durable Control Plane, Hardening & CI Matrix)**:
  - Added SQLite WAL persistence for `BillingStore` and `InstallationRegistry` sharing `SELFHEAL_DB_PATH` for durable control-plane state across restarts.
  - Added graceful `SIGTERM` shutdown handling, container `HEALTHCHECK`, and HTTP security response headers.
  - Added deterministic performance benchmark gates in the test suite.
  - Expanded `.github/workflows/ci.yml` to a Python 3.12 / 3.13 matrix (`fail-fast: false`) running `ruff check src tests`, `mypy --strict src tests`, `pytest -v`, and `selfheal doctor --json`.
  - Documented `docs/adr/008-durable-control-plane-persistence.md`.

## [0.2.0] - 2026-11-26

### Added
- **EXP-1 (`selfheal` CLI)**: Added `selfheal check` and `selfheal heal` subcommands (`--diff`, `--write`, `--zod`, `--open-pr`, `--branch`, `--canonical`, `--llm-fallback`, `--pytest-args`) with atomic file writes and 3-stage verification (`verify_patch`, `mypy --strict --shadow-file`, `pytest`).
- **EXP-2 (`AnthropicSchemaMappingProvider`)**: Added zero-PII LLM fallback mapping provider sending only redacted `PrimitiveKind` schemas and field names, with thread-safe `max_calls` rate budgeting and `DeterministicMappingProvider` for offline testing.
- **EXP-3 (`@selfheal_guard` & `DriftDeduplicator`)**: Added sync/async runtime decorator with optional in-memory payload normalization (`normalize=True`), `compute_drift_fingerprint`, and thread-safe LRU + single-flight `DriftDeduplicator`.
- **EXP-4 (Nested & List Synthesis)**: Extended `libcst` patch synthesis to support nested sub-models and list-wrapped/coerced fields.
- **EXP-5 (TypeScript/Zod Emitter)**: Added `synthesize_zod_preprocessor` emitting `normalize<ModelName>Drift` and `createSelfHealZodAdapter` (`z.preprocess` wrapper).
- **Wave 3 (Hosted Webhook Server & Hardening)**: Added `python -m selfheal_api.server` with `/webhooks/drift` and `/healthz` endpoints and a Cloud Run `Dockerfile`.
- **Milestone 4 (Ledger, Notifications, OpenAPI 3.1 & Drift Console)**: Added persistent zero-PII SQLite Drift Event Ledger (`src/selfheal_api/ledger.py`), zero-PII Slack/webhook notifier (`src/selfheal_api/notifier.py`), OpenAPI 3.1 `x-selfheal-aliases` emitter (`emit_openapi_schema_patch`, `emit_openapi_document`), and XSS-safe operator Drift Console (`GET /dashboard`, `GET /api/v1/events`, `GET /api/v1/summary`).
- **Milestone 5 (ASGI/WSGI Middleware, Auto-Remediation & OpenAPI CLI)**: Added zero-dependency `SelfHealASGIMiddleware`, `SelfHealWSGIMiddleware`, and `RouteBinding` (`src/selfheal_api/middleware.py`), fail-closed `RemediationPipeline` (`src/selfheal_api/remediation.py`), and `--openapi` support in `selfheal heal`.
- **Milestone 6 (Background Worker, Replay Harness & Public SDK)**: Added bounded non-blocking `RemediationQueue` background worker, zero-PII `run_replay_corpus` regression harness, public `selfheal_api` SDK `__all__` exports with `__version__ = "0.2.0"`, and `docs/adr/006-background-remediation-worker-and-replay-harness.md`.

## [0.1.0] - 2026-11-25

### Added
- **Sentinel (`sentinel.detector`)**: Strict Pydantic v2 drift detection (`detect_drift`) with zero-PII `PrimitiveKind` scalar redaction and candidate path matching.
- **Synthesizer (`synthesizer.patcher`)**: `libcst` AST transformation (`synthesize_patch`) injecting typed `@model_validator(mode="before")` normalizers and `verify_patch` sandbox gate.
- **40-Mutation Benchmark Suite**: Deterministic evaluation suite across Stripe, HubSpot, and Weather API drift scenarios (`tests/test_drift_and_patch.py`), achieving 100.0% recall (40/40) and 100.0% verification pass rate (40/40).
- **Architecture & Threat Model**: Added `docs/adr/001-redacted-ast-synthesis-and-sandbox-gate.md` and `docs/THREAT_MODEL.md`.
