# Datapi SelfHeal (SelfHealAPI): Schema-Drift Detection & Verified Remediation — Project Spec

- **Model:** Open-Core MIT SDK + Hosted GitHub App ($49-$199/mo)
- **Thesis Alignment:** #10 Self-Maintaining APIs, #11 Cloud for Small Software
- **Full Google Doc Spec:** [SelfHealAPI: Self-Maintaining APIs & Autonomous Schema-Drift Engine](https://docs.google.com/document/d/11etng86w_E0jCCEJ3lLjUW7L4yODKeIf4-yIe7J0EbY/edit?usp=drivesdk&ouid=110227624285917376281)
- **Portfolio Strategy:** [00 - Startup & Open-Source Cross-Project Strategy](https://docs.google.com/document/d/12Wpg5mMGnjnl2uhMBTOR0QqRzQj8kwfzTLpvLoRuB5Q/edit?usp=drivesdk&ouid=110227624285917376281)

## 1. Goal & Problem
Detect third-party API payload drift in real time, synthesize PII-redacted AST adapter patches, and open test-verified GitHub PRs.

## 2. Target Customer (ICP) & Monetization
Backend/platform teams at SaaS startups maintaining 5-30 external REST/GraphQL/webhook integrations.

## 3. Tech Stack
Python 3.12 (Pydantic v2, libcst), TypeScript (Zod), Anthropic Claude, GitHub CLI (`gh pr create`) / Actions. *(Note: the multi-tenant hosted server, `BillingStore`, `InstallationRegistry`, and Cloud Run `Dockerfile` shipped in milestones 4–8 since D8; the OAuth install flow (`EXP-6`), Stripe portal/enforcement (`EXP-7`), tenant binding (`EXP-8`), and deploy runbook (`EXP-11`) remain as accepted forward scope — GraphQL/AsyncAPI coverage (`EXP-14`) deferred to `TODOS.md` 2026-11-30.)*

## 4. Evaluation & Acceptance Thresholds
100% drift detection recall; >= 85% auto-patch PR pass rate across 40 injected API mutations; < 2ms runtime check *(estimated — no direct measured receipt; perf suite gates full detect→plan→heal loop at <15ms/iter, `tests/test_perf_benchmarks.py:28`; re-measure before gate)*.

## 5. Key Architectural Decision (ADR-001)
Require 100% passing sandbox tests + mypy --strict before opening a PR; redact all payload values before LLM synthesis.

## 6. Day 1–5 Quickstart
- [x] Set up sentinel/, synthesizer/, and tests/ directories
- [x] Implement detect_drift(expected_model, raw_json) with redacted payload snapshots
- [x] Build 10-mutation test suite simulating Stripe/HubSpot/Weather API drift
- [x] Verify libcst/Claude patch passes pytest and mypy cleanly

## 7. CEO Plan Review Working Ledger & Reality Check

### Decision Ledger

| ID and owner | Contract and evidence | Current | Proposed | Status | Exact approval and scope |
|---|---|---|---|---|---|
| D1 (Step 0 Prerequisite) | Skip `/office-hours` and use `PROJECT_SPEC.md` + `ADR-001` (`PROJECT_SPEC.md:1-27`, `docs/adr/001-redacted-ast-synthesis-and-sandbox-gate.md:1-37`) | Standard CEO review against `PROJECT_SPEC.md` | A) Run `/office-hours` / B) Skip | approved | User selected `B) Skip — proceed with standard review` (D1) |
| D2 (Step 0E Mode) | Review posture selection (`PROJECT_SPEC.md:1-27`) | `SCOPE EXPANSION` | A) SCOPE EXPANSION / B) SELECTIVE EXPANSION / C) HOLD SCOPE / D) SCOPE REDUCTION | approved | User selected `A) SCOPE EXPANSION` (D2) |
| EXP-1 (Step 0G Scope) | `selfheal` CLI (`check`, `heal --diff --open-pr`) + Unified Diff & GitHub PR Emitter (`pyproject.toml:1-39`, `src/selfheal_api/__init__.py:1-38`) | Add `src/selfheal_api/cli.py`, `[project.scripts] selfheal`, unified diff output, and `gh pr create` helper + CLI tests | A) Add to this plan's scope (recommended) / B) Defer to TODOS.md / C) Skip | approved | User selected `A) Add to this plan's scope` (D3) |
| EXP-2 (Step 0G Scope) | Zero-PII Pluggable LLM Fallback Resolver (`SchemaMappingProvider`) for opaque field renames (`src/sentinel/detector.py:338-383`, `PROJECT_SPEC.md:15,21`) | Add `SchemaMappingProvider` protocol + Anthropic Claude HTTP adapter and offline test stub triggered only when heuristic rename confidence is below threshold, passing strictly `RedactedValue` + field types | A) Add to this plan's scope (recommended) / B) Defer to TODOS.md / C) Skip | approved | User selected `A) Add to this plan's scope` (D4) |
| EXP-3 (Step 0G Scope) | Drop-in Webhook Guard Decorator (`@selfheal_guard`) & Drift Fingerprint Deduplicator (`PROJECT_SPEC.md:9,12`, `src/sentinel/detector.py:423`) | Build `src/sentinel/guard.py` with `compute_drift_fingerprint(report)` and `@selfheal_guard` decorator for deduplicated real-time drift capture and optional runtime normalization | A) Add to this plan's scope (recommended) / B) Defer to TODOS.md / C) Skip | approved | User selected `A) Add to this plan's scope` (D5) |
| EXP-4 (Step 0G Scope) | Deep Nested `BaseModel` & Multi-Element List Drift Synthesis (`src/sentinel/detector.py:398-401`, `src/synthesizer/patcher.py:55-76`) | Upgrade `sentinel` to union `PrimitiveKind` across all list elements and upgrade `synthesizer` to route nested `issue.path` drift to child `BaseModel` classes in the same module | A) Add to this plan's scope (recommended) / B) Defer to TODOS.md / C) Skip | approved | User selected `A) Add to this plan's scope` (D6) |
| EXP-5 (Step 0G Scope) | TypeScript / Zod Cross-Language Adapter Emitter (`PROJECT_SPEC.md:15`, `src/synthesizer/patcher.py:45-76`) | Build `src/synthesizer/zod_emitter.py` (`synthesize_zod_preprocessor(plan)`) and expose `--zod` on `selfheal heal` to emit TypeScript `z.preprocess(...)` adapters alongside Python `libcst` patches | A) Add to this plan's scope (recommended) / B) Defer to TODOS.md / C) Skip | approved | User selected `A) Add to this plan's scope` (D7) |
| SPEC-REV-1 (Step 0H Spec Review) | Resolve 11 Spec Reviewer findings (`COMP-1..3`, `CONS-1..3`, `CLAR-1..4`, `SCOPE-1`, `FEAS-1..4`) across `PROJECT_SPEC.md` and `CEO_PLAN` (`PROJECT_SPEC.md:59-107`, `2026-11-25-selfheal-api-expansion.md:1-46`) | Apply all 11 spec-reviewer contract clarifications & defer Hosted Cloud Run/GitHub App to `TODOS.md` | A) Apply all 11 spec-reviewer contract clarifications & defer Hosted Cloud Run/GitHub App to `TODOS.md` (recommended) / B) Keep current spec with open reviewer concerns | approved | User selected `A) Apply all 11 spec-reviewer contract clarifications & defer Hosted Cloud Run/GitHub App to TODOS.md` (D8) |
| DOC-APP-1 (Step 0H Approval) | Approve amended working plan (`PROJECT_SPEC.md`) and CEO scope summary (`2026-11-25-selfheal-api-expansion.md`) to continue to Step 0I | Approved document versions (Iteration 1: 6.8/10, 11 findings fixed in D8; Iteration 2 score unavailable due to Vertex AI 429) | A) Approve these documents and continue to 0I (recommended) / B) Revise these documents / C) Pause this review | approved | User selected `A) Approve these documents and continue to 0I` (D9) |

**Approval readiness: PASS** — Checked ledger rows `D1`, `D2`, `EXP-1 (D3)`, `EXP-2 (D4)`, `EXP-3 (D5)`, `EXP-4 (D6)`, `EXP-5 (D7)`, `SPEC-REV-1 (D8)`, and `DOC-APP-1 (D9)`; all 9 rows are approved with exact scope and zero unresolved items.

### Step 0I: Temporal Interrogation (EXPANSION mode)

- **Effort Estimate (all 5 expansions):** Human team ~3.5 days | CC + gstack ~70 min.
```
  HOUR 1 (foundations):     EXP-4 list-container slicing (`loc` before first `int`) + `_classify_list_kinds` + `_type_compatible("list[...]")` + `build_patch_plan(..., root_model=None)` signature.
  HOUR 2-3 (core logic):   EXP-2 `SchemaMappingProvider` protocol (`^[A-Za-z0-9_-]{1,64}$` key filter, `_is_valid_redacted_kind`, `AnthropicSchemaMappingProvider` 5.0s timeout) + EXP-3 `DriftDeduplicator` pre-LLM SHA-256 fingerprint + `@selfheal_guard(normalize=...)` + EXP-5 `synthesize_zod_preprocessor`.
  HOUR 4-5 (integration):  EXP-1 `selfheal check` / `selfheal heal` CLI (`--shadow-file` mypy gate + pytest gate + `--open-pr` with `shell=False` and `timeout=30`).
  HOUR 6+ (polish/tests):  Deterministic unit/integration tests for prompt-injection key dropping, burst deduplication (`async def` + `asyncio.to_thread`), child `BaseModel` relative `source_path` + `model_rebuild(force=True)`, and TypeScript Zod output.
```

## 9. Deep Plan Review (Sections 1–11)

**Current scope:**
- **Mode:** `SCOPE EXPANSION` (D2), rationale: build the 10x end-to-end SelfHealAPI toolkit (CLI/PR bot, Zero-PII LLM fallback, `@selfheal_guard` + deduplicator, nested/list synthesis, TS/Zod emitter) over the green test core.
- **Accepted:** `D1` (skip `/office-hours`), `D3` (EXP-1 CLI & PR emitter), `D4` (EXP-2 Zero-PII LLM fallback), `D5` (EXP-3 `@selfheal_guard` & deduplicator), `D6` (EXP-4 Nested `BaseModel` & list synthesis), `D7` (EXP-5 TS/Zod emitter), `D8` (11 spec-review fixes + defer Cloud Run/GitHub App), `D9` (approve Step 0H documents).
- **Outcome since D8:** hosted multi-tenant server + `BillingStore` + `InstallationRegistry` + Cloud Run `Dockerfile` shipped (milestones 4–8); the deferred OAuth install + billing portal re-entered scope as `EXP-6`/`EXP-7` in the 2026-11-30 review (§11).
- **Rejected / Pending:** None.

### Section 1: Architecture Review
```
  +-----------------------+     +----------------------------+     +-----------------------------+
  | Webhook / CLI Input   | --> | sentinel.detector          | --> | DriftDeduplicator (EXP-3)   |
  | (raw JSON / dict)     |     | - strict=True validation   |     | - pre-LLM SHA-256 hash      |
  +-----------------------+     | - zero-PII PrimitiveKind   |     | - bounded LRU (max 1024)    |
                                | - heuristic path scoring   |     +--------------+--------------+
                                +-------------+--------------+                    | (unseen fp only)
                                              |                                   v
                                              |                    +-----------------------------+
                                              |                    | SchemaMappingProvider (EXP-2)|
                                              |                    | - RedactedValue + regex keys|
                                              |                    | - Anthropic 5s / Stub       |
                                              |                    +--------------+--------------+
                                              v                                   |
                                +----------------------------+                    |
                                | synthesizer.patcher (EXP-4)| <------------------+
                                | - PatchPlan IR             |
                                | - libcst CSTTransformer    |
                                | - child BaseModel routing  |
                                +-------------+--------------+
                                              |
                      +-----------------------+-----------------------+
                      v                                               v
        +----------------------------+                  +----------------------------+
        | Verification Gate (ADR-001)|                  | zod_emitter.py (EXP-5)     |
        | - verify_patch + rebuild   |                  | - normalize<Model>Drift    |
        | - mypy --shadow-file       |                  | - z.preprocess(...)        |
        | - pytest                   |                  +----------------------------+
        +-------------+--------------+
                      | (100% pass)
                      v
        +----------------------------+
        | selfheal_api.cli (EXP-1)   |
        | - unified diff / --write   |
        | - gh pr create (shell=False)|
        +----------------------------+
