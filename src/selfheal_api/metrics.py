"""EXP-17/T18 — SelfHeal quality metrics.

Five metrics required by the CREOVA directive:

- **detection precision** — of payloads flagged as drift, fraction that were
  truly drift (computed offline over the labeled eval corpus in
  ``evaluations/``; see ``run_detection_eval``).
- **false-positive rate** — fraction of clean payloads flagged as drift.
- **patch correctness** — fraction of auto-heal runs whose synthesized patch
  verified and produced a PR (``pr_opened`` / decided runs).
- **regression rate** — fraction of opened remediation PRs later reverted.
- **time-to-remediation (TTR)** — mean seconds from drift event to opened PR.

Remediation metrics are computed from ``autoheal_runs`` provenance rows joined
against ``drift_ledger`` events; detection metrics come from the labeled
corpus so they never conflate unlabeled production traffic with ground truth.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from sentinel.detector import detect_drift


class DetectionEvalResult(BaseModel, frozen=True):
    """Aggregate detection scores over a labeled corpus."""

    total: int
    true_positives: int
    false_positives: int
    false_negatives: int
    true_negatives: int
    precision: float
    recall: float
    false_positive_rate: float


class RemediationMetrics(BaseModel, frozen=True):
    """Per-org (or global) remediation quality rollup."""

    runs_total: int = 0
    pr_opened: int = 0
    escalated: int = 0
    failed: int = 0
    reverted: int = 0
    patch_correctness: float | None = None
    regression_rate: float | None = None
    ttr_seconds_mean: float | None = None
    ttr_samples: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "runs_total": self.runs_total,
            "pr_opened": self.pr_opened,
            "escalated": self.escalated,
            "failed": self.failed,
            "reverted": self.reverted,
            "patch_correctness": self.patch_correctness,
            "regression_rate": self.regression_rate,
            "ttr_seconds_mean": self.ttr_seconds_mean,
            "ttr_samples": self.ttr_samples,
        }


def run_detection_eval(
    model_cls: type[BaseModel],
    samples: Iterable[dict[str, Any]],
) -> DetectionEvalResult:
    """Score ``detect_drift`` against labeled samples.

    Each sample: ``{"expect_drift": bool, "payload": <json-able>}``.
    Payloads may be dicts or raw strings (raw strings exercise the
    invalid-JSON path).
    """
    tp = fp = fn = tn = 0
    for sample in samples:
        expected = bool(sample.get("expect_drift"))
        payload = sample.get("payload")
        if payload is None:
            raise ValueError("eval sample missing 'payload'")
        report = detect_drift(model_cls, payload)
        observed = bool(report.has_drift)
        if observed and expected:
            tp += 1
        elif observed and not expected:
            fp += 1
        elif not observed and expected:
            fn += 1
        else:
            tn += 1
    total = tp + fp + fn + tn
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    return DetectionEvalResult(
        total=total,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        true_negatives=tn,
        precision=precision,
        recall=recall,
        false_positive_rate=fpr,
    )


def load_detection_corpus(
    corpus_path: str | Path,
    model_registry: dict[str, type[BaseModel]],
) -> list[tuple[type[BaseModel], list[dict[str, Any]]]]:
    """Load a JSONL eval corpus grouped by model name.

    Each line: ``{"model": "<registry key>", "expect_drift": bool,
    "payload": {...}}``. Returns ``(model_cls, samples)`` pairs.
    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    with open(corpus_path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            entry = json.loads(line)
            name = str(entry["model"])
            if name not in grouped:
                grouped[name] = []
                order.append(name)
            grouped[name].append(
                {
                    "expect_drift": bool(entry.get("expect_drift")),
                    "payload": entry.get("payload"),
                }
            )
    pairs: list[tuple[type[BaseModel], list[dict[str, Any]]]] = []
    for name in order:
        model_cls = model_registry.get(name)
        if model_cls is None:
            raise KeyError(f"corpus references unknown model {name!r}")
        pairs.append((model_cls, grouped[name]))
    return pairs


def evaluate_corpus(
    corpus_path: str | Path,
    model_registry: dict[str, type[BaseModel]],
) -> DetectionEvalResult:
    """Run the full labeled corpus and return aggregate detection metrics."""
    tp = fp = fn = tn = 0
    for model_cls, samples in load_detection_corpus(corpus_path, model_registry):
        result = run_detection_eval(model_cls, samples)
        tp += result.true_positives
        fp += result.false_positives
        fn += result.false_negatives
        tn += result.true_negatives
    total = tp + fp + fn + tn
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    return DetectionEvalResult(
        total=total,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        true_negatives=tn,
        precision=precision,
        recall=recall,
        false_positive_rate=fpr,
    )


# Statuses that represent a decided patch attempt (correctness denominator).
_DECIDED_STATUSES = frozenset({"pr_opened", "failed_verification"})


def compute_remediation_metrics(
    runs: Iterable[dict[str, Any]],
    events: Iterable[Any] = (),
) -> RemediationMetrics:
    """Roll up auto-heal runs (+ optional drift events) into T18 metrics.

    ``runs`` are ``autoheal_runs`` rows (dicts with ``status``,
    ``fingerprint``, ``created_at``); ``events`` are drift ledger records or
    dicts with ``fingerprint``/``created_at`` used for TTR.
    """
    runs_list = list(runs)
    counts = {"pr_opened": 0, "escalated": 0, "reverted": 0}
    decided = 0
    for run in runs_list:
        status = str(run.get("status") or "")
        if status in counts:
            counts[status] += 1
        if status in _DECIDED_STATUSES:
            decided += 1
    # "failed" = everything that is neither a PR, an escalation, nor a revert
    # (verification failures, sandbox errors, fetch failures, ...).
    failed = len(runs_list) - counts["pr_opened"] - counts["escalated"] - counts["reverted"]

    pr_opened = counts["pr_opened"]
    patch_correctness = (
        pr_opened / decided if decided else None
    )
    regression_rate = (
        counts["reverted"] / pr_opened if pr_opened else None
    )

    # TTR: match each pr_opened run to the earliest drift event with the
    # same (org_id, fingerprint); only count non-negative deltas.
    def _key(org: Any, fp: Any) -> tuple[str, str] | None:
        if not fp:
            return None
        return (str(org or ""), str(fp))

    event_times: dict[tuple[str, str], float] = {}
    for ev in events:
        org = ev.get("org_id") if isinstance(ev, dict) else getattr(ev, "org_id", None)
        fp = ev.get("fingerprint") if isinstance(ev, dict) else getattr(ev, "fingerprint", None)
        ts = ev.get("created_at") if isinstance(ev, dict) else getattr(ev, "created_at", None)
        key = _key(org, fp)
        if key is not None and ts is not None:
            t = float(ts)
            if key not in event_times or t < event_times[key]:
                event_times[key] = t
    deltas: list[float] = []
    for run in runs_list:
        if str(run.get("status") or "") != "pr_opened":
            continue
        key = _key(run.get("org_id"), run.get("fingerprint"))
        event_ts = event_times.get(key) if key is not None else None
        run_ts = run.get("created_at")
        if event_ts is not None and run_ts is not None:
            delta = float(run_ts) - event_ts
            if delta >= 0:
                deltas.append(delta)
    ttr_mean = sum(deltas) / len(deltas) if deltas else None

    return RemediationMetrics(
        runs_total=len(runs_list),
        pr_opened=pr_opened,
        escalated=counts["escalated"],
        failed=max(failed, 0),
        reverted=counts["reverted"],
        patch_correctness=patch_correctness,
        regression_rate=regression_rate,
        ttr_seconds_mean=ttr_mean,
        ttr_samples=len(deltas),
    )


class OrgQualityMetrics(BaseModel, frozen=True):
    """Console-facing per-org quality rollup (T18)."""

    detection: DetectionEvalResult | None = None
    remediation: RemediationMetrics = Field(default_factory=RemediationMetrics)
