# Architecture Overview

SelfHeal is a schema-drift detection + verified-remediation engine, shipped as
an OSS SDK (`selfheal-api`) and a hosted control plane (same package,
`selfheal-server`).

## Components

- `sentinel/` — drift detector (Pydantic validation → redacted `DriftReport`),
  runtime guard, optional LLM fallback. Zero-PII boundary.
- `synthesizer/` — `PatchPlan` IR → verified patched source (libcst), Zod and
  OpenAPI emitters.
- `selfheal_api/` — CLI, webhook server, billing (Stripe), GitHub App auth
  (vendored RS256 JWT), durable SQLite control plane, dashboard/console,
  auto-heal runner + sandboxed subprocess, spec-watch, metrics, notifiers.

## Key decisions

See `docs/adr/` (000–008). Highlights:

- ADR-001: redacted-AST synthesis, zero-PII telemetry.
- ADR-003/008/009: stdlib HTTP server + durable control-plane store —
  SQLite locally, Postgres (`SELFHEAL_DATABASE_URL`) hosted; single-instance
  Cloud Run posture pending scheduler leader-election.
- EXP-12-SBX: tenant-code execution in `resource.setrlimit` subprocess —
  vendor sandbox evaluation recorded in `docs/security/sandbox-eval.md`.

## Data flow (auto-heal)

`drift webhook → InstallationRecord(auto_heal_enabled) → AutoHealWorker →
sandbox subprocess (detect/synthesize/verify) → gates (kind authorization,
confidence) → draft PR via GitHub App → notify → auto_heal_runs provenance`

Rollback: `POST /jobs/revert` restores pre-remediation source as a draft PR.

## Hosted routes

All hosted surface lives in `server_hosted.py` (ARCH-1): install flow,
connect (`shk_*` keys, repo bindings, spec watches), billing sessions,
`/jobs/*` (digest, revert, spec-watch under `SELFHEAL_JOBS_TOKEN`),
`/console`, `PATCH /orgs/<id>/settings`.