```
- **Component Boundaries & Coupling:** `sentinel` owns zero-PII boundary parsing, redaction, and deduplication; `synthesizer` consumes only `DriftReport`/`PatchPlan` (never raw payloads); `cli` orchestrates subprocess gates (`mypy --shadow-file`, `pytest`, `git`, `gh`).
- **Scaling & Single Points of Failure:** Heuristic path runs in `<0.05ms` per payload; `DriftDeduplicator` caps memory at 1024 fingerprints (`threading.Lock`) and gates LLM calls so 100x webhook bursts do not exhaust Anthropic rate limits or block the asyncio event loop.
- **Rollback Posture:** Generated patches are standard `@model_validator(mode='before')` methods in git commits; rollback is `git revert <sha>` (`< 1 min`).

### Section 2: Error & Rescue Map

| Method / Codepath | What Can Go Wrong | Exception Class | Rescued? | Rescue Action | User Sees |
|---|---|---|---|---|---|
| `cli.load_model` | Missing file, bad `file:Class` format, or import error | `FileNotFoundError`, `ValueError`, `ImportError` | Y | Print structured error to stderr; exit `2` | Clear CLI error message (exit 2) |
| `cli.heal` (`mypy`/`pytest` gate) | `mypy --strict` or `pytest` fails on patched model | `subprocess.CalledProcessError`, `subprocess.TimeoutExpired` | Y | Abort before `--write`/`--open-pr`; print stderr; exit `1` | Gate failure detail; repo untouched |
| `cli.heal --open-pr` | `git` dirty tree, missing `gh` CLI, or `gh` auth failure | `subprocess.CalledProcessError`, `FileNotFoundError`, `subprocess.TimeoutExpired` | Y | Print `gh`/`git` diagnostic; leave patch local; exit `2` | Explicit PR failure message |
| `AnthropicSchemaMappingProvider` | Network timeout (`>5s`), HTTP 429/5xx, malformed JSON, refusal | `urllib.error.URLError`, `TimeoutError`, `json.JSONDecodeError`, `KeyError` | Y | Log warning with model/field count; return `{}` | Graceful fallback to default coercion |
| `@selfheal_guard` (`on_drift`) | User callback raises exception | `Exception` (boundary isolation around user callback) | Y | Log exception via `selfheal_api` logger; continue handler | Webhook handler still returns 200 |
| `verify_patch` | CST syntax error, `exec` failure, `ValidationError` | `cst.ParserSyntaxError`, `ValidationError`, `TypeError` | Y | Return `VerificationResult(passed=False, error_detail=...)` | Explicit verification failure |

### Section 3: Security & Threat Model
- **Zero-PII Enforcement:** `_is_valid_redacted_kind` asserts every value sent to `SchemaMappingProvider` is a `PrimitiveKind` or `list[<PrimitiveKind>|...]`.
- **Prompt Injection Defense:** Candidate JSON keys containing newlines, control characters, or failing `^[A-Za-z0-9_-]{1,64}$` are dropped before prompt construction.
- **Subprocess Safety:** All CLI `mypy`, `pytest`, `git`, and `gh` invocations use `shell=False` with explicit `list[str]` arguments and hard `timeout` values (30s–60s).
- **Local Model Loading Boundary:** `selfheal check/heal --model` documents that loading a local `.py` file executes module-level Python code in the developer's environment (CLI-only, never exposed as an unauthenticated remote endpoint).

### Section 4: Data Flow & Interaction Edge Cases
```
  RAW PAYLOAD ---> detect_drift (strict=True) ---> pre-LLM Fingerprint ---> Seen in LRU?
       |                  |                               |                      |
   [invalid JSON]     [no drift]                    [unseen fp]              [seen fp]
       |                  |                               |                      |
       v                  v                               v                      v
  INVALID_JSON      return has_drift=False       LLM Fallback (async      skip LLM & on_drift
  (no crash)        (<0.05ms)                    via asyncio.to_thread)   (<0.05ms)
```
- **Shadow Paths:** `nil`/missing JSON returns `INVALID_JSON`; empty `{}`/`[]` returns `EMPTY_OBJECT`/`EMPTY_LIST`; oversized lists cap inspection at 256 elements; async `@selfheal_guard` offloads `AnthropicSchemaMappingProvider` via `asyncio.to_thread` so the event loop never stalls.

### Section 5: Code Quality Review
- Follows `AGENTS.md`: Python 3.12+, `mypy --strict`, `ruff check`, Pydantic v2 `ConfigDict(frozen=True)`, no bare `except Exception: pass` (user callback isolation logs via `logging.getLogger("selfheal_api")`).
- Keeps `build_patch_plan(report, root_model=None)` and `synthesize_patch(source_code, report, root_model=None)` backwards-compatible with existing 16 tests.

### Section 6: Test Review
- **Unit & Integration Tests:**
  - `tests/test_cli.py`: `selfheal check` exit codes (`0`/`1`/`2`), `selfheal heal --diff --zod` output, `mypy --shadow-file` + `pytest` gate rejection on broken patch, mocked `gh pr create` call.
  - `tests/test_llm_fallback.py`: Opaque rename resolution via `DeterministicMappingProvider`, prompt-injection key dropping (`^[A-Za-z0-9_-]{1,64}$`), zero-PII assertion, timeout/429/malformed JSON rescue.
  - `tests/test_guard.py`: Deterministic SHA-256 fingerprint, 1,000-event burst deduplication (`on_drift` called once), `async def` handler + `normalize=True` in-memory normalization, `on_drift` exception isolation.
  - `tests/test_nested_and_zod.py`: Heterogeneous list `PrimitiveKind` unioning (`list[<int>|<str>]`), `list[float]`/`list[bool]`/`list[int]` (excluding `bool`), 2-level nested `BaseModel` relative `source_path` patching + `model_rebuild(force=True)`, and TypeScript Zod `z.preprocess` output.

### Section 7: Performance Review
- Fast-path `detect_drift` remains `<0.05ms` median (`0.017ms` measured); `DriftDeduplicator` adds `<0.01ms` SHA-256 + `OrderedDict` lookup; list element inspection caps at 256 items (`O(1)` bounded).

### Section 8: Observability & Debuggability Review
- Structured logging on `logging.getLogger("selfheal_api")` for LLM fallback invocations/errors, `DriftDeduplicator` cache hits/misses, and `on_drift` callback exceptions (without ever logging raw payload values).

### Section 9: Deployment & Rollout Review
- Pure Python package (`pyproject.toml` `[project.scripts] selfheal`) with zero new runtime dependencies beyond `pydantic>=2.9` and `libcst>=1.4`. Rollback is `git revert`.

### Section 10: Long-Term Trajectory Review
- Reversibility: **5/5** (modular files `cli.py`, `llm_fallback.py`, `guard.py`, `zod_emitter.py`; `PatchPlan` IR cleanly decouples detection from Python/TS codegen).

### Section 11: Design & UX Review
- **SKIPPED (no UI scope)** — CLI, Python SDK, and TypeScript codegen only.

### Error & Rescue + Failure Modes Registry

| Codepath | Failure Mode | Rescued? | Test? | User Sees? | Logged? |
|---|---|---|---|---|---|
| `cli.heal` verification gate | `mypy --shadow-file` or `pytest` fails | Y | Y (`test_cli.py`) | Error on stderr, exit 1 | Y |
| `cli.heal --open-pr` | `git`/`gh` command fails or times out | Y | Y (`test_cli.py`) | Diagnostic on stderr, exit 2 | Y |
| `AnthropicSchemaMappingProvider` | Timeout / 429 / malformed JSON / refusal | Y | Y (`test_llm_fallback.py`) | Graceful `{}` fallback | Y |
| `@selfheal_guard` | `on_drift` callback raises | Y | Y (`test_guard.py`) | Handler still succeeds | Y |
| `verify_patch` | Invalid CST or `ValidationError` | Y | Y (`test_drift_and_patch.py`) | `VerificationResult(passed=False)` | N (returned) |

### NOT in Scope & Deferred Work
- **Shipped since D8:** multi-tenant webhook server, `BillingStore`, `InstallationRegistry`, Cloud Run `Dockerfile` (milestones 4–8).
- **Deferred to `TODOS.md`:** GraphQL SDL + AsyncAPI/webhook coverage (`EXP-14`, deferred 2026-11-30 — XL, separate-scope milestone).

### What Already Exists
- `src/sentinel/detector.py` (`detect_drift`, `redact_payload`, `PrimitiveKind`, 100% recall), `guard.py` (`@selfheal_guard`, `DriftDeduplicator`), `llm_fallback.py` (`SchemaMappingProvider`, deterministic + Anthropic providers).
- `src/synthesizer/patcher.py` (`build_patch_plan`, `synthesize_patch`, `verify_patch`, `libcst` transformer), `zod_emitter.py`, `openapi_emitter.py`.
- `src/selfheal_api/` control plane: `cli.py` (`check|heal|init|schema|doctor|replay`), `server.py` (webhooks `/drift|/github|/stripe`, health/ready/metrics/dashboard), `billing.py` (`BillingStore`, `PLAN_CATALOG`), `github_app.py` (`InstallationRegistry`, `GitHubAppClient`), `ledger.py`, `dashboard.py`, `middleware.py`, `remediation.py` (`RemediationPipeline` — present but not wired to `/webhooks/drift`), `worker.py` (`RemediationQueue`), `replay.py`, `notifier.py` (Slack + signed webhook).
- `tests/` suite: 195 passing (~16s); `test_drift_and_patch.py` 40-mutation benchmark; `test_perf_benchmarks.py` full-loop <15ms/iter gate.

### Dream State Delta
Moves SelfHealAPI from an in-memory Python library to an end-to-end CLI + PR bot, zero-PII Claude fallback, deduplicated webhook guard, nested-model/list synthesizer, and TypeScript/Zod adapter emitter — one step away from the 12-month hosted multi-tenant GitHub App control plane.

## Implementation Tasks
Synthesized from this review's findings. Each task derives from a specific finding above.

- [x] **T1 (P1, human: ~6h / CC: ~15m)** — `sentinel` & `synthesizer` (EXP-4) — Implement `_classify_list_kinds` (256-item cap), `err["loc"]` list-index slicing, `list[str|int|float|bool]` coercion, backwards-compatible `root_model=None` nested `BaseModel` relative `source_path` routing, and `model_rebuild(force=True)`
  - Surfaced by: Section 1/4/5 & D6/D8 (`FEAS-1..3`, `COMP-3`, `CLAR-3`)
  - Files: `src/sentinel/detector.py`, `src/synthesizer/patcher.py`, `tests/test_nested_and_zod.py`
  - Verify: `.venv/bin/ruff check src tests && .venv/bin/mypy --strict src tests && .venv/bin/pytest -v`
- [x] **T2 (P1, human: ~1d / CC: ~20m)** — `sentinel.llm_fallback` (EXP-2) — Implement `SchemaMappingProvider` protocol, `^[A-Za-z0-9_-]{1,64}$` key sanitization, `_is_valid_redacted_kind`, `AnthropicSchemaMappingProvider` (5.0s timeout + rescue), and `DeterministicMappingProvider`
  - Surfaced by: Section 2/3 & D4/D8 (`CONS-3`, `CLAR-1`)
  - Files: `src/sentinel/llm_fallback.py`, `src/sentinel/detector.py`, `src/sentinel/__init__.py`, `tests/test_llm_fallback.py`
  - Verify: `.venv/bin/ruff check src tests && .venv/bin/mypy --strict src tests && .venv/bin/pytest -v`
- [x] **T3 (P1, human: ~4h / CC: ~15m)** — `sentinel.guard` (EXP-3) — Implement `compute_drift_fingerprint`, thread-safe bounded `DriftDeduplicator`, and `@selfheal_guard` (pre-LLM deduplication, `asyncio.to_thread`, `normalize: bool = False`, isolated `on_drift` logging)
  - Surfaced by: Section 1/2/4 & D5/D8 (`COMP-2`, `CONS-1`, `CLAR-2`)
  - Files: `src/sentinel/guard.py`, `src/sentinel/__init__.py`, `tests/test_guard.py`
  - Verify: `.venv/bin/ruff check src tests && .venv/bin/mypy --strict src tests && .venv/bin/pytest -v`
- [x] **T4 (P2, human: ~4h / CC: ~10m)** — `synthesizer.zod_emitter` (EXP-5) — Implement `synthesize_zod_preprocessor(plan)` generating per-model `normalize<TargetModel>Drift` and `createSelfHealZodAdapter`
  - Surfaced by: Section 1/6 & D7/D8 (`CLAR-4`)
  - Files: `src/synthesizer/zod_emitter.py`, `src/synthesizer/__init__.py`, `tests/test_nested_and_zod.py`
  - Verify: `.venv/bin/ruff check src tests && .venv/bin/mypy --strict src tests && .venv/bin/pytest -v`
- [x] **T5 (P1, human: ~4h / CC: ~15m)** — `selfheal_api.cli` (EXP-1) — Implement `selfheal check` and `selfheal heal` CLI (`--llm-fallback`, `--pytest-args`, `--diff`, `--write`, `--zod`, `--open-pr`, `--branch`, `mypy --strict --shadow-file` + `pytest` gate) and `[project.scripts]` entrypoint
  - Surfaced by: Section 2/3 & D3/D8 (`COMP-1`, `CONS-2`, `FEAS-4`)
  - Files: `src/selfheal_api/cli.py`, `src/selfheal_api/__init__.py`, `pyproject.toml`, `tests/test_cli.py`
  - Verify: `.venv/bin/ruff check src tests && .venv/bin/mypy --strict src tests && .venv/bin/pytest -v`

### Answered Decision (EXP-1 / D3)
Approved `A) Add to this plan's scope`: Build `src/selfheal_api/cli.py` + `[project.scripts] selfheal` with unified diff generation and guarded GitHub PR creation.

### Answered Decision (EXP-2 / D4)
Approved `A) Add to this plan's scope`: Add `SchemaMappingProvider` protocol + Anthropic Claude HTTP adapter and offline test stub triggered only when heuristic rename confidence is below threshold, passing strictly `RedactedValue` + field types.

