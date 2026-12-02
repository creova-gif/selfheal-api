# Operations Runbooks

Deployment: Cloud Run, `maxScale=1` by default. Control-plane state
lives in Postgres via `SELFHEAL_DATABASE_URL` (Neon, Supabase, RDS);
SQLite remains the zero-config local-dev default (`SELFHEAL_DB_PATH`).
Schedulers self-elect via `scheduler_leases` and hosted-route rate
limits share `rate_counters`, so scale-out is safe — the remaining
per-instance caveat is the tenant TokenBucket rate limiter (plan RPM
quotas; see `deploy/cloudrun.yaml`).

## Install-token / state-nonce expiry

- Symptom: `/install/callback` or `/connect/exchange` returns 401/410.
- Nonces and install tokens are single-use with 10-min TTL
  (`server_hosted.py`). Have the user restart from `/install/link`.
- Check `state_nonces`/`install_tokens` tables for `expires_at`/`used_at`.

## Stripe webhook failures

- `/webhooks/stripe` verifies `Stripe-Signature`; failures return 400 and are
  logged with request id. Stripe retries automatically — do not replay
  manually unless the event was dropped >24h.
- Checkout/portal session creation uses idempotency keys; a duplicate
  `Idempotency-Key` returns the stored response.

## Auto-heal subprocess crash loop

- Sandbox runs `python -I` with CPU/mem rlimits + timeout; crashes surface as
  `sandbox_error`/`failed_verification` in `autoheal_runs` and `/console`.
- Check `selfheal_repair_runs_total{status="failed"}` on `/metrics`.
- Escalation (below-confidence or unauthorized kind) is *expected* behavior —
  it notifies and holds, never opens a PR.
- Kill switch: `PATCH /orgs/<id>/settings {"auto_heal_enabled": false}` stops
  new enqueues; in-flight jobs complete.

## Digest / spec-watch misfire

- `POST /jobs/digest` and `POST /jobs/spec-watch` require `SELFHEAL_JOBS_TOKEN`
  bearer; Cloud Scheduler (or `SELFHEAL_DIGEST_SCHEDULER=inprocess`,
  `SELFHEAL_SPECWATCH_INTERVAL_SECONDS`) drives them in prod.
- Verify scheduler job auth header and that `hosted_store.ping()` is true
  (`/readyz`).

## Rollback of a bad auto-heal PR

- `POST /jobs/revert {"org_id","repo","model_name"}` opens a draft revert PR
  restoring the pre-remediation source (provenance in `autoheal_runs`).

## Deployment

See `docs/deploy-cloud-run.md` (T12).
