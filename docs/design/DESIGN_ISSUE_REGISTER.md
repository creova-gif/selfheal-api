# Design Issue Register

Severity: critical / high / medium / low. Status: fixed / deferred / accepted.

| ID | Sev | Location | Issue | Resolution | Status |
|----|-----|----------|-------|------------|--------|
| UX-01 | critical | `server.py` `_authorize_tenant_read` | Hosted mode allowed anonymous reads of `/dashboard`, `/api/v1/events`, `/api/v1/summary`, events CSV for any `org_id` | Added hosted-mode branch: console credential (`shk_*` bearer or session cookie) for the matching org, or server read secret. Wrong-org credential → 401 (no org-existence oracle) | fixed — tests `test_hosted_dashboard_requires_console_auth`, `test_hosted_dashboard_rejects_wrong_org`, `test_hosted_events_api_requires_console_auth`, `test_self_hosted_dashboard_stays_open` |
| UX-02 | critical | `server_hosted._handle_console`, `dispatch` | `/console` gave browsers a bare JSON 401; no sign-in UI, no sign-out, `/` unrouted | Browser `Accept: text/html` → branded sign-in page (password input, link to `/start`); `/console/signout` clears cookie (Max-Age=0); `GET /` → 302 `/start` | fixed — tests `test_console_signin_page_for_browsers`, `test_console_signin_page_links_to_start`, `test_console_signout_clears_cookie`, `test_root_redirects_to_start` |
| UX-03 | high | `server.py` `/dashboard` | Unauthorized HTML request got JSON blob | HTML Accept → branded 401 page linking to `/console`; API clients still get JSON | fixed |
| UX-04 | high | `dashboard.py`, `site/index.html` | 10px micro-labels below legibility floor | Raised to 11px (`.card-label`, `.section-label`, `.flow .pill`, `.flow .arrow`, `.step-num`) | fixed |
| UX-05 | high | `site/index.html` | No skip link, `<main>`, nav label, or `:focus-visible` | Added skip link → `#main`, `<main id="main">` landmark, `nav aria-label="Primary"`, `:focus-visible` outline | fixed |
| UX-06 | high | `server_hosted._onboarding_page` | No landmarks/skip link; eyebrow `--accent` ~2.2:1 contrast; unlabeled inputs | Skip link + `<main id="main-content">`; eyebrow → `--accent-ink`; `.ob-label` + `for`/`id` pairing; form flex-wrap for narrow screens | fixed |
| UX-07 | medium | all HTML surfaces | No favicon | Shared inline SVG data-URI favicon (`_FAVICON_LINK` in `dashboard.py`, reused by onboarding; duplicated in static pages) | fixed |
| UX-08 | medium | `dashboard.py` tables | Horizontally scrollable `.table-wrap` not keyboard-focusable | `tabindex="0"` on all six table wraps | fixed |
| UX-09 | medium | `site/index.html` | Nav hidden entirely ≤640px | Removed `display:none`; topbar wraps (`flex-wrap` + gap), nav links get padding for tap targets | fixed |
| UX-10 | medium | `dashboard.py` topbar | Sign-out affordance missing; meta row cramped | Added "Sign out" action-link; gap on `.topbar-meta` | fixed |
| UX-11 | medium | `server_hosted` install-done page | Token `<div>`/copy button lacked live-region semantics | `role="status" aria-live="polite"` on token region | fixed |
| UX-12 | low | `site/app-created.html` | No `:focus-visible` | Added outline rule | fixed |
| RI-1 | medium | `/console?key=` | API key traverses URL (history/logs/Referer) | Fixed — sign-in form now POSTs to `/console/session` (key in body, never URL); printed links use `/console#key=…` fragment lifted client-side into the POST; `?key=` GET kept for backward compat with already-printed links | fixed |
| RI-2 | low | repo | No automated visual-regression/a11y test harness | Deferred — would need Playwright/a11y deps; manual + HTTP-level verification done instead | deferred |
| RI-3 | info | `db.py` | Postgres `IdleInTransactionSessionTimeout` crashed `/dashboard` | Fixed earlier this session: autocommit + explicit txn scoping in `execute`/`executemany`/`commit`/`rollback` | fixed |
