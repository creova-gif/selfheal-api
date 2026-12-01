#!/usr/bin/env python3
"""EXP-21/T21 — one-command SelfHeal E2E demo.

Simulates a controlled upstream API change and runs the full closed loop:

    seeded upstream change -> drift detection -> affected-code identification
    -> verified patch -> reviewable PR artifact

Everything runs locally (no GitHub/LLM credentials required). The "consumer
repo" is a temp git repository; the reviewable PR is emitted as a branch +
commit + ``pr.diff`` + ``PR.md`` under ``evaluations/demo/<run_id>/``.

Usage (from repo root):

    .venv/bin/python scripts/demo/run_demo.py [--out evaluations/demo]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from sentinel.detector import DriftReport, detect_drift  # noqa: E402
from synthesizer.patcher import (  # noqa: E402
    synthesize_patch,
    verify_patch,
)

# The consumer repo's model file — this is the "affected code" SelfHeal finds.
CONSUMER_MODELS_PY = '''"""Consumer-side Pydantic models for the Acme billing API."""

from pydantic import BaseModel


class Invoice(BaseModel):
    id: str
    customer_email: str
    amount_cents: int
    currency: str
    paid: bool
'''

# Payload the consumer has always seen (legacy contract).
LEGACY_PAYLOAD = {
    "id": "inv_001",
    "customer_email": "ap@acme.test",
    "amount_cents": 1299,
    "currency": "usd",
    "paid": True,
}

# Seeded upstream change: `amount_cents` silently changed int -> str upstream.
DRIFTED_PAYLOAD = {
    "id": "inv_002",
    "customer_email": "ap@acme.test",
    "amount_cents": "1299",
    "currency": "usd",
    "paid": True,
}


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _load_model_class(source: str, name: str) -> type:
    namespace: dict[str, object] = {}
    exec(compile(source, "<consumer_models>", "exec"), namespace)
    return namespace[name]  # type: ignore[no-any-return]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "evaluations" / "demo",
        help="Directory for evidence artifacts",
    )
    args = parser.parse_args()

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out_dir = args.out / run_id
    out_dir.mkdir(parents=True, exist_ok=True)

    steps: list[dict[str, object]] = []

    def step(name: str, detail: object) -> None:
        steps.append({"step": name, "detail": detail})
        print(f"  [{name}] {detail}")

    print(f"SelfHeal E2E demo — run {run_id}")

    # 1. Consumer repo with the pre-change model.
    with tempfile.TemporaryDirectory(prefix="selfheal-demo-") as tmp:
        repo = Path(tmp) / "consumer-repo"
        (repo / "models").mkdir(parents=True)
        models_path = repo / "models" / "billing_models.py"
        models_path.write_text(CONSUMER_MODELS_PY)
        _git(repo.parent, "init", "-q", "consumer-repo")
        _git(repo, "config", "user.email", "demo@selfheal.local")
        _git(repo, "config", "user.name", "SelfHeal Demo")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "baseline: invoice model")
        base_sha = _git(repo, "rev-parse", "HEAD")
        step("baseline", f"consumer repo @ {base_sha[:8]}")

        # 2. Seeded upstream API change -> drift detection.
        invoice_model = _load_model_class(CONSUMER_MODELS_PY, "Invoice")
        report: DriftReport = detect_drift(invoice_model, DRIFTED_PAYLOAD)
        step(
            "detection",
            {
                "has_drift": report.has_drift,
                "kinds": sorted({str(i.kind) for i in report.issues}),
                "issues": len(report.issues),
            },
        )
        if not report.has_drift:
            print("FAIL: expected drift was not detected", file=sys.stderr)
            return 1

        # 3. Affected-code identification: drift issues -> model file.
        affected = sorted(
            {
                str(i.path[0]) if i.path else "<root>"
                for i in report.issues
            }
        )
        step("affected-code", {"model": "Invoice", "fields": affected,
                               "file": "models/billing_models.py"})

        # 4. Verified repair: synthesize + verify patch.
        patch = synthesize_patch(
            CONSUMER_MODELS_PY, report, root_model=invoice_model
        )
        verification = verify_patch(patch, DRIFTED_PAYLOAD, LEGACY_PAYLOAD)
        step(
            "repair",
            {
                "applied": patch.applied,
                "actions": len(patch.plan.actions),
                "verified": verification.passed,
            },
        )
        if not (patch.applied and verification.passed):
            print("FAIL: patch was not verified", file=sys.stderr)
            return 1

        # 5. Reviewable PR: branch + commit + diff + PR.md in the consumer repo.
        branch = "selfheal/fix-invoice-drift"
        _git(repo, "checkout", "-qb", branch)
        models_path.write_text(patch.patched_source)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "fix(models): tolerate amount_cents str")
        pr_sha = _git(repo, "rev-parse", "HEAD")
        pr_diff = _git(repo, "diff", f"{base_sha}..{branch}")

        (out_dir / "patched_models.py").write_text(patch.patched_source)
        (out_dir / "pr.diff").write_text(pr_diff + "\n")
        (out_dir / "PR.md").write_text(
            "# SelfHeal auto-repair: Invoice.amount_cents type drift\n\n"
            "## What happened\n"
            "The upstream billing API changed `amount_cents` from `int` to `str`.\n\n"
            "## Detection evidence\n"
            f"- drift kinds: {sorted({str(i.kind) for i in report.issues})}\n"
            f"- issues: {len(report.issues)}\n\n"
            "## Verification evidence\n"
            f"- patch applied: {patch.applied}\n"
            f"- drifted payload validates: {verification.drifted_payload_valid}\n"
            f"- legacy payload still validates: {verification.legacy_payload_valid}\n\n"
            "## Review\n"
            "Draft PR — human review required before merge.\n"
            f"Branch `{branch}` @ `{pr_sha[:8]}`.\n"
        )
        step(
            "pull-request",
            {"branch": branch, "sha": pr_sha[:8], "draft": True},
        )

    # 6. Evidence bundle.
    evidence = {
        "run_id": run_id,
        "duration_ms": None,
        "steps": steps,
        "drift_report": report.model_dump(mode="json"),
        "patch_plan": patch.plan.model_dump(mode="json"),
        "verification": verification.model_dump(mode="json"),
        "artifacts": [
            "patched_models.py",
            "pr.diff",
            "PR.md",
        ],
    }
    evidence_path = out_dir / "evidence.json"
    evidence_path.write_text(json.dumps(evidence, indent=2) + "\n")
    print(f"Evidence written to {evidence_path}")
    print("Demo complete: detection -> repair -> verified draft PR.")
    return 0


if __name__ == "__main__":
    t0 = time.perf_counter()
    raise SystemExit(main())
