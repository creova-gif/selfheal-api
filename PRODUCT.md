# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Primary users are technical buyers and daily operators of API reliability (user confirmed a+b+d):

- Platform/engineering leads at startups who own API reliability and want drift caught and fixed without writing patches.
- Indie and small-team developers who want contracts enforced and fixes suggested, with low tolerance for complexity.
- Enterprise buyers, architects, and engineering managers evaluating or procuring the product — they need dashboards, audit trails, and security posture.

(SRE/on-call lead was offered but not selected; secondary audience, not confirmed primary.)

## Product Purpose

SelfHeal API detects schema drift in live API payloads, diagnoses the failure shape, synthesizes a verified patch in a sandbox, and opens a human-reviewed draft PR — closing the detect → diagnose → remediate → verify loop for API contracts. Success means a tenant's contracts stay honest with minimal engineer effort, and every outcome is recorded as verified failure intelligence.

## Positioning

*(Recommended — user deferred; revisit if it proves wrong.)* SelfHeal owns the **compounding failure-intelligence record**: a cross-tenant library of diagnosed failure signatures mapped to verified remediation outcomes. Detection and patch generation are replicable; the accumulated, measured record of what broke and what fix actually worked is the defensible asset ("the reliability system that remembers"). Draft-only, human-gated remediation is the trust mechanism that makes autonomy safe to adopt.

## Operating Context

- GitHub App installed on customer repos; drift webhooks and spec-watch schedulers feed the pipeline.
- Hosted control plane (console, billing, install flow) plus self-hostable open-source core (`selfheal` CLI/SDK on PyPI).
- Console is the daily surface: org health, bindings, repair runs, billing, Failure Intelligence panel.
- Data lives in tenant-scoped stores (SQLite local / Postgres hosted); signatures aggregate shapes and counts only.

## Capabilities and Constraints

Confirmed binding constraints (user: "all of the above"):

- **Zero-PII / data minimization** — no telemetry leaves the tenant boundary; signatures store failure shapes, kinds, surfaces, and counts only.
- **Data portability** — customer can export everything and leave; the moat must not depend on lock-in.
- **Draft-only, human-gated** — every remediation is a draft PR; humans approve. No unbounded production modifications, no bypassing approval requirements.
- Deterministic checks alongside AI-assisted reasoning (LLM fallback is call-capped, zero-PII).
- Undecided: pricing model (value-based investigation pending); Stripe not yet provisioned.

## Brand Commitments

- Name: Datapi SelfHeal / SelfHeal API. GitHub org `creova-gif`, app slug `datapi-selfheal`.
- Amber accent token system adopted across dashboard and marketing site (PR #22) — incumbent visual identity to preserve unless redesign is explicitly scoped.
- Voice: precise, engineering-oriented, honest about maturity (moat gates M0–M6, no inflated claims).

## Evidence on Hand

- Working product: v0.7.0 on PyPI; end-to-end dogfooded in production (drift webhook → sandbox → draft PR → signature recorded).
- Real data in hosted store: org `creova-gif`, repo binding `creova-gif/selfheal-api`, failure signature `97033fc6fbb9b2170284496c` (schema_drift, escalated).
- Marketing site: `site/index.html`; GitHub Pages at `creova-gif.github.io/selfheal-api`.
- Docs: `docs/product/PRD.md`, `PROJECT_SPEC.md`, `docs/MOAT.md`, `docs/strategy/moat_register.yaml`.

## Product Principles

1. Verified outcomes over suggestions — every claim backed by a recorded, measured result.
2. Human authority is non-negotiable — autonomy proposes, humans dispose.
3. The record compounds — every run makes the failure-intelligence layer more valuable.
4. Honesty about maturity — ship what's verified; label the rest.

## Accessibility & Inclusion

WCAG 2.2 AA is the target standard for the audit (user brief); no prior formal standard was established in-repo.
