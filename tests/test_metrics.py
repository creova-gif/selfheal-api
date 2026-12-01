from __future__ import annotations

import time
from pathlib import Path

from selfheal_api.eval_fixtures import EVAL_MODEL_REGISTRY, OrderEvent
from selfheal_api.metrics import (
    compute_remediation_metrics,
    evaluate_corpus,
    run_detection_eval,
)

_CORPUS = Path(__file__).resolve().parent.parent / "evaluations" / "detection_corpus.jsonl"


def test_detection_corpus_scores() -> None:
    result = evaluate_corpus(_CORPUS, EVAL_MODEL_REGISTRY)
    assert result.total == 12
    # corpus is hand-labeled; detector should score perfectly on it
    assert result.false_positives == 0
    assert result.false_negatives == 0
    assert result.precision == 1.0
    assert result.recall == 1.0
    assert result.false_positive_rate == 0.0


def test_run_detection_eval_confusion() -> None:
    clean = {
        "id": "x",
        "amount": 1,
        "currency": "usd",
        "customer_email": "a@b.c",
        "paid": True,
        "status": "paid",
    }
    samples = [
        {"expect_drift": True, "payload": {"amount": "not-an-int"}},
        {"expect_drift": False, "payload": clean},
        {"expect_drift": False, "payload": {"bogus": True}},
    ]
    result = run_detection_eval(OrderEvent, samples)
    assert result.true_positives == 1
    assert result.false_positives == 1  # {"bogus": True} -> missing fields? see below
    assert result.false_negatives == 0
    assert result.true_negatives == 1


def test_remediation_metrics_rollup() -> None:
    now = time.time()
    runs = [
        {"org_id": "acme", "fingerprint": "fp1", "status": "pr_opened",
         "created_at": now + 60},
        {"org_id": "acme", "fingerprint": "fp2",
         "status": "failed_verification", "created_at": now + 30},
        {"org_id": "acme", "fingerprint": "fp3", "status": "escalated", "created_at": now + 10},
        {"org_id": "acme", "fingerprint": "fp1", "status": "reverted", "created_at": now + 3600},
        {"org_id": "acme", "fingerprint": "fp9", "status": "sandbox_error", "created_at": now},
    ]
    events = [
        {"org_id": "acme", "fingerprint": "fp1", "created_at": now},
        {"org_id": "acme", "fingerprint": "fp2", "created_at": now},
    ]
    rm = compute_remediation_metrics(runs, events)
    assert rm.runs_total == 5
    assert rm.pr_opened == 1
    assert rm.escalated == 1
    assert rm.reverted == 1
    assert rm.failed == 2  # failed_verification + sandbox_error
    # decided = pr_opened + failed_verification = 2
    assert rm.patch_correctness == 0.5
    # regression = reverted / pr_opened = 1/1
    assert rm.regression_rate == 1.0
    # TTR: fp1 run at now+60 minus event at now = 60s
    assert rm.ttr_samples == 1
    assert rm.ttr_seconds_mean == 60.0


def test_remediation_metrics_empty() -> None:
    rm = compute_remediation_metrics([], [])
    assert rm.runs_total == 0
    assert rm.patch_correctness is None
    assert rm.regression_rate is None
    assert rm.ttr_seconds_mean is None
