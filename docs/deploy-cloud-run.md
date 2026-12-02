# Deploying SelfHeal API to Cloud Run

EXP-11/T12 runbook. `maxScale: 1` by default (in-memory rate limiters are
per-instance); schedulers are lease-elected via Postgres so scale-out is
safe once a shared limiter lands. Control-plane state lives in Postgres
via `SELFHEAL_DATABASE_URL` (Neon, Supabase, RDS, or any
`postgresql://` endpoint). SQLite remains the zero-config local default.

## Prerequisites

- `gcloud` authenticated with a project (`gcloud config set project <id>`)
- Artifact Registry or Container Registry repo for images
- A Postgres database (Neon free tier works: create project → copy the
  pooled connection string)
- A domain (optional) for the Cloud Run domain mapping

## 1. Database (once per environment)

Create a Neon project (console.neon.tech) or Supabase project, then copy
the connection string — it becomes the `database-url` secret in step 2.
Schema is created automatically on first boot (`CREATE TABLE IF NOT
EXISTS`); no migration step is required for a fresh deploy.

## 2. Secrets (Secret Manager)

Create each secret (values never in the repo):

```bash
for s in selfheal-state-secret selfheal-jobs-token selfheal-webhook-secret \
         github-app-webhook-secret github-app-id github-app-private-key \
         github-app-slug stripe-secret-key stripe-webhook-secret \
         database-url anthropic-api-key smtp-password; do
  gcloud secrets create "$s" --replication-policy=automatic
done
# then add versions, e.g.:
echo -n "$STATE_SECRET" | gcloud secrets versions add selfheal-state-secret --data-file=-
echo -n "postgresql://user:pass@host/db?sslmode=require" \
  | gcloud secrets versions add database-url --data-file=-
```

Grant the Cloud Run service account `roles/secretmanager.secretAccessor` on
each secret.

## 3. Build & push image

```bash
gcloud builds submit --tag gcr.io/<project>/selfheal-api:$(git describe --tags)
```

## 4. Deploy

```bash
sed -e "s/PROJECT_ID/<project>/g" deploy/cloudrun.yaml > /tmp/selfheal-deploy.yaml
gcloud run services replace /tmp/selfheal-deploy.yaml --region=us-central1
```

## 5. Verify

```bash
SELFHEAL_URL=$(gcloud run services describe selfheal-api \
  --region=us-central1 --format='value(status.url)')
curl -fsS "$SELFHEAL_URL/livez"
curl -fsS "$SELFHEAL_URL/readyz"
selfheal doctor --deploy-url "$SELFHEAL_URL"   # deploy-config check (T12)
```

> **Note on `/healthz`:** Cloud Run's edge intercepts the literal path
> `/healthz` on `*.run.app` URLs and returns its own 404 before the request
> reaches the app — this is platform behavior, not an app bug (verified:
> `/Healthz`, `/healthz.json`, and `/api/healthz` all reach the app normally).
> Use `/livez` or `/readyz` for public uptime checks on Cloud Run;
> `/healthz` still works for direct container access and non-GCP hosts.
> `selfheal doctor --deploy-url` probes all three paths automatically.

`/readyz` pings the ledger, billing, and installation stores — it fails until
`SELFHEAL_DATABASE_URL` is reachable (Postgres on Neon/Supabase/RDS) or, when
unset, the SQLite path is writable.

## 6. Domain mapping (optional)

```bash
gcloud beta run domain-mappings create \
  --service selfheal-api --domain selfheal-api.example.com \
  --region=us-central1
# then update SELFHEAL_PUBLIC_BASE_URL to the custom domain and redeploy
```

## 7. GitHub App webhook

Point the App's webhook to `https://<host>/webhooks/github` with secret
`GITHUB_APP_WEBHOOK_SECRET`. Drift webhooks go to `/webhooks/drift`.

## 8. Schedulers (hosted jobs)

`POST /jobs/digest` and `POST /jobs/spec-watch` are guarded by
`SELFHEAL_JOBS_TOKEN`. Create Cloud Scheduler jobs with an
`Authorization: Bearer $SELFHEAL_JOBS_TOKEN` header, or run in-process:

```bash
SELFHEAL_DIGEST_SCHEDULER=inprocess SELFHEAL_DIGEST_INTERVAL_SECONDS=604800
SELFHEAL_SPECWATCH_INTERVAL_SECONDS=3600
```

## Scale-out

State is Postgres; schedulers self-elect via `scheduler_leases` and
hosted-route rate limits share `rate_counters` — both safe through
transaction-mode poolers. `maxScale` stays at 1 in the shipped manifest
because the per-tenant `TokenBucketRateLimiter` (plan RPM quotas) is
still in-memory: raising it makes RPM limits per-instance until a
shared bucket lands.