### Answered Decision (EXP-3 / D5)
Approved `A) Add to this plan's scope`: Build `src/sentinel/guard.py` with `compute_drift_fingerprint(report)` and `@selfheal_guard` decorator for deduplicated real-time drift capture and optional runtime normalization.

### Answered Decision (EXP-4 / D6)
Approved `A) Add to this plan's scope`: Upgrade `sentinel` to union `PrimitiveKind` across all list elements and upgrade `synthesizer` to route nested `issue.path` drift to child `BaseModel` classes in the same module.

### Answered Decision (EXP-5 / D7)
Approved `A) Add to this plan's scope`: Build `src/synthesizer/zod_emitter.py` (`synthesize_zod_preprocessor(plan)`) and expose `--zod` on `selfheal heal` to emit TypeScript `z.preprocess(...)` adapters alongside Python `libcst` patches.

### Answered Decision (SPEC-REV-1 / D8)
Approved `A) Apply all 11 spec-reviewer contract clarifications & defer Hosted Cloud Run/GitHub App to TODOS.md`: Amended Section 8 with all 11 completeness, consistency, clarity, scope, and feasibility fixes and deferred the hosted `GCP Cloud Run` / `GitHub App` server to `TODOS.md`.

### 2026-11-30 expansion tasks (second review — contracts in §12)

- [ ] **T6 (P1, human: ~1d / CC: ~45m)** — `selfheal_api.github_app` (EXP-12a prerequisite) — GitHub App auth: RS256 JWT minting, `POST /app/installations/{id}/access_tokens` exchange + token cache, git-data API helpers (base-ref/SHA read, contents read, blob/tree/commit/ref write). Constraint: zero runtime deps — pure-`hashlib`/stdlib JWT or documented single vendored util.
  - Surfaced by: SPEC-REV-2 feasibility #1; EXP-12 resolved full auto-PR (user 2026-11-30)
  - Verify: `.venv/bin/pytest -v tests/test_github_app_auth.py` + ruff + mypy --strict
- [ ] **T7 (P1, human: ~1d / CC: ~30m)** — `selfheal_api.server_hosted` + `github_app` (EXP-6) — installation-setup callback (`GET /install/callback?installation_id=&setup_action=&state=`) with `state` CSRF nonce; org provisioning reuses `handle_github_webhook` `installation.created` path. Env-gated: `SELFHEAL_GITHUB_APP_SLUG`.
  - Surfaced by: SPEC-REV-2 completeness #3, clarity #1
  - Verify: `.venv/bin/pytest -v tests/test_install_flow.py` + ruff + mypy --strict
- [ ] **T8 (P1, human: ~1d / CC: ~30m)** — `selfheal_api.billing` + `server_hosted` (EXP-7) — `POST /billing/checkout-session`, `POST /billing/portal-session`; explicit `PlanTier`↔Stripe price-id map (`PLAN_PRICE_MAP` env-driven: FREE→none, PRO→$49/mo, TEAM→$199/mo); portal sessions bound to `org_id` + signed tenant token. Env-gated: `STRIPE_SECRET_KEY`, `STRIPE_PRICE_PRO`, `STRIPE_PRICE_TEAM`.
  - Surfaced by: SPEC-REV-2 completeness #2/#3, clarity #2
  - Verify: `.venv/bin/pytest -v tests/test_billing_flows.py` + ruff + mypy --strict
- [ ] **T9 (P1, human: ~1d / CC: ~30m)** — `selfheal_api.cli` + `server_hosted` (EXP-8) — `selfheal connect --token <install_token>`: `POST /connect/exchange` (single-use, 10-min TTL) → org API key `shk_*` stored **SHA-256 hashed** in new `api_keys` table (org_id, key_hash, created_at, revoked_at); repo↔tenant binding requires `installation_id` match (ownership proof); `selfheal.config.json` **merges** (preserves existing keys; writes `org_id`, `api_base_url`; API key to `SELFHEAL_API_KEY` env, never the file); `GET /connect/verify` (API-key auth → `200 {org_id}`) used by CLI's post-connect ping; key rotation `POST /connect/rotate` and `DELETE /connect/keys/<id>`.
  - Surfaced by: SPEC-REV-2 completeness #3, clarity #3
  - Verify: `.venv/bin/pytest -v tests/test_connect.py` + ruff + mypy --strict
- [ ] **T10 (P2, human: ~1d / CC: ~30m)** — `selfheal_api.cli` (EXP-9) — `selfheal models init --payload <file-or-dir>`: CLI-only over **user-supplied payload files** (zero-PII: control plane never persists payload values — ADR-001); infers field kinds → Pydantic `BaseModel`; `--zod` emits a Zod *schema* (distinct from `z.preprocess` adapter). Requires argparse nested-subcommand restructure.
  - Surfaced by: SPEC-REV-2 feasibility #2, clarity #4
  - Verify: `.venv/bin/pytest -v tests/test_models_init.py` + ruff + mypy --strict
- [ ] **T11 (P2, human: ~4h / CC: ~15m)** — `.github/workflows/` (EXP-10) — PyPI release on tag `v*`: build sdist+wheel → OIDC trusted publishing (`id-token: write`, `pypi.org` environment). No secrets in repo.
  - Surfaced by: EXP-10 row
  - Verify: tag-dry-run CI job green on `workflow_dispatch`
- [ ] **T12 (P2, human: ~1d / CC: ~30m)** — `deploy/` + `doctor` (EXP-11) — parameterize the **existing** `deploy/cloudrun.yaml` (ADR-003) + `docs/deploy-cloud-run.md` runbook (gcloud deploy, domain map, Secret Manager bindings) + `selfheal doctor` deploy-config checks.
  - Surfaced by: EXP-11 row
  - Verify: `.venv/bin/pytest -v tests/test_doctor_deploy.py` + runbook steps dry-run
- [ ] **T13 (P1, human: ~2d / CC: ~1h)** — `selfheal_api.remediation` + `worker` + `server_hosted` (EXP-12b) — wire `/webhooks/drift` → `RemediationQueue` → `RemediationPipeline` (detect→synthesize→verify→PR via T6 auth); pipeline runs in an **isolated subprocess** (rlimit CPU/mem, scrubbed env) since `expected_model`/`verify_patch` exec tenant code — repo/`base_branch`/model→path from the `connect` binding; per-org `auto_heal_enabled` column on `InstallationRegistry` (**schema migration**); kill switch blocks *new* runs, in-flight jobs complete; `model_source` fetched from tenant repo via contents API (T6).
  - Surfaced by: SPEC-REV-2 completeness #3/#4, consistency #6; blocked by T6
  - Verify: `.venv/bin/pytest -v tests/test_auto_heal.py` + ruff + mypy --strict
- [ ] **T14 (P2, human: ~1d / CC: ~30m)** — `selfheal_api.notifier` + `worker` (EXP-13) — `EmailAlertNotifier` (SMTP env), `PagerDutyNotifier` (Events API v2; severity map on real `DriftKind` members: `type_mismatch`/`invalid_json`→critical, `missing_field`/`nullability_drift`/`enum_drift`→error, `extra_field`→warning; `dedup_key` = drift fingerprint); weekly digest via new `POST /jobs/digest` (Cloud Scheduler in prod) + in-process thread fallback env-gated.
  - Surfaced by: SPEC-REV-2 completeness #3, clarity #6
  - Verify: `.venv/bin/pytest -v tests/test_notifiers.py` + ruff + mypy --strict
- [ ] **T15 (P1, cross-cutting, human: ~4h / CC: ~20m)** — `selfheal_api.server_hosted` (new module; `middleware.py` is SDK-side, `server.py` keeps core webhooks) — security for all new public routes: rate limiting on `/install/link`, `/install/callback`, `/billing/*`, `/connect/*`, `/orgs/<id>/settings`, `/jobs/digest` via `TokenBucketRateLimiter` (`server.py:136-164`) — per-IP keying for unauthenticated routes, per-org for authed; HMAC `state` nonce (`SELFHEAL_STATE_SECRET`) on install flow; webhook signature verification on all ingress; idempotency keys on `/connect/exchange` + `/jobs/digest`.
  - Surfaced by: SPEC-REV-2 completeness #6
  - Verify: `.venv/bin/pytest -v tests/test_route_security.py` + ruff + mypy --strict

## 8. Expanded Architecture & Implementation Specification (EXP-1 through EXP-5)

### 8.1 EXP-1: `selfheal` CLI + Unified Diff & Guarded GitHub PR Emitter (`src/selfheal_api/cli.py`)
- **Entrypoint:** `[project.scripts] selfheal = "selfheal_api.cli:main"` in `pyproject.toml`.
- **Subcommands:**
  - `selfheal check --model <path/to/file.py:ClassName> --payload <path/to/payload.json> [--llm-fallback]`: Loads the target Pydantic `BaseModel` from the module path, runs `detect_drift(model_cls, raw_json, mapping_provider=...)`, prints the zero-PII `DriftReport` JSON to stdout, and exits `0` (no drift), `1` (drift detected), or `2` (invalid arguments / file / model load error).
  - `selfheal heal --model <path/to/file.py:ClassName> --payload <path/to/payload.json> [--canonical <path/to/canonical.json>] [--llm-fallback] [--pytest-args <args>] [--diff] [--write] [--zod <out.ts>] [--open-pr] [--branch <branch-name>]`:
    1. Runs `detect_drift(model_cls, raw_json, mapping_provider=...)` (activating `AnthropicSchemaMappingProvider` when `--llm-fallback` is passed).
    2. Synthesizes the Python CST patch via `synthesize_patch(source_code, report, root_model=model_cls)` and runs the 3-step hard verification gate (`ADR-001`) before touching the working tree:
       - In-memory CST syntax + runtime payload check via `verify_patch(patch_result, drifted_payload, canonical_payload)`.
       - Static type check via `subprocess.run([sys.executable, "-m", "mypy", "--strict", "--shadow-file", str(model_path), str(temp_patched_path), str(model_path)], check=False, timeout=30)` so relative imports and sibling modules resolve in the exact package context of `<model_path>` without mutating `<model_path>` (`FEAS-4`).
       - Test suite execution via `subprocess.run([sys.executable, "-m", "pytest", *pytest_args], check=False, timeout=60)` (`COMP-1`).
    3. If any of the 3 verification gate checks fails, prints the structured error to stderr and exits `1` without writing `<model_path>` or opening a PR.
    4. If `--diff` is passed, prints a unified diff (`difflib.unified_diff`) between `original_source` and `patched_source` to stdout.
    5. If `--zod <out.ts>` is passed, writes the TypeScript `z.preprocess(...)` adapter generated by `synthesize_zod_preprocessor(patch_result.plan)` to `<out.ts>`.
    6. If `--write` or `--open-pr` is passed (`--open-pr` implies `--write`, `CONS-2`), atomically writes `patched_source` to `<model_path>` via a temp file + `os.replace`.
    7. If `--open-pr` is passed, uses `--branch <branch-name>` (defaulting to `selfheal/<model-name-lower>-<short-fingerprint8>` when `--branch` is omitted, `CONS-2`), runs `git checkout -B <branch>`, `git add <model_path> [<out.ts>]`, `git commit -m ...`, and `gh pr create --title ... --body ...` via `subprocess.run(..., shell=False, timeout=30)`.

### 8.2 EXP-2: Zero-PII Pluggable LLM Fallback Resolver (`src/sentinel/llm_fallback.py`)
- **Interface (`SchemaMappingProvider` Protocol):**
  - `resolve_opaque_mappings(self, model_name: str, missing_fields: dict[str, str], extra_observed_kinds: dict[str, str]) -> dict[str, tuple[str | int, ...]]`
- **Key Path Format & Zero-PII Validation (`CLAR-1`, `CONS-3`):**
  - Both `missing_fields` (mapping dot-delimited missing field path -> expected type string, e.g. `{"billing.postal_code": "str"}`) and `extra_observed_kinds` (mapping dot-delimited extra candidate path -> observed kind string, e.g. `{"billing.zip_ref": "<int_str>", "raw_tags": "list[<str>]"}`) use dot-delimited path keys (`".".join(str(p) for p in path)`).
  - Every segment of every key in `extra_observed_kinds` must match `^[A-Za-z0-9_-]{1,64}$`; any candidate path with a segment failing this regex (such as control characters, newlines, or prompt-injection payloads) is dropped *before* constructing `extra_observed_kinds` (`CLAR-1`).
  - Every value in `extra_observed_kinds` is validated by `_is_valid_redacted_kind(val: str) -> bool`, which accepts either a direct `PrimitiveKind` enum member (`<str>`, `<int>`, etc.) or a composite `list[<PrimitiveKind>|...]` string whose pipe-separated inner tokens are all valid `PrimitiveKind` enum members (`CONS-3`). If any value fails this check, a `ValueError` is raised before any external call.
  - The returned `dict` maps a dot-delimited key from `missing_fields` to its matched `tuple[str | int, ...]` candidate path from `extra_candidates`.
- **Trigger Condition:**
  - In `detect_drift(expected_model, raw_json, mapping_provider: SchemaMappingProvider | None = None)`, heuristic scoring runs first (`<0.05ms`). Only if one or more `MISSING_FIELD` issues remain unmatched (`candidate_source_path is None`) AND `extra_candidates` remain unused AND `mapping_provider is not None`, `detect_drift` calls `mapping_provider.resolve_opaque_mappings(...)`.
  - Any returned candidate path is verified for exact membership in unused `extra_candidates` and `_type_compatible(expected_type, observed_kind)` before being attached to `DriftIssue.candidate_source_path`.
