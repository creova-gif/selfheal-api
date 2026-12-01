# Differentiation Matrix

| Capability | SelfHeal | oasdiff | PactFlow | FlareCanary | Bump.sh |
| --- | --- | --- | --- | --- | --- |
| Payload-driven drift detection (real traffic, no provider coordination) | ✅ | ❌ (spec-only) | ❌ (needs Pact broker + provider) | partial | ❌ |
| Zero-PII redacted telemetry | ✅ | n/a | ❌ | ❌ | n/a |
| Patch synthesis (Pydantic/Zod/OpenAPI) | ✅ | ❌ | ❌ | announced, unshipped | ❌ |
| Patch verification before PR | ✅ | ❌ | ❌ | ❌ | ❌ |
| Reviewable draft PR workflow | ✅ | ❌ | ❌ | ❌ | ❌ |
| Human-approval gates (kind auth, escalation, revert) | ✅ | n/a | partial | ❌ | n/a |
| Upstream spec version tracking | ✅ (spec-watch) | partial | ✅ | partial | ✅ |
| Self-hostable / OSS core | ✅ | ✅ | ❌ | ❌ | partial |

**Claim discipline:** rows reflect verified implementation in this repo or
publicly documented competitor capability as of 2026-11-30. "announced,
unshipped" = vendor marketing only.
