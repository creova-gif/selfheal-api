# Test & Validation Report

Date: 2026-12-24

## Gates run (`gstack:verify` equivalent)

| Gate | Command | Result |
|---|---|---|
| Lint | `.venv/bin/ruff check src tests` | ✅ All checks passed |
| Types | `.venv/bin/mypy --strict src tests` | ✅ no issues in 64 files |
| Tests | `.venv/bin/pytest -x -q` | ✅ **350 passed, 4 skipped** (113s) |

The 4 skips are optional-dependency tests (Stripe/Anthropic extras not
installed) — pre-existing, unrelated to this change.

## New test coverage added

`tests/test_hosted_install.py` (+8 tests, 25 total in file):

- `test_root_redirects_to_start`
- `test_console_signin_page_for_browsers` (401 + form markup)
- `test_console_signin_page_links_to_start`
- `test_console_signout_clears_cookie` (Max-Age=0)
- `test_hosted_dashboard_requires_console_auth` (401 → cookie → 200)
- `test_hosted_dashboard_rejects_wrong_org` (401, no oracle)
- `test_hosted_events_api_requires_console_auth`
- `test_self_hosted_dashboard_stays_open`

## Live verification (local server, Neon Postgres, hosted mode)

- `/readyz` → all 4 stores true
- `/` → 302 `/start`; `/console` (HTML) → 401 sign-in; `?key=` → 302 + cookie
- `/console`, `/dashboard?org_id=creova-gif`, `/api/v1/events` → 200 w/ cookie
- Unauthenticated `/dashboard`, `/api/v1/events` → 401

## Known pre-existing issues

- Timing-sensitive benchmark test flaked once under parallel load earlier in
  the session; passes in isolation and in the full run above.
- No JS/e2e harness exists (RI-2) — HTML correctness is covered by render +
  HTTP-level tests.