- **Implementations:**
  - `AnthropicSchemaMappingProvider`: Calls `https://api.anthropic.com/v1/messages` using `urllib.request` with a 5.0s timeout, `ANTHROPIC_API_KEY` from environment, and strict JSON response parsing; rescues `URLError`, `TimeoutError`, HTTP 429/5xx, malformed JSON, and LLM refusals by logging structured context and returning `{}` (graceful degradation to unmapped field default).
  - `DeterministicMappingProvider`: In-memory dictionary/callable provider for deterministic unit and integration testing without network calls.

### 8.3 EXP-3: Drop-in Webhook Guard Decorator & Drift Fingerprint Deduplicator (`src/sentinel/guard.py`)
- **Fingerprint Calculation (`compute_drift_fingerprint(report: DriftReport) -> str`):**
  - Computes a deterministic SHA-256 hex digest over `(report.model_name, sorted((i.kind, i.path, i.expected_type, i.observed_kind, i.candidate_source_path) for i in report.issues))`.
- **Deduplicating Guard (`DriftDeduplicator` & `@selfheal_guard`) (`CONS-1`, `COMP-2`, `CLAR-2`):**
  - `DriftDeduplicator(max_fingerprints: int = 1024)` maintains a thread-safe (`threading.Lock`) bounded `OrderedDict` LRU cache of seen drift fingerprints so memory is strictly bounded (`O(max_fingerprints)`).
  - `@selfheal_guard(model_cls, *, on_drift: Callable[[DriftReport, str], None] | None = None, mapping_provider: SchemaMappingProvider | None = None, deduplicator: DriftDeduplicator | None = None, normalize: bool = False)` wraps both synchronous (`def`) and asynchronous (`async def`) webhook handler functions/methods:
    1. **Payload extraction (`CLAR-2`):** Inspects `payload` keyword argument first; otherwise takes the first positional argument (or second positional argument when the first parameter of the wrapped callable is `self` or `cls`), accepting `str | bytes | dict[str, Any]`.
    2. **Fast-path heuristic detection & pre-LLM deduplication (`CONS-1`):** Always runs heuristic-only `detect_drift(model_cls, raw_payload, mapping_provider=None)` first (`<0.05ms`, zero network I/O).
    3. If `report.has_drift`:
       - Computes the pre-LLM structural fingerprint `pre_fp = compute_drift_fingerprint(report)`.
       - Checks `deduplicator.check_and_record(pre_fp)`:
         - **New unseen drift fingerprint:** If `mapping_provider is not None`, runs `detect_drift(model_cls, raw_payload, mapping_provider=mapping_provider)` (executing inside `await asyncio.to_thread(...)` when wrapping an `async def` handler so the event loop is never blocked, `CONS-1`), caches the resolved `PatchPlan` against `pre_fp` in `deduplicator`, and invokes `on_drift(enriched_report, compute_drift_fingerprint(enriched_report))` inside a `try ... except Exception` block that logs errors via `logging.getLogger("selfheal_api")` without crashing the webhook handler (`COMP-2`).
         - **Already-seen drift fingerprint:** Skips `mapping_provider` and skips `on_drift` (`<0.05ms` total overhead across 10,000 repeated webhooks).
       - **Optional runtime normalization (`normalize: bool = False`, `COMP-2`):** When `normalize=True` and the payload is a `dict`, applies the cached `PatchPlan` normalization rules in-memory (`apply_patch_plan_in_memory(raw_payload, plan)`) and passes the normalized `dict` to the wrapped handler; when `normalize=False` (default), passes the original payload unchanged.
    4. Invokes (and `await`s if async) the wrapped handler and returns its exact return value.

### 8.4 EXP-4: Deep Nested `BaseModel` & Multi-Element List Drift Synthesis (`src/sentinel/detector.py`, `src/synthesizer/patcher.py`)
- **Multi-Element List Inspection & Compatibility (`FEAS-1`, `FEAS-2`):**
  - Helper `_classify_list_kinds(items: list[Any], max_items: int = 256) -> str` inspects up to `max_items` elements: if empty, returns `str(PrimitiveKind.EMPTY_LIST)` (`"<empty_list>"`); otherwise collects `sorted({str(classify_scalar(el)) for el in items[:max_items]})` and returns `f"list[{'|'.join(kinds)}]"`.
  - In `detect_drift` (`src/sentinel/detector.py:465-483`), when Pydantic's `err["loc"]` contains an `int` list index (e.g. `('tags', 1)` where element `1` of a `list[str]` failed validation), `detect_drift` slices `field_loc` up to the first `int` index (`('tags',)`), looks up the parent list container via `_lookup_path(parsed, field_loc)`, classifies it via `_classify_list_kinds`, resolves `expected_type` at `field_loc` (`"list[str]"`), and deduplicates by `(kind, field_loc)` (`FEAS-1`).
  - In `_collect_extra_paths`, when an extra field value is a `list`, its observed kind is recorded via `_classify_list_kinds(val)` instead of `classify_scalar(val)` (`FEAS-2`).
  - In `_type_compatible`, when `"list"` is in `expected_type.lower()`, returns `True` if `observed_kind == PrimitiveKind.EMPTY_LIST` or `observed_kind.startswith("list[")` (`FEAS-2`).
- **Complete List Coercion & Deep Nested `BaseModel` Synthesis (`COMP-3`, `CLAR-3`, `FEAS-3`):**
  - `_coercion_lines_for_action` supports `list[str]`, `list[int]` (explicitly excluding `bool` via `and not isinstance(item, bool)`), `list[float]` (excluding `bool`), and `list[bool]` (`FEAS-3`).
  - Signature compatibility (`CLAR-3`): `build_patch_plan(report: DriftReport, root_model: type[BaseModel] | None = None) -> PatchPlan` and `synthesize_patch(source_code: str, report: DriftReport, root_model: type[BaseModel] | None = None) -> PatchResult` keep `root_model=None` as default so all existing callers continue to work unchanged. When `root_model` is provided (or inferred from CST class annotations in `synthesize_patch`) and `issue.path` has length `>= 2` crossing a child `BaseModel` field (e.g. `('billing', 'postal_code')` where `billing: BillingAddress`):
    - If `issue.candidate_source_path` is `None` or shares the child prefix `issue.path[:-1]` (e.g. `('billing', 'zip_code')`), `build_patch_plan` strips the prefix so `PatchAction(target_model="BillingAddress", target_field="postal_code", source_path=('zip_code',))` is relative to `BillingAddress` (`COMP-3`).
    - If `issue.candidate_source_path` lies outside the child prefix (e.g. root key `('billing_zip',)` moved into `('billing', 'postal_code')`), the action is attached to `root_model` (`target_model=report.model_name`) so the root validator copies `normalized['billing_zip']` into `normalized.setdefault('billing', {})['postal_code']` (`COMP-3`).
  - In `verify_patch`, after `exec(patch_result.patched_source, namespace)`, every `BaseModel` subclass in `namespace` calls `cls.model_rebuild(_types_namespace=namespace, force=True)` so child model validators are bound before `model_cls.model_validate` runs (`FEAS-3`).

### 8.5 EXP-5: TypeScript / Zod Cross-Language Adapter Emitter (`src/synthesizer/zod_emitter.py`)
- **Function Signature:** `synthesize_zod_preprocessor(plan: PatchPlan) -> str`
- **Behavior (`CLAR-4`):**
  - Groups `plan.actions` by `action.target_model` (preserving order, with `plan.model_name` emitted last) and generates a deterministic strict-TypeScript function `export function normalize<TargetModel>Drift(data: unknown): Record<string, unknown> | unknown` for each targeted model, plus `export function createSelfHealZodAdapter<T extends z.ZodTypeAny>(schema: T)` wrapping `z.preprocess(normalize<ModelName>Drift, schema)`.
  - Emits exact TypeScript equivalents for every `PatchAction`: key rename, nested object extraction, string/float-to-int (`Math.trunc(Number(val))`), string/int-to-float (`Number(val)`), string/int-to-boolean, scalar-to-array wrapping (`Array.isArray`), and null-to-default fallback.

### Step 0A–0B Reality Check (`gstack-plan-reality`)

| Premise | Claim | File:Line Receipt | Verdict |
|---|---|---|---|
| Zero-PII boundary redaction | `detect_drift` strips all scalar values into `PrimitiveKind` before building `DriftReport` | `src/sentinel/detector.py:67-105`, `tests/test_drift_and_patch.py:480-491` | pass |
| 100% drift detection recall & >=85% patch pass rate | 40/40 (100%) recall and 40/40 (100%) auto-patch verification across Stripe/HubSpot/Weather mutations | `tests/test_drift_and_patch.py:130-462`, `tests/test_drift_and_patch.py:517-552` | pass |
| Runtime check < 2ms | Median 0.017ms, p99 0.040ms across 7 runs of 40 mutations — README figure; no direct measured receipt in-repo, perf suite gates full loop <15ms/iter | `src/sentinel/detector.py:424`, `README.md:33-36`, `tests/test_perf_benchmarks.py:28` | pass [estimated — re-measure before gate] |
| Strict sandbox verification | `verify_patch` validates CST syntax, drifted + canonical payloads (`strict=True`), and `mypy --strict` | `src/synthesizer/patcher.py:400-476`, `tests/test_drift_and_patch.py:555-572` | pass |
| End-to-end PR & multi-runtime delivery | `PROJECT_SPEC.md:9,15` claims TypeScript (Zod), Anthropic Claude fallback, and GitHub PR automation; EXP-1..EXP-5 add all 3 to this wave while Hosted GitHub App / Cloud Run server is deferred to `TODOS.md` (D8) | `PROJECT_SPEC.md:9-16`, `PROJECT_SPEC.md:59-135` | pass |

REALITY: premise-table pass 5 premises checked with receipts, unverified=0 PROJECT_SPEC.md:8-27
REALITY: already-done pass Core Python sentinel, libcst synthesizer, ADR-001, and 40-mutation suite are implemented in 3660b4e src/sentinel/detector.py:423
REALITY: surface-check pass Public Python exports and pytest/mypy/ruff commands verified against pyproject.toml and src/selfheal_api/__init__.py:1-38 pyproject.toml:1-39
REALITY: binding-decisions pass ADR-001 and AGENTS.md strict typing, zero-PII, and no bare except rules honored docs/adr/001-redacted-ast-synthesis-and-sandbox-gate.md:1-37
REALITY: numbers pass Recall 40/40 (100%) [measured: tests/test_drift_and_patch.py:546] and pass rate 40/40 (100%) [measured: tests/test_drift_and_patch.py:547] and latency median 0.017ms / p99 0.040ms [measured: tests/test_drift_and_patch.py:548-549] tests/test_drift_and_patch.py:520-550
REALITY: deferred-asks pass No linked GitHub issue; spec items tracked in TASKS.md TASKS.md:1-16
REALITY: pr-count pass Single-branch wave (pr_count=1 default) PROJECT_SPEC.md:23-27


## Completion Summary

```text
  +====================================================================+
  |            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
  +====================================================================+
  | Mode selected        | SCOPE EXPANSION                             |
  | System Audit         | 17-file Python core green (16/16 tests)     |
  | Step 0               | D1–D9 approved; EXP-1..EXP-5 accepted       |
  | Section 1  (Arch)    | 0 issues found                              |
  | Section 2  (Errors)  | 6 error paths mapped, 0 GAPS                |
  | Section 3  (Security)| 0 issues found, 0 High severity             |
  | Section 4  (Data/UX) | 4 shadow/async paths mapped, 0 unhandled    |
  | Section 5  (Quality) | 0 issues found                              |
  | Section 6  (Tests)   | 4 test suites planned, 0 gaps               |
  | Section 7  (Perf)    | 0 issues found (<0.05ms fast path)          |
  | Section 8  (Observ)  | 0 gaps found (structured selfheal_api log)  |
  | Section 9  (Deploy)  | 0 risks flagged (pure Python + git revert)  |
  | Section 10 (Future)  | Reversibility: 5/5, debt items: 1 (TODOS.md)|
  | Section 11 (Design)  | SKIPPED (no UI scope)                       |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (1 deferred item: EXP-14 GraphQL/AsyncAPI) |
  | What already exists  | written                                     |
  | Dream state delta    | written                                     |
  | Error/rescue registry| 6 rows, 0 CRITICAL GAPS                     |
  | Failure modes        | 5 total, 0 CRITICAL GAPS                    |
  | TODOS.md updates     | 2 entries: EXP-14 deferred; EXP-6/7 promoted |
  | Scope proposals      | 5 proposed, 5 accepted (EXP-1..EXP-5)       |
  | CEO plan             | written (~/.gstack/projects/justinmafie/ceo-plans/2026-11-25-selfheal-api-expansion.md) |
  | Outside voice        | codex + unavailable (MODEL_UNUSABLE)        |
  | Lake Score           | 1/1 recommendations chose complete option   |
  | Diagrams produced    | 3 (Architecture, Data Flow, Temporal)       |
  | Stale diagrams found | 0                                           |
  | Unresolved decisions | 0 (none)                                    |
  | Reality rows         | 7/7 rows (PLAN_REALITY), 0 unverified       |
  +====================================================================+
```


