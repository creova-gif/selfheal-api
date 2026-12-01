# Deploying SelfHeal API to Cloud Run

EXP-11/T12 runbook. Single-instance posture (eng-review D4): `maxScale: 1`,
SQLite state on a gcsfuse-mounted Cloud Storage bucket.

## Prerequisites

- `gcloud` authenticated with a project (`gcloud config set project <id>`)
- Artifact Registry or Container Registry repo for images
- A domain (optional) for the Cloud Run domain mapping

## 1. State bucket (once per environment)

```bash
gcloud storage buckets create gs://<project>-selfheal-state \
  --project=<project> --location=us-central1
```

SQLite lives at `/state/selfheal.db` on this bucket via gcsfuse.

## 2. Secrets (Secret Manager)

Create each secret (values never in the repo):

```bash
for s in selfheal-state-secret selfheal-jobs-token selfheal-webhook-secret \
         github-app-webhook-secret github-app-id github-app-private-key \
         github-app-slug stripe-secret-key stripe-webhook-secret \
         anthropic-api-key smtp-password; do
  gcloud secrets create "$s" --replication-policy=automatic
done
# then add versions, e.g.:
echo -n "$STATE_SECRET" | gcloud secrets versions add selfheal-state-secret --data-file=-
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
curl -fsS "$SELFHEAL_URL/healthz"
curl -fsS "$SELFHEAL_URL/readyz"
selfheal doctor --deploy-url "$SELFHEAL_URL"   # deploy-config check (T12)
```

`/readyz` pings the ledger, billing, and installation stores — it fails until
the gcsfuse volume is mounted and `SELFHEAL_DB_PATH` is writable.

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

## Scale-out caveat

Do **not** raise `maxScale` above 1 while state is SQLite-on-gcsfuse.
Postgres migration is the documented path to multi-instance (post-launch TODO).
