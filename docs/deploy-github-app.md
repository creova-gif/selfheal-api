# GitHub App + Stripe registration runbook

Credential-gated commercial setup for the hosted control plane. Code is
complete and tested — these are the account-side steps. Estimated time:
~20 minutes.

Replace `<host>` with the deployed Cloud Run URL (or custom domain) and
`<state-bucket>` per `docs/deploy-cloud-run.md`.

---

## 1. GitHub App

Create at **github.com/settings/apps → New GitHub App** (or your org's
settings). Fill in:

| Field | Value |
| --- | --- |
| GitHub App name | `Datapi SelfHeal` (slug becomes `datapi-selfheal` — must be unique) |
| Homepage URL | `https://creova-gif.github.io/selfheal-api/` |
| Callback URL (Setup URL) | `https://<host>/install/callback` |
| Webhook → Active | ✅ |
| Webhook URL | `https://<host>/webhooks/github` |
| Webhook secret | generate: `openssl rand -hex 32` |

### Permissions (Repository)

| Permission | Access | Why |
| --- | --- | --- |
| Contents | Read and write | read files, push fix branches |
| Pull requests | Read and write | open draft remediation PRs |
| Metadata | Read | mandatory, repo info |

### Subscribe to events

- **Installation**
- **Installation repositories**

(`ping` is implicit.) Drift ingestion uses `/webhooks/drift`, not the App
webhook.

### After creation — collect these

1. **App ID** — shown on the app's General settings page → `SELFHEAL_GITHUB_APP_ID`
2. **Slug** — the app URL slug → `SELFHEAL_GITHUB_APP_SLUG`
3. **Private key** — "Generate a private key" → downloads `.pem` →
   `SELFHEAL_GITHUB_APP_PRIVATE_KEY` (store the PEM *contents*, `\n`-escaped
   if needed by your secret store)
4. **Webhook secret** — the value you generated → `SELFHEAL_GITHUB_WEBHOOK_SECRET`

Store each in GCP Secret Manager per `docs/deploy-cloud-run.md` §2 and
redeploy so the env vars reach the service:

```bash
echo -n "<app-id>"        | gcloud secrets versions add github-app-id --data-file=-
echo -n "<slug>"          | gcloud secrets versions add github-app-slug --data-file=-
cat app.private-key.pem  | gcloud secrets versions add github-app-private-key --data-file=-
echo -n "<webhook-secret>"| gcloud secrets versions add github-app-webhook-secret --data-file=-
```

Reference manifest for the required shape: `deploy/github-app-manifest.json`.

### Smoke test

1. `GET https://<host>/install/link?org_id=<your-org>` with an `shk_*` key →
   returns `install_url` → open it, install the app on a test repo.
2. GitHub fires `installation.created` → check `GET /webhooks/github` got a
   `ping` (App settings → Advanced → Recent Deliveries).
3. `selfheal connect` → exchange → bind the repo; drift events then flow to
   `/console`.

---

## 2. Stripe

Dashboard: **dashboard.stripe.com**.

### Products & prices

Create two recurring prices (monthly, USD):

| Lookup key | Price | Maps to |
| --- | --- | --- |
| `pro` | $49/mo | Pro plan limits |
| `team` | $199/mo | Team plan limits |

Set **lookup_key** on each price (Billing → Product catalog → price →
edit) — the webhook resolves plan tier from `lookup_key` or
`metadata.plan`. Copy each `price_...` ID into env:

- `STRIPE_PRICE_PRO`
- `STRIPE_PRICE_TEAM`
- `STRIPE_SECRET_KEY` (`sk_live_...` or restricted key)

### Webhook endpoint

**Developers → Webhooks → Add endpoint**:

- URL: `https://<host>/webhooks/stripe`
- Events: `checkout.session.completed`,
  `customer.subscription.updated`,
  `customer.subscription.deleted`
- Copy the signing secret → `STRIPE_WEBHOOK_SECRET`
  (`SELFHEAL_STRIPE_WEBHOOK_SECRET` is accepted as an alias).

### Test

The console has a self-serve billing card (shown when `STRIPE_*` is
configured): **Upgrade to Pro/Team** and **Manage billing** buttons hit
`GET /billing/upgrade?plan=…` / `GET /billing/manage`, which redirect
into Stripe Checkout / the Billing Portal. Checkout success/cancel
return to `/console?billing=success|cancel` and render a notice banner.
Re-checkout while subscribed is guarded — it routes to the portal
instead of creating a duplicate subscription. Paid limits require an
`active`/`trialing`/`past_due` subscription status.

To exercise it in a browser: `GET /console?key=<shk_…>` exchanges the API
key for an HttpOnly SameSite=Strict session cookie (12h), then redirects
to `/console`. `selfheal connect` prints this URL. Note the key appears
in the URL once — treat it like a password and don't share the link.

API equivalents (bearer auth, JSON responses):
`POST /billing/checkout-session` `{"plan": "pro"|"team"}` →
`{checkout_url, session_id}` (409 `already_subscribed` + `portal_url` if
active), `POST /billing/portal-session` → `{portal_url}`.

---

## 3. Remaining env vars

Generate and store (per `docs/deploy-cloud-run.md` §2):

| Secret | Command |
| --- | --- |
| `selfheal-state-secret` | `openssl rand -hex 32` |
| `selfheal-jobs-token` | `openssl rand -hex 32` |
| `selfheal-webhook-secret` | `openssl rand -hex 32` |
| `anthropic-api-key` | optional — LLM patch fallback only |
| `smtp-*` | optional — email alerts |

Then `gcloud run services replace` per the deploy runbook and verify with
`selfheal doctor --deploy-url https://<host>`.