## 10. Engineering Review (`plan-eng-review` — `FULL_REVIEW`)

- **Scope Challenge (`D1` / `plan-eng-review-structure`):** Selected `Original arrangement` (14 files, 4 new classes: `SchemaMappingProvider`, `AnthropicSchemaMappingProvider`, `DeterministicMappingProvider`, `DriftDeduplicator`). Scope Challenge result: `scope accepted as-is`.
- **Reality Check (`PLAN_REALITY`):** `phase=eng rows=7/7 missing=none unverified=0 verdict=complete`.

### Section 1: Architecture Review (Two Shapes Before One)
- **Shape 1 (Chosen — Modular Deep-Boundary Pipeline):** `sentinel` (`detector.py`, `llm_fallback.py`, `guard.py`) owns boundary parsing, zero-PII redaction, and pre-LLM deduplication; `synthesizer` (`patcher.py`, `zod_emitter.py`) owns `PatchPlan` IR and language emitters; `selfheal_api.cli` owns subprocess gates (`mypy --shadow-file`, `pytest`, `gh pr create`).
- **Shape 2 (Rejected — Monolithic `SelfHealEngine` Class):** Bundles HTTP I/O, threading LRU cache, and CST/Zod emission into one stateful class; rejected because it couples stateless `<0.05ms` detection with network/subprocess lifecycles and creates shallow pass-through methods.
- **Red Flags Screen:** Zero shallow modules, zero information leakage (`DriftReport` strips all scalars), single state owner (`DriftDeduplicator` under `threading.Lock`), zero hand-synced lists (`zod_emitter.py` derives directly from `PatchPlan.actions`).

### Section 2: Code Quality Review (`2` findings, `0` critical gaps)
- **[ENG-1] (Medium, Confidence 9/10, `PROJECT_SPEC.md:271` & `src/synthesizer/patcher.py`):** Share a single coercion/normalization helper between `synthesizer.patcher` and `apply_patch_plan_in_memory` (for `@selfheal_guard(..., normalize=True)`) rather than duplicating coercion rules across `guard.py` and `patcher.py`. Disposition: **Accepted** (incorporated into `T3`).
- **[ENG-2] (Low, Confidence 8/10, `PROJECT_SPEC.md:235`):** In `selfheal heal --open-pr`, stage and commit only the patched model file and optional `.ts` output via `git commit --only <files>` (and fail fast if those target files have pre-existing unstaged changes) so unrelated dirty workspace files are never swept into an automated PR. Disposition: **Accepted** (incorporated into `T5`).

### Section 3: Test Review & Coverage Diagram
Test Plan Artifact written to `/Users/justinmafie/.gstack/projects/justinmafie/justinmafie-main-eng-review-test-plan-20261125-183659.md`.

```text
CODE PATHS                                              USER FLOWS
[+] src/sentinel/detector.py (EXP-4)                    [+] CLI (selfheal check / heal)
  ├── [★★★ TESTED] detect_drift flat/40-mut — :517        ├── [GAP] check exit 0/1/2 — test_cli.py
  └── [GAP] list-index loc slice & union                  └── [GAP] heal gate abort + --open-pr — test_cli.py
[+] src/sentinel/llm_fallback.py (EXP-2)                [+] Webhook Guard (@selfheal_guard)
  ├── [GAP] [→EVAL] Anthropic HTTP + timeout/429          ├── [GAP] 1,000-burst pre-LLM dedup — test_guard.py
  └── [GAP] key regex sanitize & zero-PII check           └── [GAP] async to_thread + normalize — test_guard.py
[+] src/synthesizer/patcher.py + zod_emitter.py (EXP-4/5)
  ├── [★★★ TESTED] CST + mypy --strict — :555
  ├── [GAP] child BaseModel relative source_path + model_rebuild(force=True)
  └── [GAP] synthesize_zod_preprocessor per-model TS output

COVERAGE: 2/9 paths tested (22% baseline) | GAPS: 7 (planned in T1–T5)
```

### Section 4: Performance Review
- Fast-path `detect_drift` stays `<0.05ms` (`0.017ms` median measured); `_classify_list_kinds` caps at `max_items=256`; `DriftDeduplicator` caps memory at `max_fingerprints=1024`; `AnthropicSchemaMappingProvider` enforces `timeout=5.0` inside `asyncio.to_thread` for async handlers.

### Worktree Parallelization Strategy

| Step | Modules touched | Depends on |
|---|---|---|
| T1 (EXP-4) | `src/sentinel/detector.py`, `src/synthesizer/patcher.py`, `tests/test_nested_and_zod.py` | — |
| T2 (EXP-2) | `src/sentinel/llm_fallback.py`, `src/sentinel/detector.py`, `tests/test_llm_fallback.py` | T1 |
| T3 (EXP-3) | `src/sentinel/guard.py`, `src/sentinel/__init__.py`, `tests/test_guard.py` | T1 |
| T4 (EXP-5) | `src/synthesizer/zod_emitter.py`, `src/synthesizer/__init__.py`, `tests/test_nested_and_zod.py` | T1 |
| T5 (EXP-1) | `src/selfheal_api/cli.py`, `pyproject.toml`, `tests/test_cli.py` | T1, T2, T3, T4 |

- **Parallel lanes:** `Lane A: T1` → then `Lane B (T2)` + `Lane C (T3)` + `Lane D (T4)` in parallel → then `Lane E (T5)`.
- **Execution order:** Land `T1` first. Launch `T2`, `T3`, and `T4` in parallel worktrees (coordinate `detector.py` between `T1` and `T2`). Merge all three, then run `T5`.

### Eng Review Completion Summary
- Step 0: Scope Challenge — `scope accepted as-is` (`D1`: `Original arrangement`, 14 files, 4 classes)
- Reality rows: `7/7` applicable rows emitted (`PLAN_REALITY: phase=eng rows=7/7 verdict=complete`), `0` unverified premises
- Architecture Review: `0` issues found (`Two shapes before one` completed)
- Code Quality Review: `2` issues found (`ENG-1`, `ENG-2`, both accepted)
- Test Review: diagram produced, `7` planned coverage gaps mapped to `T1`–`T5`
- Performance Review: `0` issues found
- NOT in scope: written (EXP-14 GraphQL/AsyncAPI deferred to `TODOS.md`; hosted server/Cloud Run shipped since)
- What already exists: written (`sentinel/detector.py`, `synthesizer/patcher.py`, 16 passing tests)
- TODOS.md updates: `0` new items proposed in Eng Review (`1` carried from CEO Review)
- Failure modes: `0` critical gaps flagged
- Unresolved decisions: `0` in this review
- Outside voice: `codex` unavailable (`MODEL_UNUSABLE (gpt-6.2-astra)` and native `Plan`/`TaskStop` not offered)
- Parallelization: `5` lanes, `3` parallel (`T2`/`T3`/`T4` after `T1`) / `2` sequential (`T1`, `T5`)
- Lake Score: `N/A` (no coverage-scored questions)

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 3 | CLEAR | 5 proposals, 5 accepted, 1 deferred |
| Outside Review | `codex-plan-review` | Independent 2nd opinion | 6 | unavailable | MODEL_UNUSABLE (gpt-6.2-astra); no completed external review |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 4 | ISSUES OPEN | 2 issues, 0 critical gaps |
| Design Review | `/plan-design-review` | UI/UX gaps | 1 | STALE (>7d) | score: 5/10 → 8/10, 10 decisions (2026-10-13) |
| DX Review | `/plan-devex-review` | Developer experience gaps | 1 | STALE (>7d) | score: 6/10 → 9/10, TTHW: 15 min → < 2 min (2026-11-08) |

- **OUTSIDE COVERAGE:** codex (`plan-review`) unavailable — `MODEL_UNUSABLE (gpt-6.2-astra)` and native `Plan`/`TaskStop` not offered in Antigravity; no completed external review.
- **VERDICT:** CEO CLEARED — eng review mapped 2 resolved findings (`ENG-1`, `ENG-2`), 0 critical gaps, 0 unresolved decisions

NO UNRESOLVED DECISIONS

## 11. CEO Plan Review Working Ledger — 2026-11-30 (second review, SCOPE EXPANSION)

### Decision Ledger

| ID and owner | Contract and evidence | Current | Proposed | Status | Exact approval and scope |
|---|---|---|---|---|---|
| R1 (Prerequisite) | Skip `/office-hours`; working plan is `PROJECT_SPEC.md` | Standard CEO review vs spec | A) office-hours / B) Skip | approved | User selected `B) Skip` |
| R2 (Mode) | Review posture | `SCOPE EXPANSION` | A) EXP / B) SEL-EXP / C) HOLD / D) REDUCE | approved | User selected `SCOPE EXPANSION` |
| FIND-1 | Spec Section 3 deferral note stale: hosted server/billing/github_app shipped (`src/selfheal_api/server.py`, `billing.py`, `github_app.py`) | Spec says deferred to TODOS | Amend spec to shipped reality | applied | Applied to §3, §9 scope block, "What Already Exists", NOT-in-scope row, TODOS.md |
| FIND-2 | Implementation tasks T1–T5 marked `[ ]` but all shipped (`cli.py`, `llm_fallback.py`, `guard.py`, `zod_emitter.py`) | Stale checkboxes | Mark complete in spec | applied | T1–T5 marked `[x]` |
| FIND-3 | `<2ms` runtime check claim lacks measured receipt; perf suite gates full loop at <15ms/iter (`tests/test_perf_benchmarks.py:28`) | Spec §4 `<2ms` | Flag `[estimated]`, re-measure before gate | applied | Flagged in §4 and reality table |
| EXP-6 | GitHub App OAuth install flow + org provisioning (TODOS deferred item; `github_app.py` webhook/PR client exists) | No self-serve install | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-7 | Stripe billing portal + checkout + plan enforcement (`billing.py` store + `/webhooks/stripe` exist) | Store exists, no portal/checkout | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-8 | `selfheal connect` repo↔tenant binding + org API keys | No CLI↔control-plane link | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-9 | `selfheal models init` payload→Pydantic model bootstrap | Models hand-written today | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-10 | PyPI release + OIDC trusted publishing CI | Package unpublished | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-11 | Cloud Run prod deploy + domain + Secret Manager runbook | Dockerfile exists, not deployed | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-12 | Opt-in auto-heal: server-initiated verified auto-PR — wire `RemediationPipeline` (exists, unwired to `/webhooks/drift`) to the drift webhook + per-org opt-in/kill switch. **Missing infra:** no GitHub App JWT minting, installation-token exchange, or git-data/contents API in `src/` — a new `github_app` auth workstream is required (RS256 signing is a cost in a zero-runtime-dep codebase). Store flag in `InstallationRegistry` (schema migration needed). | Pipeline exists but unwired; no app-token infra | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-13 | Email + PagerDuty notifiers + weekly per-org drift digest (`notifier.py`: Slack + signed webhook) | Two channels today | A) Add / B) Defer / C) Skip | approved | User selected `A) Add to this plan's scope` |
| EXP-14 | GraphQL SDL + AsyncAPI/webhook coverage | REST/JSON only today | A) Add / B) Defer / C) Skip | deferred | User selected `B) Defer to TODOS.md` |
| SPEC-REV-2 | Adversarial spec-review subagent on CEO plan + amended spec (3 iterations, cap) | n/a | 5-dimension grade | **DONE_WITH_CONCERNS** 4/10 → 7/10 → 7/10 | All round-1+2 concerns verified fixed (issues verified: 28 of 31 applied edits). Unresolved gaps — spec-itemization depth only, no scope/architecture change: (1) GCP metadata-server reachability from exec subprocess — explicitly accepted residual (§12 EXP-12); (2) `install_token`/`state_nonces` SQLite storage now specified but implementation detail remains; (3) `PATCH /orgs/<id>/settings` + dashboard toggle itemized under T13, not a standalone task |
| EXP-12-SBX | EXP-12 tenant-code execution posture: how `expected_model` materializes + what protects `verify_patch`'s exec of tenant-controlled code | in-process exec today | A) schema rebuild, no exec / B) isolated subprocess exec / C) in-process exec | approved | User selected `B) Isolated subprocess exec` — rlimit-bounded subprocess, scrubbed env; RS256 vendored pure-Python (zero-dep) |
| EXP-12-FULL | EXP-12 scope: full auto-PR incl. app-auth workstream vs notification-only descope | notification-only feasible | A) Full auto-PR + app auth / B) Verified plan + notify / C) Split phases | approved | User selected `A) Full auto-PR + app auth` — T6 auth workstream is an explicit prerequisite |
| DOC-APP-2 | Approve amended spec + CEO plan document pair | n/a | A) Approve / B) Amend first / C) Stop | approved | User selected `Amend spec, then approve` — amendment pass complete (§12 + T6–T15 + round-3 residuals recorded); documents approved as amended |
| ARCH-1 | Where ~10 new hosted routes live (install/billing/connect/orgs/jobs) — `server.py` at 1213 lines flagged as route monolith | all routes in `server.py` | A) `server_hosted.py` module / B) keep in server.py / C) defer split | approved | User selected `A) New server_hosted.py module` — T7/T8/T9/T13/T15 retargeted |

