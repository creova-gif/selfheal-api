# UI/UX Audit Report — SelfHeal API

Date: 2026-12-24 · Scope: every user-facing surface in the repository.
Method: static review of all render paths + live verification against the
running server (Postgres-backed, hosted mode) + automated test evidence.

## Surface inventory

| Surface | File | Route(s) | Auth |
|---|---|---|---|
| Marketing site | `site/index.html` | GitHub Pages | none |
| App-created helper | `site/app-created.html` | GitHub Pages | none |
| Onboarding shell | `server_hosted._onboarding_page` | `/start`, `/install/*`, `/billing/*`, `/connect/*`, `/jobs/*` | varies |
| Console sign-in (new) | `server_hosted._handle_console` | `GET /console` | `shk_*` / cookie |
| Org console | `dashboard.render_console_html` | `GET /console` | console credential |
| Drift console | `dashboard.render_dashboard_html` | `GET /dashboard` | tenant read auth |
| API endpoints | `server.py` `/api/v1/*` | JSON | tenant read auth |

## Baseline findings (pre-remediation)

1. **Critical — anonymous org telemetry.** In hosted mode, `/dashboard`,
   `/api/v1/events`, `/api/v1/summary`, and the events CSV were readable by
   anyone who guessed an `org_id`. `_authorize_tenant_read` had no hosted-mode
   branch, so `allow_unregistered_tenants=True` default made every org's drift
   ledger, billing summary, and repair-run data public.
2. **Critical — no way to sign in.** `/console` returned a bare JSON 401 to
   browsers; there was no sign-in form, no sign-out, and `/` did not route
   anywhere. First-time users hit a dead end.
3. **High — key in URL.** `?key=shk_*` exchange is a GET; the credential lands
   in browser history, server logs, and Referer headers. Mitigated by
   one-time exchange → HttpOnly SameSite=Strict cookie, but still a leak
   vector (recorded as residual risk RI-1).
4. **High — sub-11px type.** Micro-labels at 10px (`.card-label`,
   `.section-label`, `.flow .pill`, `.step-num`) are below comfortable
   readability and fail practical legibility expectations.
5. **High — missing landmarks/focus.** Marketing page had no skip link, no
   `<main>`, no `<nav>` label, no `:focus-visible` style; onboarding shell
   had no skip link or landmarks; tables in scroll wrappers were not
   keyboard-focusable.
6. **Medium — no favicon** on any surface (browser-default blank icon).
7. **Medium — form labels.** Onboarding org input and console key input had
   no associated `<label>` (placeholder-only).
8. **Medium — mobile nav.** Marketing nav was `display:none` under 640px,
   removing all navigation on phones.
9. **Medium — contrast.** Onboarding eyebrow used `--accent` (#e8930c on
   light paper ≈ 2.2:1) for 11px uppercase text — fails WCAG AA.
10. **Low — dead affordances.** None found: every button/link observed maps
    to a working route or external URL. No decorative controls detected.

## Post-remediation status

All critical and high findings are fixed and verified (see
`DESIGN_ISSUE_REGISTER.md`). Residual: RI-1 (key-in-URL, needs POST exchange
+ token fragment flow — deferred, documented), RI-2 (no visual-regression
screenshot suite — no browser automation in repo; manual + curl evidence
only).
