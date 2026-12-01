# Market Landscape (researched 2026-11-30)

## Detection is commoditized

| Tool | What it does | Gap vs SelfHeal |
| --- | --- | --- |
| oasdiff | OpenAPI diff, free/OSS, 1M+ downloads | diff only; no payload-driven detection, no patch |
| PactFlow Drift | spec conformance + AI spec drift (launched 2026-03) | requires consumer-driven contracts *with provider coordination* — structurally can't cover third-party APIs |
| Pact (OSS) | consumer-driven contract testing | same coordination requirement; third parties won't publish Pact interactions |
| FlareCanary | API monitoring + "Fixer" shim announced | Fixer still unshipped as of Nov 2026 |
| Bump.sh / SpecShield / ParityDiff | spec diffing/monitoring | detection only |

## The open niche

Verified auto-remediation: detect → synthesize → verify → reviewable PR.
No competitor ships the full closed loop. SelfHeal's moat is the verified
patch pipeline (libcst PatchPlan IR + `verify_patch`) plus zero-config
Pydantic-model onboarding.

## Target segments

1. Platform teams consuming paid third-party APIs (Stripe-class webhooks).
2. Indie/small teams wanting `pip install` drift safety.
3. Enterprises needing audit trail + human-approval gates (EXP-18).

Sources: competitor docs/pages reviewed during CEO scope review
(2026-11-30); figures are directional, re-verify before external use.