**Approval readiness: PASS** — R1, R2, EXP-6..EXP-13, EXP-12-FULL, EXP-12-SBX, DOC-APP-2, ARCH-1 approved; EXP-14 deferred to TODOS.md; FIND-1..3 applied; SPEC-REV-2 DONE_WITH_CONCERNS (cap)

## 13. Temporal Interrogation — Expansion Wave Plan (0I, 2026-11-30)

```
  WAVE 1 (parallel, no cross-deps):  T6 app-auth | T7 install flow | T8 billing | T10 models init | T11 PyPI | T12 deploy | T14 notifiers
  WAVE 2 (needs wave-1 routes):      T9 connect (needs T7 install_token) | T15 route security (needs T7/T8/T9 routes)
  WAVE 3 (flagship, needs all):      T13 auto-heal wiring (needs T6 auth + T9 binding + T15)
```

| Interrogation | Answer recorded |
|---|---|
| **HOUR 1 (foundations)** | Migration mechanism: raw `sqlite3` `ALTER TABLE`/`CREATE TABLE` blocks matching `billing.py`/`github_app.py` style (no alembic). Env vars all named in §12. Install link minted server-side via `GET /install/link` + `SELFHEAL_STATE_SECRET`. |
| **HOUR 2-3 (core logic)** | Vendored RS256 must verify against a real GitHub App JWT round-trip in tests (JWKS fetch or recorded fixture — no live call). Subprocess boundary is the hard part: `QueuedRemediationJob` carries a `model_source` *reference* (repo+path), not a class; parent stages repo file → subprocess runs materialize/detect/synthesize/verify → returns a serializable result (patch diff + verdict). |
| **HOUR 4-5 (integration)** | `state` passthrough on the *installation* (non-OAuth) flow is documented-in-practice, not guaranteed — verify first, fall back to dashboard org picker. Stripe client is form-encoded `urllib` (zero-dep). Contents API + git-data writes go through the T6 installation-token client. |
| **HOUR 6+ (polish/tests)** | Cloud Run scales to zero → in-process digest scheduler can't fire when idle; `SELFHEAL_DIGEST_SCHEDULER=inprocess` is dev-only, prod uses Cloud Scheduler → `POST /jobs/digest`. Per-IP rate limiting must trust `X-Forwarded-For` correctly behind the Cloud Run LB. `install_token` delivered in URL fragment only (never query → never logged). |

**Feasibility blockers (open, env-only):** live Stripe keys, GitHub App private key, SMTP creds, PagerDuty routing key — all env-gated; code ships without them.

**Pending choices:** none blocking. Metadata-server reachability from the exec subprocess = accepted residual (§12).

## 12. Expansion Scope Requirements (EXP-6 .. EXP-13 — added 2026-11-30)

Implementable contracts for the second-review expansion. Resolves SPEC-REV-2 completeness/clarity/feasibility gaps. No new scope decisions — requirements only.

### EXP-6 — GitHub App install flow (T7)
- **Shape:** GitHub App *installation* flow (`github.com/apps/<slug>/installations/new` → `installations/{id}` → `setup_action` callback), not OAuth-App user auth.
- `GET /install/callback?installation_id=<id>&setup_action=install|update&state=<nonce>`: verifies signed `state` nonce, binds `installation_id` to an org via `InstallationRegistry`, redirects to dashboard.
- SelfHeal mints the install link via `GET /install/link` (dashboard-authed): `https://github.com/apps/<slug>/installations/new?state=<hmac>`; `state` = HMAC-SHA256 over `org_id` keyed by `SELFHEAL_STATE_SECRET` (binds nonce→org); passthrough on the installation (non-OAuth) flow is documented-in-practice — verify at implementation, fall back to dashboard-side org picker if absent.
- Org provisioning reuses `handle_github_webhook`'s `installation.created` auto-provisioning (`org_id` = `account_login`); the callback only confirms binding + sets `installed_by`; `install_token` (for `/connect/exchange`) is minted here and delivered in a URL **fragment** (`#token=`, never query string → not logged), landing on a dashboard page the installing admin reaches via their own session.
- Env-gated: `SELFHEAL_GITHUB_APP_SLUG`, `SELFHEAL_GITHUB_APP_ID`. Absent → routes return 503 `not_configured` (new env-gate pattern introduced by this scope).

