# Design Remediation Plan

Executed in severity order. All critical/high items landed in this pass;
medium/low landed where cost was trivial. Deferred items have owners and
triggers below.

## Phase 1 — Security-critical UX (done)

- UX-01 hosted-mode tenant-read authorization (`server.py`)
- UX-02 console sign-in page, sign-out, `/` → `/start` (`server_hosted.py`)
- UX-03 `/dashboard` HTML-aware 401 (`server.py`)

Rationale: unauthenticated org telemetry was the single worst user-facing
(and trust-facing) defect — worse than any visual issue.

## Phase 2 — Accessibility floor (done)

- UX-04 type floor 10px → 11px across both renderers and the static site
- UX-05 landmarks, skip link, focus-visible on marketing page
- UX-06 onboarding shell landmarks, label association, eyebrow contrast
- UX-07 favicon everywhere; UX-08 keyboard-scrollable tables; UX-09 mobile
  nav; UX-10 sign-out affordance; UX-11 live regions; UX-12 focus style

## Phase 3 — Deferred (with triggers)

- **RI-1 — key-in-URL exchange.** Trigger: before first external (non-dogfood)
  tenant. Plan: POST `/console/session` with the key in the body, or move the
  exchange to a URL fragment consumed by JS then POSTed. Requires touching
  `selfheal connect` CLI output contract — coordinate with CLI release.
- **RI-2 — automated a11y/visual regression.** Trigger: when a second
  frontend contributor joins or CI browser budget exists. Candidate: Playwright
  + `@axe-core/playwright` against the four HTML routes in `tests/`.
- **RI-3 — resolved.** Postgres idle-in-transaction crash fixed in `db.py`.

## Explicitly out of scope

- No framework migration (server-rendered HTML is a deliberate constraint —
  see `docs/design/README.md`).
- No visual redesign: the DataPI token system (paper/canvas/ink, amber accent,
  Instrument Sans + IBM Plex Mono) is the established brand and was kept.
