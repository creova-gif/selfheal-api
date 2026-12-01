# Data Handling & Privacy

- **Zero-PII telemetry (ADR-001):** the detector emits redacted field *kinds*
  and paths only. Payload values are never persisted to the ledger, logs, or
  the console.
- **Tenant code boundary:** auto-heal fetches `model_source` from the tenant's
  own repository via the GitHub App and executes it only inside the
  rlimit-bounded subprocess (`src/selfheal_api/sandbox.py`). The subprocess
  env is scrubbed of control-plane secrets.
- **Accepted residual (EXP-12-SBX):** the subprocess shares the host network
  namespace — it can reach `api.github.com` and the GCP metadata server but
  holds no credentials. Documented; vendor sandbox re-evaluation triggers in
  `docs/security/sandbox-eval.md`.
- **Secrets:** GitHub App private key, Stripe secret, `SELFHEAL_JOBS_TOKEN`,
  `SELFHEAL_STATE_SECRET`, SMTP credentials — env/Secret Manager only, never
  committed; `selfheal doctor` verifies presence without printing values.
- **API keys:** `shk_*` keys stored SHA-256 hashed; shown once at issuance.
- **Retention:** `SELFHEAL_RETENTION_DAYS` (default 30) bounds ledger rows.

See `docs/THREAT_MODEL.md` for the full threat model.