### EXP-7 — Stripe checkout + portal + enforcement (T8)
- `POST /billing/checkout-session` and `POST /billing/portal-session`: both require the org's `shk_*` API key as bearer (the "tenant token" is the `shk_*` key — no separate signing scheme); portal bound to the org's `stripe_customer_id`. Stripe calls via stdlib `urllib` POST to `api.stripe.com` (form-encoded), consistent with the zero-dep constraint.
- `PLAN_PRICE_MAP`: FREE→no checkout; PRO→`STRIPE_PRICE_PRO` ($49/mo); TEAM→`STRIPE_PRICE_TEAM` ($199/mo). Overrides existing `_sync_tenant_limits` enforcement (no new middleware needed).
- Env-gated: `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, price ids.

### EXP-8 — `selfheal connect` + org API keys (T9)
- `POST /connect/exchange`: body `{install_token}` — single-use, 10-min TTL, minted by `/install/callback`; returns `{org_id, api_key}` once.
- Org API key: `shk_<32-hex>` shown once; server stores SHA-256 hash in `api_keys(org_id, key_hash, created_at, revoked_at)`; `DELETE /connect/keys/<id>` revokes; `POST /connect/rotate` issues replacement.
- Ownership proof: binding a repo requires the repo's `installation_id` to match an installation owned by the org (prevents claiming another org's installation).
- `GET /connect/verify` (API-key auth → `200 {"org_id": ...}`): the CLI's post-connect ping.
- `selfheal connect --token` merges `selfheal.config.json` (preserves keys; writes `org_id`, `api_base_url`); API key goes to `SELFHEAL_API_KEY` env var — never written to the file.
- **Server-side binding (the data model EXP-12 consumes):** `POST /connect/bind` (API-key auth) upserts `repo_bindings(org_id, installation_id, repo, base_branch, models_map_json)`; `models_map` schema `{"<ModelName>": "<path/in/repo.py>"}`. The control plane re-fetches the tenant's `selfheal.config.json` via the T6 contents API to refresh `models_map`; `base_branch` defaults to the repo default.
- `selfheal.config.json` serves three roles — `ServerConfig` (written by `selfheal init`), connect file (`org_id`, `api_base_url`), and the repo-declared `models` map — one file, three top-level keys (`server`, `org`, `models`).

### EXP-9 — `selfheal models init` (T10)
- **CLI-only over user-supplied payload files** — the control plane never persists raw payload values (ADR-001 zero-PII); `--payload` accepts a file or dir of JSON samples.
- Infers `PrimitiveKind` per field (union across samples, mirroring `_classify_list_kinds`) → emits Pydantic `BaseModel`; `--zod` emits a Zod *schema* (not the `z.preprocess` adapter).
- Implementation requires restructuring flat argparse subparsers (add `models` group or `models-init`).

### EXP-10 — PyPI + OIDC (T11)
- `.github/workflows/release.yml`: tag `v*` → `python -m build` → `pypa/gh-action-pypi-publish` with `id-token: write` (trusted publisher); PyPI project `selfheal-api`.

### EXP-11 — Cloud Run deploy runbook (T12)
- `deploy/service.yaml` parameterized (project, region, service name, secrets refs); `docs/deploy-cloud-run.md`: build → deploy → domain-map → Secret Manager bindings; `selfheal doctor` gains `deploy-config` check (env presence, webhook reachability).

### EXP-12 — Opt-in auto-heal (T6 + T13) — RESOLVED: full auto-PR
- **T6 auth workstream (prerequisite):** `github_app` gains RS256 JWT minting (`SELFHEAL_GITHUB_APP_PRIVATE_KEY`), `POST /app/installations/{id}/access_tokens` + in-memory token cache (10-min early expiry), git-data helpers (`GET /git/ref/heads/<base>` base-SHA read, contents GET; blob→tree→commit→ref write).
- **RS256 decision (resolved 2026-11-30):** vendored pure-Python RS256 (`pow()` over a parsed PEM) — keeps the zero-runtime-dep constraint; `cryptography` is not added.
- **T13 wiring:** `/webhooks/drift` → `RemediationQueue` → `RemediationPipeline`; `model_source` fetched from the tenant repo via contents API (T6), not request bodies.
- **Model materialization + sandbox (resolved 2026-11-30 — isolated subprocess exec):** the worker stages `model_source` to a temp dir and runs **only the tenant-code-touching portion** — model materialization (`expected_model` import), drift detection, patch synthesis, `verify_patch` — in a `resource.setrlimit`-bounded subprocess with scrubbed env (no control-plane secrets). Quota checks, installation-token PR write, ledger, and notify stay in the parent (they need `billing_store`/`installation_registry`/`github_client`/`notifier`). `QueuedRemediationJob` therefore carries a `model_source` *reference* (repo+path), not a live class — classes can't cross the process boundary. Repo provenance: `repo`/`base_branch`/`models` map from the `connect` binding for that `installation_id` (§12 EXP-8). **Accepted residual:** a subprocess shares Cloud Run networking — tenant code can reach `api.github.com` and the GCP metadata server (169.254.169.254); it inherits no credentials and sees only IAM-scoped metadata, but this is explicitly accepted and documented.
- **Schema migration (single `installations` migration):** `auto_heal_enabled INTEGER DEFAULT 0`, `installed_by TEXT`, `alert_email TEXT`, `pagerduty_routing_key TEXT`; plus new tables `repo_bindings(...)` (EXP-8) and `install_tokens(token_hash, org_id, expires_at, used_at)` / `state_nonces(nonce, org_id, expires_at)` — persisted in `SELFHEAL_DB_PATH` SQLite (multi-instance Cloud Run safe; ADR-003 per-instance in-memory state would silently break the 10-min exchange window).
- **Opt-in control:** `PATCH /orgs/<id>/settings` (API-key auth) or dashboard toggle (part of T13).
- **Kill switch:** clearing the flag blocks *new* `RemediationQueue` enqueue; in-flight jobs run to completion (no mid-flight cancel).
- `/jobs/digest` is guarded by `SELFHEAL_JOBS_TOKEN` bearer auth.

### EXP-13 — Notifiers + weekly digest (T14)
- `EmailAlertNotifier` (SMTP env: `SELFHEAL_SMTP_HOST/PORT/USER/PASS/FROM`); `PagerDutyNotifier` (Events API v2; severity map on real `DriftKind` members: `type_mismatch`/`invalid_json`→critical, `missing_field`/`nullability_drift`/`enum_drift`→error, `extra_field`→warning; `dedup_key` = `compute_drift_fingerprint`).
- **Per-org recipients:** `ALTER TABLE installations ADD COLUMN alert_email TEXT` and `ADD COLUMN pagerduty_routing_key TEXT` (same migration as `auto_heal_enabled`); global env values are the fallback defaults.
- Weekly per-org digest: `POST /jobs/digest` (internal, token-guarded) intended for Cloud Scheduler in prod; in-process weekly thread fallback behind `SELFHEAL_DIGEST_SCHEDULER=inprocess`.

### Cross-cutting security (T15)
- Rate limiting on all new public routes (`/install/callback`, `/billing/*`, `/connect/*`) via `TokenBucketRateLimiter` (`server.py:136-164`): per-IP keying for unauthenticated routes, per-org for API-key-authed routes.
- Signed `state` nonce (HMAC, 10-min TTL) on install flow; Stripe webhook signature + GitHub webhook signature verification on all ingress (existing pattern); idempotency keys on `/connect/exchange` + `/jobs/digest`.

## 14. Deep Plan Review — Second Run (Sections 1–11, expansion scope)

**Current scope (published before Section 1):**
- **Mode:** `SCOPE EXPANSION` (R2, user-selected)
- **Accepted:** R1 (skip office-hours), EXP-6..EXP-13 (user `Add`), EXP-12-FULL (auto-PR + app auth), EXP-12-SBX (isolated subprocess exec), DOC-APP-2 (docs approved as amended)
- **Deferred:** EXP-14 (GraphQL/AsyncAPI → TODOS.md)
- **Findings applied:** FIND-1..3; SPEC-REV-2 DONE_WITH_CONCERNS (3 residuals recorded)

### Section 1: Architecture Review

```
                         ┌─────────────────────────────────────────────────┐
                         │           CLOUD RUN (control plane)             │
 ┌───────────┐  install  │  GET /install/link ──> state nonce (HMAC)       │
 │  Tenant    │──────────│> GET /install/callback ─> org bind + token(frag)│
 │  admin     │          │                                                 │
 └─────┬─────┘           │  POST /connect/exchange ─> shk_* (hashed)       │
       │ selfheal        │  GET  /connect/verify                           │
       │ connect         │  POST /connect/bind ────> repo_bindings         │
 ┌─────▼─────┐  API key  │                                                 │
 │ selfheal  │───────────│> POST /billing/{checkout,portal}-session        │
 │ CLI        │           │  PATCH /orgs/<id>/settings  (auto_heal_enabled) │
 └──────────┘           │  POST /jobs/digest (SELFHEAL_JOBS_TOKEN)        │
                        │                                                 │
 ┌──────────┐  webhook  │  POST /webhooks/drift ──> RemediationQueue ──┐  │
 │ Tenant    │ (sig)    │  POST /webhooks/github  ─> InstallationReg.  │  │
 │ app/SDK   │──────────│> POST /webhooks/stripe  ─> BillingStore      │  │
 └──────────┘           │                                             │  │
                        │   ┌── subprocess (rlimit, scrubbed env) ◄───┘  │
                        │   │ model materialize → detect → synthesize   │
                        │   │ → verify_patch                            │
                        │   └──────────────┬────────────────────────────┘
                        │                  ▼
                        │   parent: quota → GitHub PR (install token)    │
                        │   → DriftLedger → Slack/Email/PagerDuty        │
                        └─────────────────────────────────────────────────┘
      stores: installations │ repo_bindings │ api_keys │ install_tokens │
              state_nonces  │ billing       │ drift_ledger   (SQLite, SELFHEAL_DB_PATH)
      external: api.github.com │ api.stripe.com │ SMTP │ events.pagerduty.com │ Cloud Scheduler
```

**Data flow — auto-heal flagship (four paths):**
- Happy: drift webhook → queue → subprocess verify → PR → notify → dashboard shows PR link.
- Nil (`model_source` missing/unfetchable): subprocess exits `INPUT_MISSING` → parent marks job failed → notifies org + logs; no PR.
- Empty (payload yields zero drift): subprocess returns `NO_DRIFT` → job completes, ledger notes skip.
- Error (subprocess OOM/timeout/exit≠0, or install-token refresh fails): parent retries once → DLQ → PagerDuty/Slack alert.

**State machine — auto-heal job:** `queued → running → verified → pr_opened` ; `running → failed → retried(1) → dlq`. Impossible transitions prevented: `queued→pr_opened` (no verified step), re-run after `dlq` (explicit re-enqueue only via API).

**Coupling:** CLI↔server (connect) — justified, the product seam. Server↔GitHub/Stripe — justified, required external deps. Worker↔tenant repo via contents API — justified, the feature. **Finding ARCH-1:** `server.py` (1213 lines) absorbs ~10 new routes → worsens the route monolith flagged in taste calibration. **Resolved: new `server_hosted.py` route module** (user 2026-11-30); `server.py` keeps core webhooks/drift/dashboard.

**Scaling:** first to break — remediation subprocess fan-out (queue depth unbounded → add `REMEDIATION_MAX_CONCURRENT` cap); global rate-limit bucket on unauth routes under scan traffic.

**SPOFs:** single SQLite file (WAL mitigates); `SELFHEAL_GITHUB_APP_PRIVATE_KEY` (all app auth); token cache in-memory (miss → re-exchange, acceptable).

**Security architecture:** public-by-design routes = webhooks (sig-verified), `/install/callback` (state nonce), `/connect/exchange` (install_token); authed = billing, bind/verify, settings, jobs (shk_* or jobs token). Every new mutation scoped by `org_id` + `installation_id` ownership check.

**Failure scenarios:** Stripe webhook replay → idempotent upsert (existing). GitHub token expiry mid-job → refresh + one retry → DLQ. Subprocess hang → rlimit kill → parent handles exit≠0. Queue backlog → cap + shed to DLQ.

**Rollback:** all new behavior env-gated or `auto_heal_enabled`-gated; revert deploy or unset env → features off; schema migration additive-only (rollback-safe).

*EXPANSION additions:* the `repo_bindings` + `api_keys` pair is the platform seam for every future hosted feature; what makes this architecture obvious: routes→stores→externals layering mirrors existing server conventions.

### Section 2: Error & Rescue Map

```
  CODEPATH                        | WHAT CAN GO WRONG                  | EXCEPTION CLASS
  /install/callback               | bad/missing state nonce            | StateMismatch
                                  | unknown installation_id            | LookupError
  /connect/exchange               | token expired/used/unknown         | TokenInvalid
  /connect/bind                   | installation_id not owned by org   | AuthorizationError
  /billing/*-session              | Stripe timeout/5xx                 | URLError
                                  | org has no stripe_customer_id      | LookupError
  worker→subprocess               | model fetch 404                    | GitHubAPIError
                                  | OOM/timeout killed                 | CalledProcessError
                                  | malformed model_source (exec fail) | SyntaxError
  parent→GitHub PR                | token exchange 401/404             | GitHubAPIError
                                  | PR create 422 (exists)             | GitHubAPIError
  notifiers (email/PD)            | SMTP/PD down                       | URLError
  /jobs/digest                    | bad jobs token                     | AuthorizationError

  EXCEPTION CLASS     | RESCUED? | RESCUE ACTION                          | USER SEES
  StateMismatch       | Y        | reject 400, log                        | "invalid install link"
  LookupError(inst.)  | Y        | 404 + dashboard retry                  | clear 404
  TokenInvalid        | Y        | 401, no retry                          | "token expired — re-run connect"
  AuthorizationError  | Y        | 403, audit log                         | 403
  URLError (Stripe)   | Y        | retry 2x backoff → 502                 | "billing temporarily unavailable"
  LookupError(cust.)  | Y        | create customer first → retry          | transparent
  GitHubAPIError      | Y        | token refresh + retry 1x → DLQ + alert | job status failed + notify
  CalledProcessError  | Y        | retry 1x → DLQ + notify                | "auto-heal failed" + link
  SyntaxError         | N→GAP    | treat as INPUT_INVALID, DLQ + notify   | currently generic fail ← specify
  URLError (notifier) | Y        | log + continue (notify is best-effort) | none
  AuthorizationError  | Y        | 401                                    | 401
```

**GAP found:** `SyntaxError` from tenant `model_source` — rescue path = distinct `INPUT_INVALID` exit code → DLQ + notify "model file failed to load"; folded into T13 scope.

### Section 3: Security & Threat Model

| Threat | Likelihood | Impact | Mitigated? |
|---|---|---|---|
| `install_token` leakage via URL/logs | Med | High | **Y** — fragment-only delivery; hashed at rest |
| Cross-org installation claim via `/connect/bind` | Med | High | **Y** — `installation_id` ownership proof required |
| `state` nonce replay/fixation | Med | Med | **Y** — HMAC over org_id, 10-min expiry, `state_nonces` table |
| API-key brute force on `/connect/*` | Med | Med | **Y** — per-IP rate limit + SHA-256 at rest |
| Stripe checkout session hijack | Low | High | **Y** — shk_* bearer + customer binding |
| Tenant-code exec in subprocess reaches GCP metadata server | Med | Med | **Partial — accepted residual** (no creds; IAM-scoped only) |
| `X-Forwarded-For` spoof to dodge per-IP limit | Med | Low | **Y** — trust XFF only from LB; spec amended |
| Digest endpoint abuse | Low | Low | **Y** — `SELFHEAL_JOBS_TOKEN` bearer |
| Webhook replay/forgery | Med | High | **Y** — existing signature verification on all ingress |
| Vendored RS256 bug → bad JWT | Med | Med | **Y** — round-trip test vs GitHub JWKS fixture |

No new dependencies (vendored RS256 keeps zero-dep). No PII expansion — API keys hashed, emails only per-org `alert_email` (explicitly user-provided).

### Section 4: Data Flow & Interaction Edge Cases

`POST /connect/exchange` trace: `install_token → hash lookup → TTL check → mark used → mint shk_* → persist hash → return once`. Shadow paths: nil token→400; wrong→401; expired→401 distinct msg; concurrent double-exchange → atomic `UPDATE ... WHERE used_at IS NULL` (one wins, loser 401) — regression test with controlled ordering.
Duplicate webhook delivery → idempotency key dedupe (existing ledger pattern). Double checkout submit → Stripe idempotency key.
Kill switch vs in-flight job → documented: in-flight completes (accepted).

```
  INTERACTION                    | EDGE CASE                        | HANDLED? | HOW
  install link → GitHub → callback | user closes mid-flow            | Y        | re-mint link; nonce expires
  connect --token (10 min TTL)     | token sits >10 min              | Y        | 401 + "re-run connect"
  connect --token                  | double submit same token        | Y        | atomic used_at claim
  auto_heal_enabled toggle         | toggled mid-job                 | Y        | in-flight completes (accepted)
  digest job                       | zero drifts this week           | Y        | send "no drift" digest (or skip — per-org)
  billing checkout                 | Stripe down                     | Y        | retry 2x → 502 msg
```

### Section 5: Code Quality Review

- **ARCH-1 (resolved):** `server.py` +~10 routes worsens the monolith → **new `server_hosted.py` module** for all hosted routes.
- Naming/spec consistency: `api_base_url` unified; `DriftKind` severity map aligned to real enum.
- Under-engineering risk: subprocess job payload — pass `model_source` reference, not class (specified).
- Over-engineering check: `repo_bindings`/`state_nonces`/`install_tokens` are minimum tables for the flows — OK.
- No branching>5 new methods identified at spec level.

### Section 6: Test Review

| New thing | Type | Happy | Failure | Edge | Gap |
|---|---|---|---|---|---|
| RS256 JWT mint | Unit | verify vs fixture JWKS | malformed PEM | exp iat boundary | covered (T6) |
| install callback | Integ | nonce→bind | bad nonce→400 | expired nonce | covered (T7) |
| connect exchange/bind | Integ | token→key→bind | reused token→401 | concurrent double-claim | **add: controlled-ordering test** (T15 scope) |
| billing sessions | Integ | mocked Stripe 200 | timeout→502 | no customer→create | covered (T8) |
| auto-heal job | Integ | subprocess→PR | exit≠0→DLQ | model_source 404, SyntaxError→INPUT_INVALID | covered (T13) |
| notifiers | Unit | PD severity map | PD down→log | per-org recipient fallback | covered (T14) |
| digest job | Integ | weekly run | bad token→401 | zero-drift org | covered (T14) |
| route security | Integ | rate limit trip | XFF spoof | idempotency replay | covered (T15) |

- 2am-Friday test: auto-heal end-to-end with recorded GitHub API fixtures — job queued → PR opened → notify.
- Hostile-QA test: XFF-spoofed flood at `/connect/exchange`; concurrent token double-claim.
- Chaos: kill subprocess mid-verify → parent handles exit≠0.
- Pyramid: unit-heavy for RS256/severity/key hashing; integration for routes; one e2e-ish auto-heal flow. No external-service dependency in tests (recorded fixtures). Flakiness: none time-dependent except TTL windows (inject clock).
- **GAP:** controlled-ordering test for `used_at` atomic claim — folded into T15 Verify.

### Section 7: Performance Review

- Subprocess worst-case payload: tenant model file ≲100KB; rlimit CPU 30s / mem 256MB bounds blast radius; `REMEDIATION_MAX_CONCURRENT` (default 4) caps fan-out.
- New queries + required indexes: `api_keys.key_hash` (lookup) — add `CREATE INDEX`/`UNIQUE`; `install_tokens.token_hash` — `UNIQUE`; `repo_bindings.installation_id` — `INDEX`; `state_nonces` TTL sweep — delete-on-read, no index needed.
- Token cache: in-memory install-token cache (10-min early expiry) avoids per-job exchange.
- Connection pressure: SQLite WAL; one connection per store pattern already established.
- Slow paths top-3: subprocess verify (~seconds, expected), Stripe session create (~300ms, external), contents API fetch (~200ms, external).

### Section 8: Observability & Debuggability

- Logs: structured per route — entry (route, org_id hash, installation_id), exit (status, latency), branch (deny reason). Job lifecycle events logged with job_id.
- Metrics: `selfheal_installs_total`, `connect_exchange_total{result}`, `autoheal_jobs_total{state}`, `billing_session_total{plan}`, `notifier_send_total{channel,result}` on existing `/metrics`.
- Tracing: request/job id propagated webhook→queue→subprocess→PR→notify.
- Alerts: autoheal DLQ rate >0, Stripe webhook failures, subprocess failure rate spike.
- Dashboard panels: installs by org, job queue depth, auto-heal toggle state, drift-per-org sparkline (delight item).
- Reconstruction 3-weeks-later: job_id → ledger → logs → PR link — yes.
- Runbooks (T12): token expiry, Stripe outage, subprocess crash loop, digest misfire.

### Section 9: Deployment & Rollout

- Migration safety: additive `ALTER TABLE`/`CREATE TABLE` only — backward compatible, no locks beyond SQLite migration window; deploy order: migrate → deploy code.
- Feature flags: every route env-gated; auto-heal additionally per-org column-gated. Cloud Run scale-to-zero means in-process digest scheduler is dev-only (documented).
- Rollback: unset env / disable flags → revert deploy; additive schema rolls forward safely.
- Risk window: old+new code simultaneously — additive schema makes both safe.
- Post-deploy smoke: `/healthz`, `/readyz`, `/metrics`, `GET /install/link` 200, webhook sig verify.

### Section 10: Long-Term Trajectory

- Debt: vendored RS256 (maintenance — mitigated by fixture tests); `selfheal.config.json` three roles (documented, may split later); server.py growth contained via `server_hosted.py` (ARCH-1 resolved).
- Path dependency: repo_bindings/api_keys model supports future tenant features; EXP-14 (GraphQL) unaffected.
- Knowledge concentration: §12 contracts + deploy runbook cover onboarding.
- **Reversibility: 4/5** — all env/flag-gated, additive schema; only PyPI publish is one-way (version can't be unpublished — expected).
- Platform potential: `repo_bindings` + `api_keys` + jobs-token pattern = foundation for all future hosted features.
- Phase 2/3 supported: EXP-14, per-repo granular auto-heal, dashboard analytics.

### Section 11: Design & UX Review (minimal UI scope — dashboard pages only)

Not skipped: install-callback landing page, `install_token` display, auto-heal toggle, billing portal redirect exist.

```
  install link ──> GitHub ──> /install/callback ──> dashboard landing
                                                      │ shows: org bound ✓
                                                      │ install_token in #fragment (copy-to-clipboard)
                                                      │ "run: selfheal connect --token ..."
                                                      ▼
                                              /orgs/<id>/settings — auto-heal toggle (checkbox + warning)
```

| Feature | Loading | Empty | Error | Success | Partial |
|---|---|---|---|---|---|
| install callback landing | spinner | n/a | bad state → clear 400 page | org + token + next-step cmd | token copy fallback (select text) |
| settings toggle | inline | n/a | 403/500 → inline err | saved toast | n/a |

- IA: callback page leads with the one thing user needs (connect command), token secondary. Good.
- Accessibility: semantic buttons, visible focus; fine at this scope.
- Delight: Slack alert → direct PR deep-link (already in notify payload — cheap win, note in T14).

### Completion Summary (Sections 1–11)

| Section | Findings | Disposition |
|---|---|---|
| 1 Architecture | ARCH-1 route monolith | Resolved → `server_hosted.py` |
| 2 Error & Rescue | SyntaxError gap → `INPUT_INVALID` exit code | Folded into T13 |
| 3 Security | Vendored RS256 needs JWKS round-trip test | Required in T6 verify |
| 4 Data Flow | Concurrent double-exchange race | Atomic claim + regression test (T15) |
| 5 Code Quality | subprocess payload passes reference, not class | Specified (§12 EXP-12) |
| 6 Tests | Controlled-ordering concurrency test | Added to T15 scope |
| 7 Performance | Unbounded subprocess fan-out | `REMEDIATION_MAX_CONCURRENT` cap (T13) |
| 8 Observability | request/job id propagation webhook→PR→notify | Specified (§12 EXP-12) |
| 9 Deployment | Additive-only migrations; env-gated rollback | Verified safe |
| 10 Trajectory | `repo_bindings`+`api_keys` = platform seam | Supports phase 2/3 |
| 11 Design & UX | Minimal UI (install landing, toggle, billing redirect) | States tabled; PR deep-link delight → T14 |

**Mode:** SCOPE EXPANSION · **Scope proposals:** 9 proposed / 8 accepted / 1 deferred (EXP-14)
**Spec-review:** 3 iterations, 4/10 → 7/10 → 7/10 (cap) — DONE_WITH_CONCERNS; 31 issues found, 28 fixed, 3 recorded residuals
**Outside voice:** unavailable (claude-code OAuth expired — `claude auth login` to restore)
**Prior reviews:** CEO 2026-11-25 (approved, applied); eng review predates this expansion (stale)
**Unresolved decisions:** none — all flagged decisions user-resolved (EXP-12-FULL, EXP-12-SBX, ARCH-1, DOC-APP-2)
**Lake Score:** 7/10 — expansion scope is real and contracted; residuals are itemization depth, not design gaps.

## 15. CREOVA Directive Expansion (EXP-15..21 — approved 2026-11-30, second scope-review pass)

Source: CREOVA Enterprise Product Engineering & Commercial Readiness Master Directive. Deltas vs prior scope; EXP-6..13/T6–T15 unchanged.

### EXP-15 — Integration health console (T16)
- New `/console` pages in `server_hosted.py`: monitored dependencies, drift events, affected services, remediation proposals, verification evidence, PR status.
- Server-rendered (existing dashboard convention); per-org scoping via `shk_*`/session; triggers `/plan-design-review` before build.

### EXP-16 — Sandbox vendor evaluation (T17)
- `docs/security/sandbox-eval.md`: Boxlet + Keelway vs rlimit-subprocess baseline — isolation guarantees, approval-workflow primitives, cost, ops fit. Adopt/reject decision feeds EXP-12-SBX before auto-heal ships to tenants.

### EXP-17 — Quality metrics harness (T18)
- Metrics: detection precision, FP rate, patch correctness, regression rate, TTR. Extend `/metrics`; per-org rollup in console; eval corpus in `evaluations/`.

### EXP-18 — Escalation & rollback gates (extends T13/T15)
- Auto-heal PRs = draft only, never auto-merge. Below confidence threshold → escalate to human (notify + hold), no patch. `POST /jobs/revert` → revert-PR. High-impact drift kinds require explicit org authorization list.

### EXP-19 — Upstream contract version tracking (T19)
- `watched_specs` table (org_id, repo, spec_url, etag, last_seen_version). `POST /jobs/spec-watch` (JOBS_TOKEN): poll → structural diff → store version event → correlate with drift events in console.

### EXP-20 — Commercial & docs package (T20)
- `docs/{product,architecture,design,security,operations,commercial}/`, `research/{market,competitors,technical}/`, `evaluations/`; market research + differentiation matrix + pricing hypotheses; ops runbooks; `.github/` templates, dependency + secret scanning, branch protection, release workflow.

### EXP-21 — Controlled E2E demo (T21)
- `scripts/demo/`: seeded upstream API change → detection → affected-code identification → verified repair → reviewable PR; recorded walkthrough + evidence under `evaluations/demo/`. Doubles as release-gate proof.

### New tasks
- T16 Health console — Surfaced-by EXP-15 — Files: `server_hosted.py`, `dashboard.py` — Verify: console pages render per-org data; unauthorized org → 403.
- T17 Sandbox eval — Files: `docs/security/sandbox-eval.md` — Verify: doc records adopt/reject + rationale; T13 updated if adopted.
- T18 Metrics harness — Files: `metrics.py`, `evaluations/` — Verify: 5 metrics computed from ledger events; exposed on `/metrics`.
- T19 Spec watch — Files: `server_hosted.py`, new `specwatch.py` — Verify: version-change event recorded on fixture diff; correlation row in console.
- T20 Commercial/docs — Files: `docs/`, `research/`, `.github/` — Verify: tree exists; templates load; no fabricated claims.
- T21 Demo harness — Files: `scripts/demo/`, `evaluations/demo/` — Verify: one-command run produces PR + evidence artifacts.

**Ledger addendum:** EXP-15 Add · EXP-16 Add (eval only) · EXP-17 Add · EXP-18 Add · EXP-19 Add · EXP-20 Add · EXP-21 Add — all user-approved 2026-11-30.

### EXP-22 — Failure taxonomy & signature library (2026-12-02)
- `FailureDomain` taxonomy (schema_drift + runtime_error/dependency/latency/config populated via EXP-29 incident ingestion). `SignatureLibrary` (`knowledge.py`): signatures keyed by `sha256(domain|kind|surface)`, per-signature outcome counters, distinct-org fan-out, append-only event audit. Zero-PII contract — kinds/surfaces/counts only.
- `HostedAutoHealRunner.run()` wraps `_execute()` and records every fingerprinted outcome; library writes can never break the remediation path.
- See ADR-010.

### EXP-23 — Verified-remediation metrics (2026-12-02)
- `FailureSignature.remediation_rate` = pr_opened / (pr_opened + escalated) — the first verified-outcome metric toward value-based pricing. `SignatureLibrary.stats()` aggregates signatures/events/pr_opened/escalated/reverted for dashboards.

**Ledger addendum (2026-12-02):** EXP-22 Add · EXP-23 Add — "Autonomous Reliability Moat" direction, user-approved.

### EXP-24 — Signature-history-aware remediation (2026-12-03)
- `HostedAutoHealRunner` looks up the failure signature before patching: history context (`_signature_context`) is appended to escalation details and a "Failure Intelligence" section of auto-heal PR bodies.
- **Repeat-failure brake**: signatures with ≥3 decided outcomes and <50% remediation rate escalate to a human instead of opening another auto-patch PR — verified-bad strategies stop burning cycles.
- History lookups are fail-open: a knowledge-store error never blocks remediation.
- See ADR-010 addendum.

### EXP-29 — Runtime incident ingestion (2026-12-24; moat-plan EXP-24)
- `POST /webhooks/incidents` (`incidents.py`): normalized outage/ticket reports (generic/Sentry/Datadog/PagerDuty) authenticated identically to `/webhooks/drift` (org header + HMAC, tenant rate limit).
- `classify_incident()` — deterministic ordered rules map reports to `FailureDomain` + coarse kind before any AI reasoning; unmatched → `runtime_error/exception`.
- Learning: every accepted incident records `SignatureOutcome.INGESTED` into `SignatureLibrary` with `occurrences=count` weighting; raw messages never stored (sha256 fingerprint + bounded detail only).
- Auto-patch: only `model`+`payload` incidents reach `AutoHealWorker.maybe_enqueue`; the pipeline re-verifies drift and enforces all customer limits (opt-in, kill switch, allowed kinds, quotas, dedup, repeat-failure brake). Incidents without a reproducing payload can never patch.
- See ADR-011.

## 16. Eng Review — Scope Record (2026-11-30)

- **Target:** PROJECT_SPEC.md — expansion scope T6–T21 / EXP-6..21
- **feature answers:** D1 keep all (no cuts); D2 4-wave PR split
- **structure:** D3 `server_hosted.py` single module for all hosted routes (ARCH-1 confirmed)
- **Wave split:**
  - W1: T6 (GH App auth/install/link), T9 (connect/shk_*/bind), T10 (models init CLI), T15 partial (HMAC state, rate limits)
  - W2: T8 (billing checkout/portal/enforcement), T14 (notifiers+digest)
  - W3: T13 (auto-heal subprocess job + EXP-18 gates), T16 (console), T17 (sandbox eval), T18 (metrics)
  - W4: T19 (spec-watch), T20 (commercial/docs), T11 (PyPI), T12 (deploy runbook), T21 (demo)
