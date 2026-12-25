# Workflow Verification Report

Verified against the live local server (Postgres/Neon, hosted mode) on
2026-12-24, plus the automated suite (350 passed / 4 skipped).

## Verified end-to-end

| Workflow | Steps | Result |
|---|---|---|
| First visit | `GET /` | 302 → `/start` ✅ |
| Onboarding | `GET /start` | 200, labeled org form → `/install/link` ✅ |
| Console sign-in (browser) | `GET /console` w/ `Accept: text/html`, no creds | 401 + branded sign-in page ✅ |
| Key exchange | `POST /console/session` (form `key=`) or `GET /console?key=shk_*` (legacy) | 302 → `/console`, HttpOnly SameSite=Strict cookie ✅ |
| Fragment link | `/console#key=shk_*` | client-side lift → POST, key never in request URL ✅ |
| Console render | `GET /console` w/ cookie | 200, org console + Failure Intelligence ✅ |
| Sign out | `GET /console/signout` | 302 → `/console`, `Max-Age=0` cookie ✅ |
| Drift console | `GET /dashboard?org_id=creova-gif` w/ cookie | 200 ✅ |
| Tenant API | `GET /api/v1/events?org_id=creova-gif` w/ cookie | 200 ✅ |
| Auth denial | `/dashboard`, `/api/v1/events` w/o creds (hosted) | 401 (JSON for API, HTML page for `/dashboard`) ✅ |
| Cross-tenant | cookie for `acme`, request `org_id=other` | 401 — no org-existence oracle ✅ |
| Self-hosted mode | `ServerConfig()` default | `/dashboard` stays open (single-tenant) ✅ |
| Health | `GET /readyz` | all 4 stores true (ledger, billing, installations, knowledge) ✅ |

## Regression evidence

- `tests/test_hosted_install.py`: 25 passed (8 new auth/UI tests)
- `tests/test_server.py::test_server_ledger_notifier_api_and_dashboard`: passes
- Full suite: **350 passed, 4 skipped** (skips are optional-dependency tests)

## Not verifiable in this environment

- Stripe checkout/portal (no Stripe secrets configured — billing shows
  `not_configured` state, which is itself a tested code path)
- Real GitHub App webhook on the quick tunnel (pending `.pem` + URL update)
- Visual regression screenshots (no browser automation; RI-2)
