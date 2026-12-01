"""Isolated subprocess execution for tenant model code (EXP-12-SBX).

``expected_model`` materialization, drift detection, patch synthesis and
``verify_patch`` all exec tenant-controlled Python. Per the locked spec
they run in a scrubbed-env, rlimit-bounded subprocess; quota checks,
installation-token PR writes, ledger and notify stay in the parent.

Accepted residual (documented in PROJECT_SPEC.md §12): the child shares
host networking, so tenant code can reach api.github.com and the GCP
metadata server — it inherits no credentials and sees only IAM-scoped
metadata.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

_PACKAGE_SRC = Path(__file__).resolve().parents[1]

_DEFAULT_TIMEOUT_SECONDS = 30.0
_MAX_STDOUT_BYTES = 16 * 1024 * 1024
_DEFAULT_MAX_MEMORY_MB = 1024
_DEFAULT_CPU_SECONDS = 25
_MAX_FILE_BYTES = 64 * 1024 * 1024
_MAX_OPEN_FILES = 64


class SandboxError(Exception):
    """Sandboxed pipeline execution failed or produced no result."""


def _package_pythonpath() -> str:
    entries = [str(_PACKAGE_SRC)]
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        entries.append(existing)
    return os.pathsep.join(entries)


def scrubbed_env() -> dict[str, str]:
    """Minimal environment for the sandbox child — no control-plane secrets."""
    candidates = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
        "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "WINDIR": os.environ.get("WINDIR", ""),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": _package_pythonpath(),
    }
    return {key: value for key, value in candidates.items() if value}


def _rlimit_values() -> list[tuple[int, tuple[int, int]]]:
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX
        return []
    cpu_seconds = int(
        os.environ.get("SELFHEAL_SANDBOX_CPU_SECONDS", str(_DEFAULT_CPU_SECONDS))
    )
    max_memory = int(
        os.environ.get(
            "SELFHEAL_SANDBOX_MAX_MEMORY_MB", str(_DEFAULT_MAX_MEMORY_MB)
        )
    ) * 1024 * 1024
    specs: list[tuple[int, tuple[int, int]]] = [
        (resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 5)),
        (resource.RLIMIT_AS, (max_memory, max_memory)),
        (resource.RLIMIT_FSIZE, (_MAX_FILE_BYTES, _MAX_FILE_BYTES)),
        (resource.RLIMIT_NOFILE, (_MAX_OPEN_FILES, _MAX_OPEN_FILES)),
        (resource.RLIMIT_CORE, (0, 0)),
    ]
    return specs


def _apply_rlimits() -> None:
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX
        return
    for res, limits in _rlimit_values():
        try:
            resource.setrlimit(res, limits)
        except (ValueError, OSError):
            continue


def _parse_result(stdout: str) -> dict[str, Any]:
    """Return the last JSON-parseable stdout line (tenant prints ignored)."""
    for line in reversed(stdout.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise SandboxError("sandbox produced no JSON result on stdout")


def run_isolated(
    job: dict[str, Any],
    *,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Run the tenant-code pipeline portion in a bounded subprocess.

    ``job`` must contain ``model_name``, ``model_source``,
    ``drifted_payload`` and optional ``canonical_payload``. Returns the
    child's JSON result; raises :class:`SandboxError` on transport,
    timeout, or protocol failures.
    """
    timeout = timeout_seconds or float(
        os.environ.get("SELFHEAL_SANDBOX_TIMEOUT", str(_DEFAULT_TIMEOUT_SECONDS))
    )
    command = [sys.executable, "-m", "selfheal_api._sandbox_exec"]
    kwargs: dict[str, Any] = {
        "input": json.dumps(job).encode("utf-8"),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "env": scrubbed_env(),
        "timeout": timeout,
    }
    if os.name == "posix":
        kwargs["preexec_fn"] = _apply_rlimits
    try:
        proc = subprocess.run(command, **kwargs)  # noqa: S603 - fixed argv
    except subprocess.TimeoutExpired as exc:
        raise SandboxError(
            f"sandbox timed out after {timeout:.0f}s"
        ) from exc
    except OSError as exc:
        raise SandboxError(f"sandbox spawn failed: {exc}") from exc

    stdout = proc.stdout[:_MAX_STDOUT_BYTES].decode("utf-8", errors="replace")
    stderr_tail = proc.stderr[-2000:].decode("utf-8", errors="replace")
    if proc.returncode != 0:
        raise SandboxError(
            f"sandbox exited {proc.returncode}: {stderr_tail.strip()[:400]}"
        )
    try:
        return _parse_result(stdout)
    except SandboxError as exc:
        raise SandboxError(
            f"sandbox result unparseable; stderr: {stderr_tail.strip()[:400]}"
        ) from exc
