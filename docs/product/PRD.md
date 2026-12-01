# SelfHeal Product Requirements

**Status:** expansion scope contracted 2026-11-30 · source: `PROJECT_SPEC.md` §12/§15

## Problem

Teams integrating third-party APIs discover upstream schema drift in
production — renamed fields, changed types, new enum values — usually via
customer-facing breakage. Detection tools exist; *verified auto-remediation*
(detect → synthesize patch → verify → reviewable PR) does not.

## Users

- **Platform/integration engineers** at companies consuming 3rd-party APIs
  (payments, shipping, CRM webhooks) who own the Pydantic/Zod models.
- **Solo developers / small teams** who want `pip install selfheal-api` and
  zero-config drift safety.

## Product surfaces

| Surface | Status | Notes |
| --- | --- | --- |
| OSS SDK (`selfheal check/heal/init/schema/doctor/replay`) | shipped | zero-dep, PyPI-pending (T11) |
| Hosted control plane (install, connect, billing, console) | in build | EXP-6..21, waves 1–4 |
| Auto-heal pipeline (sandboxed, draft PRs, escalation) | in build | EXP-12/18 |
| Integration health console `/console` | in build | EXP-15 |
| Spec-watch contract tracking | in build | EXP-19 |
| Quality metrics harness | in build | EXP-17 |

## Requirements (contracted)

- Zero-PII: redacted AST/field-kind telemetry only; no payload values persisted (ADR-001).
- Verified patches only: every auto-PR passed `verify_patch` in an isolated subprocess.
- Human-in-the-loop for high-impact change: draft PRs only, per-kind org authorization, escalation path, revert endpoint.
- Data minimization: tenant code never leaves the deployment except to the tenant's own GitHub repo via the GitHub App.
- Honest maturity: private beta → commercial release gates per release checklist.

## Non-goals (this phase)

- GraphQL SDL / AsyncAPI coverage (EXP-14, deferred).
- Auto-merge of remediation PRs — never; drafts only.
- Multi-instance hosted deployment — single-instance constraint (D4) until Postgres migration.
