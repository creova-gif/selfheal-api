# TODOS

## Remaining External-Credential Integrations (Wave 3+)

> **Note:** The core Hosted Multi-Tenant Webhook Server (`python -m selfheal_api.server`, `POST /webhooks/drift`, `GET /healthz`) and Cloud Run `Dockerfile` are now implemented. The items below remain deferred until external SaaS credentials (Stripe, GitHub App OAuth) are provisioned.

### ~~Stripe SaaS Billing Portal & GitHub App OAuth Installation Flow~~ — PROMOTED TO SCOPE 2026-11-30
- **Status:** Removed from TODOS — promoted into active plan scope as `EXP-6` (GitHub App OAuth install + org provisioning) and `EXP-7` (Stripe checkout/portal + plan enforcement) during the 2026-11-30 CEO Plan Review (`PROJECT_SPEC.md` §11). Still env-gated on live Stripe keys + registered GitHub App credentials at activation time.

### GraphQL SDL + AsyncAPI/Webhook Coverage (EXP-14)
- **What:** Extend drift detection and patch synthesis beyond REST/JSON to GraphQL schema/SDL changes and AsyncAPI-defined event payloads.
- **Why:** Broadens the market to GraphQL shops and event-driven platform teams.
- **Cons:** XL effort (new inference + synthesis engine, not a bolt-on); would bury launch-critical work if bundled now.
- **Context:** Deferred during the 2026-11-30 CEO Plan Review (EXP-14, `PROJECT_SPEC.md` Section 11) — revisit as a dedicated milestone once the REST loop has external tenants.
- **Effort estimate:** Human: ~3+ weeks (XL) | CC+gstack: ~4h+
- **Priority:** P3
- **Depends on / blocked by:** First external tenants on the REST loop (validates the core before a second protocol family).

### Launch Expansion Wave Plan (eng review 2026-11-30)
- **W1:** T6 GH App auth, T9 connect/keys, T10 models init, T15 security base
- **W2:** T8 billing, T14 notifiers+digest
- **W3:** T13 auto-heal+gates, T16 console, T17 sandbox eval, T18 metrics
- **W4:** T19 spec-watch, T20 commercial/docs, T11 PyPI, T12 deploy runbook (incl. `max-instances=1` + mounted `SELFHEAL_DB_PATH`), T21 demo
- **Post-launch TODO:** DB abstraction (`SELFHEAL_DATABASE_URL` → Postgres) once tenant count outgrows single-instance SQLite; revisit EXP-14 GraphQL/AsyncAPI after first external tenants.
