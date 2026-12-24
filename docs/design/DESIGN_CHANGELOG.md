# Design Changelog

## 2026-12-24 — Enterprise UI/UX audit & remediation (unreleased)

### Added
- Console sign-in page for browsers (`GET /console` + `Accept: text/html` →
  branded form; JSON 401 preserved for API clients)
- `GET /console/signout` — clears the console-session cookie
- `GET /` → 302 `/start` in hosted mode
- `/dashboard` HTML-aware 401 page linking to `/console`
- Shared `_FAVICON_LINK` (inline SVG amber "S" mark) across console,
  dashboard, onboarding, and static pages
- `.ob-label` form-label style; `for`/`id` label association
- Skip links + `<main>` landmarks on marketing page and onboarding shell
- `role="status" aria-live="polite"` on install-token region
- `tabindex="0"` on scrollable table wrappers (keyboard scrolling)
- Sign-out action in console topbar

### Changed
- Hosted-mode tenant reads (`/dashboard`, `/api/v1/*`) now require a console
  credential or server read secret — closes anonymous cross-tenant reads
- Micro-label type floor raised 10px → 11px (all surfaces)
- Onboarding eyebrow `--accent` → `--accent-ink` (contrast AA)
- Marketing nav no longer hidden on ≤640px; topbar wraps; tap-target padding
- `.filter-link` padding 4px→6px vertical (target size)

### Fixed
- Postgres `IdleInTransactionSessionTimeout` crash on `/dashboard`
  (`db.py` autocommit + explicit transaction scoping)

### Tests
- +8 tests in `tests/test_hosted_install.py` covering sign-in page, sign-out,
  `/` redirect, hosted dashboard/API auth, cross-tenant denial, and
  self-hosted open mode. Suite: 350 passed / 4 skipped.

### Deferred
- RI-1 key-in-URL exchange → POST/fragment flow (pre-first-external-tenant)
- RI-2 automated a11y/visual regression harness
