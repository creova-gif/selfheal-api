# ADR-010: Failure-signature knowledge library
- **Status:** Accepted
- **Owner:** Justin Mafie

## Context

The "Autonomous Reliability Moat" direction requires SelfHeal to
accumulate *failure intelligence*: which failure shapes recur across
tenants and which remediation strategies actually worked. Detection and
patch synthesis alone are replicable; the compounding record of
diagnosed failures → verified outcomes is the defensible asset
(EXP-22/EXP-23 in PROJECT_SPEC).

## Decision

Add `src/selfheal_api/knowledge.py` — a `SignatureLibrary` store on the
same `Database` dialect wrapper as the other control-plane stores
(SQLite for local/tests, Postgres for hosted). Three tables:

- `failure_signatures` — aggregated counters keyed by
  `sha256(domain|kind|surface)[:24]`: occurrences, pr_opened,
  escalated, github_error, sandbox_error, reverted, first/last seen.
- `signature_orgs` — distinct-org fan-out per signature (the
  cross-tenant recurrence signal).
- `signature_events` — append-only audit trail (org, repo, model,
  fingerprint, outcome, bounded detail).

`HostedAutoHealRunner.run()` is now a thin wrapper over `_execute()`
that feeds every fingerprinted outcome into the library. Signature
writes are wrapped in try/except so knowledge recording can never break
the remediation path. Signatures store kinds, surfaces, counts, and
outcomes only — never payloads, secrets, or PII (same zero-PII
contract as the drift ledger).

## Consequences

- `AutoHealOutcome` gained `issue_kinds` so the library can derive the
  kind dimension from the diagnosed issue set.
- The taxonomy starts with `FailureDomain.SCHEMA_DRIFT` populated;
  runtime/dependency/latency/config domains are reserved for incident
  ingestion (EXP-24).
- `remediation_rate` (pr_opened / decided outcomes) is the first
  value-based metric toward verified-reliability pricing.
- Cross-tenant aggregation is opt-in by construction: signatures
  anonymize org identity to a count; raw events retain org_id for
  tenant-scoped audit only.
