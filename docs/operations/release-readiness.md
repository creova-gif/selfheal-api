# Release Readiness Assessment — v0.3.0

Date: 2026-12-01 · HEAD: `3874316` · Status: **release candidate — credential-gated launch**

This document distinguishes verified implementation from planned functionality
and lists the external-account steps that remain before public launch.

## Verified locally (evidence-backed)

| Area | Evidence |
| --- | --- |
| Detection engine | 40/40 mutation benchmark, 100% recall + verification pass (`tests/test_drift_and_patch.py`) |
| Zero-PII boundary | `PrimitiveKind` redaction; LLM fallback receives structure only |
| Verified remediation | `verify_patch` + `mypy --strict --shadow-file` + `pytest` gate; sandboxed subprocess for hosted auto-heal |
| Hosted control plane | GitHub App auth (RS256 JWT), install flow, `shk_*` keys, repo bindings, Stripe billing, notifiers, digest, spec-watch, `/jobs/revert` |
| Safety gates | Draft-only PRs, high-impact kind authorization, escalation on low confidence, revert PRs |
| Console + metrics | `/console` per-org health console; precision/FP/patch-correctness/regression/TTR on `/metrics` |
| Quality gates | ruff + mypy --strict + **295 tests** green at HEAD |
| Packaging | `uv build` → wheel + sdist; wheel installs on Python 3.12; `selfheal 0.3.0` + `doctor --json` pass in clean venv |
| E2E demo | `scripts/demo/run.sh` produces detection → verified patch → draft-PR artifact + `evidence.json` |
| Repo hygiene | CI matrix, dependabot, CODEOWNERS, PR/issue templates, SECURITY.md, LICENSE (MIT) |

## Credential-gated (code complete, needs external accounts)

| Step | Where | Blocks |
| --- | --- | --- |
| ~~PyPI trusted publisher~~ | **DONE 2026-12-01** — `datapi-selfheal 0.3.0` published via OIDC trusted publishing (pending publisher: Jay15 / creova-gif / selfheal-api / release.yml / pypi). Verified `pip install datapi-selfheal` → `selfheal 0.3.0` in clean venv. | — |
| ~~GitHub Pages~~ | **DONE 2026-12-01** — live at https://creova-gif.github.io/selfheal-api/ (DataPI-branded landing) | — |
| GitHub App + Stripe | Register per `docs/deploy-github-app.md` (exact fields, permissions, events, secret names); set `SELFHEAL_GITHUB_APP_*` / `STRIPE_*` secrets | Hosted install flow + auto-heal PRs + billing |
| GCP Cloud Run | Project + secrets + `deploy/cloudrun.yaml` per `docs/deploy-cloud-run.md` | Hosted deployment |
| Custom domain (optional) | DNS + domain mapping | `SELFHEAL_PUBLIC_BASE_URL` |

## Known limitations (honest)

- **`maxScale=1` by default**: schedulers are lease-elected and hosted-route rate limits are DB-shared; the per-tenant plan RPM limiter (`TokenBucketRateLimiter`) remains in-memory — per-instance quotas until a shared bucket lands.
- **Auto-heal PRs are drafts** — by design; human merge required.
- **Sandbox** is rlimit-subprocess isolation (evaluated vs Boxlet/Keelway in `docs/security/sandbox-eval.md`); not a VM-grade boundary.
- **GraphQL/AsyncAPI drift** not covered (EXP-14 deferred).
- **LLM fallback** requires `ANTHROPIC_API_KEY`; deterministic provider covers offline use.

## Launch sequence

1. ~~Enable GitHub Pages~~ **DONE** — live at https://creova-gif.github.io/selfheal-api/
2. ~~PyPI pending publisher + tag~~ **DONE** — `datapi-selfheal 0.3.0` on PyPI
3. Register the GitHub App + Stripe per `docs/deploy-github-app.md`; populate Secret Manager per `docs/deploy-cloud-run.md`.
4. Deploy to Cloud Run; run `selfheal doctor --deploy-url <url>`.
5. Configure Stripe products/prices; run one paid test checkout.
6. Dogfood: install the App on a real repo, trigger a drift event, verify draft PR + console evidence.
