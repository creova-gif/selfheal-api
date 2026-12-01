# Commercialization

## Positioning

"Verified API maintenance": detect upstream schema drift, synthesize a patch,
verify it, and hand the customer a reviewable draft PR. Detection is
commoditized; the closed detect→verify→PR loop is the differentiator
(see `research/competitors/differentiation-matrix.md`).

## Pricing hypotheses (not yet validated)

| Tier | Price | Includes |
| --- | --- | --- |
| OSS SDK | free (PyPI) | detect/heal/init locally, no hosted control plane |
| Team | ~$49/mo | hosted control plane, 5 repo bindings, auto-heal draft PRs, console, email alerts |
| Scale | ~$199/mo | unlimited bindings, Slack/PagerDuty, spec-watch, priority support |

Hypotheses only — validate with design partners before publishing rate cards.
Entitlements map to `BillingStore` plan limits (`billing.py`).

## Packaging

- Independently installable: `pip install datapi-selfheal` (PyPI, T11).
- Integrated Datapi capability: hosted control plane is the same codebase —
  `selfheal-server` binary.

## Go-to-market notes

- Wedge: developers already hitting third-party drift pain; OSS SDK funnels
  into hosted install (`/install/link` → GitHub App → `selfheal connect`).
- Proof assets: `evaluations/demo/` controlled-change walkthrough (T21).
- Compliance posture: do not claim SOC 2/enterprise readiness until verified;
  current state is private-beta grade.
