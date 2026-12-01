# Evaluations

EXP-17/T18 quality harness for SelfHeal.

## Detection corpus

`detection_corpus.jsonl` is a labeled corpus: each line is

```json
{"model": "<EVAL_MODEL_REGISTRY key>", "expect_drift": <bool>, "payload": {...}}
```

Fixture models live in `src/selfheal_api/eval_fixtures.py`
(`EVAL_MODEL_REGISTRY`). Payloads may be objects or raw strings (raw strings
exercise the invalid-JSON detection path).

## Running the detection eval

```bash
PYTHONPATH=src .venv/bin/python - <<'PY'
import json
from pathlib import Path
from selfheal_api.eval_fixtures import EVAL_MODEL_REGISTRY
from selfheal_api.metrics import evaluate_corpus

result = evaluate_corpus(
    Path("evaluations/detection_corpus.jsonl"), EVAL_MODEL_REGISTRY
)
print(json.dumps(result.model_dump(), indent=2))
PY
```

Outputs `DetectionEvalResult`: precision, recall, false_positive_rate plus the
confusion-matrix counts backing them.

## Remediation metrics

Patch correctness, regression rate, and time-to-remediation are computed at
runtime from the `autoheal_runs` provenance table and `drift_ledger` events by
`selfheal_api.metrics.compute_remediation_metrics`. They are exposed globally
on `GET /metrics` (JSON `remediation` object + Prometheus gauges) and per-org
on the `/console` page quota bar.

Detection precision/FP rate are corpus metrics — production traffic is
unlabeled, so they are only meaningful against this (or a larger labeled)
corpus.