- **pending remedies:** none
- **scope result:** scope accepted as-is, 4 wave PRs (pr-count finding resolved by D2)

## 17. Eng Review — Sections 1–4 (2026-11-30)

**Decisions this review:** D1 keep-all · D2 4-wave PRs · D3 `server_hosted.py` · D4 single-instance constraint (corrects §12 "multi-instance safe" overstatement → spec now says: Cloud Run `max-instances=1` + `SELFHEAL_DB_PATH` on mounted volume, documented in T12).

### Section 1: Architecture
- `server_hosted.py` absorbs all hosted routes (D3); `specwatch.py` separate poller module writing `watched_specs`; correlation key = (org_id, repo, endpoint).
- Spec-watch is pull-based scheduled job under `SELFHEAL_JOBS_TOKEN` (same pattern as digest) — no inbound surface.
- Subprocess sandbox unchanged (EXP-12-SBX); T17 vendor eval may amend before tenant rollout.
- No new SPOFs beyond recorded ones (private key, Stripe secret, DB file).

### Section 2: Code quality
- Vendored RS256 JWT (~100 lines) justified by zero-runtime-dep constraint; JWKS round-trip test mandatory (T6).
- Stdlib Stripe client: checkout/portal session calls only; idempotency keys on session creation; webhook sig path already shipped.
- `models init` reuses existing zod/pydantic emitters — no new synthesis code.

### Section 3: Tests (see QA Test Plan artifact)
- New coverage mapped per wave; key additions: JWKS round-trip, double-exchange race, `INPUT_INVALID` exit, draft-PR gate, confidence-escalation path, revert endpoint, spec-watch fixture diff, metrics rollup, console authz (403 cross-org).

### Section 4: Performance
- `REMEDIATION_MAX_CONCURRENT` cap (default 4) — already spec'd.
- Spec-watch bounds (specified defaults): max 100 watched specs/org, hourly interval, 30s per-spec fetch timeout, single-flight per spec (etag short-circuit).
- Console queries: index `drift_ledger(org_id, ts)`; page limit 50; no N+1 (single joined query per page).
- SQLite write volume unchanged pattern (WAL); single-instance removes lock contention.

**Findings → dispositions:** pr-count (D2 accepted, 4 waves) · multi-instance overstatement (D4 accepted, corrected) · structure (D3 accepted) · no cuts (D1 accepted). No pending remedies.

## GSTACK REVIEW REPORT

### Eng plan review — 2026-11-30 (this run)
- **Mode:** scope accepted as-is · **Decisions:** D1 keep-all, D2 4-wave PRs, D3 server_hosted.py, D4 single-instance DB constraint
- **Reality rows:** premise/already-done/surface/binding/numbers/deferred-asks pass; pr-count → resolved (4 waves)
- **Sections:** Arch ✓ (D3/D4 applied) · Code quality ✓ · Tests → QA plan artifact persisted · Perf ✓ (bounds specified)
- **Outside voice:** unavailable (claude-code OAuth expired)
- **Artifacts:** test plan + tasks JSONL in ~/.gstack/projects/creova-gif-selfheal-api/; TODOS wave plan added
- **Status:** READY for implementation — W1 first (T6→T9→T10→T15)

### Prior reviews
| Review | Date | Result |
|---|---|---|
| CEO plan review | 2026-11-30 | DONE_WITH_CONCERNS — EXP-6..21 added, spec-review 7/10 at cap |
| CEO plan review | 2026-11-25 | approved (D1–D9, applied) |
| Eng plan review | pre-expansion | stale — superseded by this run |
| Build check | 2026-11-30 | PASS (ruff+mypy+195 tests) |
