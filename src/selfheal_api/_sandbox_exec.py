"""Sandboxed child entrypoint for tenant model code (EXP-12-SBX).

Executed as ``python -m selfheal_api._sandbox_exec`` by
:func:`selfheal_api.sandbox.run_isolated`. Reads a JSON job from stdin,
materializes the tenant Pydantic model, runs detect -> synthesize ->
verify -> emit, and writes a single-line JSON result to real stdout.

stdout is kept clean for the result line: ``sys.stdout`` is rebound to
stderr before tenant code executes so stray ``print`` calls cannot
corrupt the protocol. The parent additionally parses the last
JSON-parseable stdout line, so ``os.write(1, ...)`` from tenant code
still cannot forge a result — worst case the job fails closed.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from pydantic import BaseModel

from sentinel.detector import detect_drift
from sentinel.guard import compute_drift_fingerprint
from synthesizer.openapi_emitter import emit_openapi_schema_patch
from synthesizer.patcher import synthesize_patch, verify_patch
from synthesizer.zod_emitter import synthesize_zod_preprocessor


def _materialize_model(model_name: str, model_source: str) -> type[BaseModel] | None:
    """Exec tenant model source and resolve the expected model class."""
    namespace: dict[str, Any] = {"__name__": "_selfheal_tenant_model"}
    exec(compile(model_source, "<tenant_model_source>", "exec"), namespace)
    for value in namespace.values():
        if (
            isinstance(value, type)
            and issubclass(value, BaseModel)
            and value is not BaseModel
        ):
            value.model_rebuild(_types_namespace=namespace, force=True)
    candidate = namespace.get(model_name)
    if isinstance(candidate, type) and issubclass(candidate, BaseModel):
        return candidate
    for value in namespace.values():
        if (
            isinstance(value, type)
            and issubclass(value, BaseModel)
            and value is not BaseModel
        ):
            return value
    return None


def run_job(job: dict[str, Any]) -> dict[str, Any]:
    """Run the tenant-code pipeline portion and return a JSON-able result."""
    model_name = str(job.get("model_name") or "")
    model_source = str(job.get("model_source") or "")
    drifted_payload = job.get("drifted_payload")
    canonical_payload = job.get("canonical_payload")
    if not model_name or not model_source:
        return {"ok": False, "error": "job missing model_name/model_source"}
    if not isinstance(drifted_payload, dict):
        return {"ok": False, "error": "drifted_payload must be a JSON object"}

    model_cls = _materialize_model(model_name, model_source)
    if model_cls is None:
        return {
            "ok": False,
            "error": "no pydantic model class found in model_source",
        }

    report = detect_drift(model_cls, drifted_payload)
    fingerprint = compute_drift_fingerprint(report)
    result: dict[str, Any] = {
        "ok": True,
        "has_drift": report.has_drift,
        "fingerprint": fingerprint,
        "model_name": report.model_name,
        "issue_count": len(report.issues),
        "issue_kinds": [str(issue.kind) for issue in report.issues],
    }
    if not report.has_drift:
        return result

    patch_result = synthesize_patch(model_source, report, root_model=model_cls)
    verification = verify_patch(
        patch_result, drifted_payload, canonical_payload
    )
    result.update(
        {
            "patched_source": patch_result.patched_source,
            "patch_applied": patch_result.applied,
            "zod_adapter": synthesize_zod_preprocessor(patch_result.plan),
            "openapi_yaml": emit_openapi_schema_patch(
                model_cls, patch_result.plan
            ).yaml_snippet,
            "verify_passed": verification.passed,
            "verify_error": verification.error_detail,
        }
    )
    return result


def main() -> int:
    # Keep protocol stdout clean: tenant prints land on stderr instead.
    sys.stdout = sys.stderr
    try:
        job = json.load(sys.stdin)
        if not isinstance(job, dict):
            raise ValueError("job payload must be a JSON object")
        result = run_job(job)
    except Exception as exc:  # noqa: BLE001 - child must always emit JSON
        result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    result_line = json.dumps(result, separators=(",", ":")) + "\n"
    real_stdout: TextIO = (
        sys.__stdout__ if sys.__stdout__ is not None else sys.stderr
    )
    real_stdout.write(result_line)
    real_stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
