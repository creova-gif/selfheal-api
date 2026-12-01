# Sandbox Evaluation — EXP-16 / T17

**Status:** decided 2026-11-30 · **Decision:** keep rlimit-subprocess baseline; revisit vendor sandbox before multi-tenant GA
**Scope:** execution environment for untrusted, model-synthesized patch code in the auto-heal pipeline (EXP-12-SBX).

## Baseline under evaluation

`src/selfheal_api/sandbox.py` + `_sandbox_exec.py`: the patch synthesizer's output
is executed in a fresh `python -I` subprocess with `resource.setrlimit` CPU/memory
caps, a scrubbed environment, a wall-clock timeout, and a JSON-stdout protocol.
Network is **not** blocked (documented residual — the subprocess shares the
host's network namespace; on Cloud Run that means egress to the instance's
network).

Known limits of the baseline: same kernel as the server process, no seccomp/
namespace isolation, no filesystem isolation beyond cwd, network egress open.
This is a *resource-limit* sandbox, not a *security* sandbox. It is acceptable
for single-tenant/self-hosted use where the operator already trusts the code
being patched; it is **not** sufficient isolation for executing patches derived
from third-party API payloads on behalf of untrusted tenants.

## Candidates evaluated

### BoxLite Cloud (boxlite.ai) — "Boxlet" in the directive

MicroVM-per-sandbox cloud for agent code execution. Each box is a real VM with
its own Linux kernel; outbound traffic can be pinned to an allowlist; REST API
+ SDK; local runtime also available (self-hostable core).

| Dimension | Assessment |
| --- | --- |
| Isolation | Hardware microVM, own kernel — meets "not a namespace" bar |
| Approval workflow | None native; would layer on our EXP-18 gates (draft PRs, kind authorization) |
| Cost | ~$0.05/vCPU-hr + ~$0.014/GiB-hr, pay-as-you-go wallet; Starter $5/mo incl. $20 quota; Team $100/mo |
| Ops fit | Adds external network dependency + billing account; Cloud Run egress must reach boxlite.ai |
| Data flow | Model source + synthesized patch leave our infra → tenant code exposure to third party |

### Keelway (keelway.com / keel-way.com)

**Not a code-execution sandbox.** Verified 2026-11-30: Keelway is a vertical
SaaS for freight-broker carrier-email triage (AI TMS overlay, $799/mo). It has
no sandboxed execution environment or agent approval-workflow primitives
applicable to SelfHeal. Recorded as **not applicable** — likely a name
collision in the source directive. If the directive intended a different vendor
(e.g. E2B, Modal, Daytona, Fly Machines), re-run this evaluation with the
correct target before GA.

## Decision

**Reject both for v1; keep the rlimit-subprocess baseline.** Rationale:

1. SelfHeal's auto-heal executes *synthesized patches to the tenant's own model
   files*, not arbitrary agent-generated code. The input surface is bounded:
   model source fetched from the tenant's own repo + drift metadata. The
   subprocess still gets CPU/mem/time caps and a scrubbed env.
2. Vendor sandbox adds a paid external dependency and moves tenant source code
   off our infrastructure — a data-minimization regression against ADR-001.
3. EXP-18 gates (draft-only PRs, per-kind authorization, escalation, revert)
   already keep humans in the loop for anything high-impact; the sandbox only
   needs to *verify* patches, not be the sole security boundary.

**Re-evaluation triggers (any one → reopen this doc):**

- Onboarding untrusted third-party tenants who did not author the patched code.
- Auto-heal extended beyond model files (arbitrary repo edits).
- A security review finding that rlimit isolation is insufficient for the
  hosted multi-tenant posture.
- BoxLite (or equivalent) adds a self-hostable/firecracker-on-our-infra option
  that removes the data-egress objection.

## Verification notes

- Baseline sandbox behavior covered by `tests/test_auto_heal.py` (sandbox
  round-trip, INPUT_INVALID exit, timeout/kill paths).
- Vendor pricing/isolation claims above are list-price observations dated
  2026-11-30; re-verify before any adoption decision.
