"""Failure-signature knowledge library — the accumulated failure
intelligence layer (moat EXP-22/EXP-23).

Every diagnosed failure is normalized into a *signature* — a coarse,
cross-tenant key of ``(domain, kind, surface)`` — and every remediation
outcome is recorded against it. Over time the library answers "which
failure shapes recur, and which remediation strategies actually worked"
— the compounding asset that detection-only tools cannot replicate.

Signatures store kinds, surfaces, counts, and outcomes only — never
payloads, secrets, or PII (same zero-PII contract as the drift ledger).
"""

from __future__ import annotations

import hashlib
import threading
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from selfheal_api.db import Database


class FailureDomain(StrEnum):
    """Top-level failure taxonomy (EXP-22). ``schema_drift`` is populated
    by the drift pipeline; ``runtime_error``/``dependency``/``latency``/
    ``config`` are populated by incident ingestion (EXP-29)."""

    SCHEMA_DRIFT = "schema_drift"
    RUNTIME_ERROR = "runtime_error"
    DEPENDENCY = "dependency"
    LATENCY = "latency"
    CONFIG = "config"
    UNKNOWN = "unknown"


class SignatureOutcome(StrEnum):
    """Terminal-ish outcome of one remediation attempt."""

    PR_OPENED = "pr_opened"
    ESCALATED = "escalated"
    NO_DRIFT = "no_drift"
    GITHUB_ERROR = "github_error"
    SANDBOX_ERROR = "sandbox_error"
    DEDUPLICATED = "deduplicated"
    REVERTED = "reverted"
    INGESTED = "ingested"


# Outcomes that increment a dedicated counter column on the signature.
_COUNTED_OUTCOMES = frozenset(
    {
        SignatureOutcome.PR_OPENED,
        SignatureOutcome.ESCALATED,
        SignatureOutcome.GITHUB_ERROR,
        SignatureOutcome.SANDBOX_ERROR,
        SignatureOutcome.REVERTED,
    }
)


class FailureSignature(BaseModel):
    """Aggregated view of one recurring failure shape."""

    model_config = ConfigDict(frozen=True)

    signature_id: str
    domain: str
    kind: str
    surface: str
    occurrences: int
    pr_opened: int
    escalated: int
    github_error: int
    sandbox_error: int
    reverted: int
    org_count: int
    first_seen_at: float
    last_seen_at: float

    @property
    def remediation_rate(self) -> float | None:
        """Share of diagnosed occurrences that produced a remediation PR."""
        decided = self.pr_opened + self.escalated
        if decided == 0:
            return None
        return self.pr_opened / decided


class SignatureLibrary:
    """Thread-safe store for failure signatures and their outcomes.

    Works on SQLite (single-node / tests) and Postgres (hosted control
    plane) through the shared :class:`Database` dialect wrapper.
    """

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._db = Database(str(db_path))
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        with self._lock:
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS failure_signatures (
                    signature_id TEXT PRIMARY KEY,
                    domain TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    surface TEXT NOT NULL,
                    occurrences INTEGER NOT NULL DEFAULT 0,
                    pr_opened INTEGER NOT NULL DEFAULT 0,
                    escalated INTEGER NOT NULL DEFAULT 0,
                    github_error INTEGER NOT NULL DEFAULT 0,
                    sandbox_error INTEGER NOT NULL DEFAULT 0,
                    reverted INTEGER NOT NULL DEFAULT 0,
                    first_seen_at REAL NOT NULL,
                    last_seen_at REAL NOT NULL
                )
                """
            )
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS signature_orgs (
                    signature_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    PRIMARY KEY (signature_id, org_id)
                )
                """
            )
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS signature_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    signature_id TEXT NOT NULL,
                    org_id TEXT NOT NULL,
                    repo TEXT,
                    model_name TEXT,
                    fingerprint TEXT,
                    outcome TEXT NOT NULL,
                    detail TEXT,
                    created_at REAL NOT NULL
                )
                """
            )
            self._db.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_signature_events_sig
                ON signature_events (signature_id, created_at DESC)
                """
            )
            self._db.commit()

    @staticmethod
    def signature_id_for(domain: str, kind: str, surface: str) -> str:
        """Stable signature key: sha256(domain|kind|surface)[:24]."""
        normalized = "|".join(
            part.strip().lower() for part in (domain, kind, surface)
        )
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]

    @staticmethod
    def kind_key(issue_kinds: tuple[str, ...] | list[str]) -> str:
        """Canonical kind dimension: sorted unique issue kinds joined by ``+``."""
        kinds = sorted({str(k) for k in issue_kinds if str(k)})
        return "+".join(kinds) if kinds else "none"

    def record_outcome(
        self,
        *,
        domain: str | FailureDomain,
        kind: str,
        surface: str,
        org_id: str,
        outcome: str | SignatureOutcome,
        repo: str | None = None,
        model_name: str | None = None,
        fingerprint: str | None = None,
        detail: str = "",
        issue_kinds: tuple[str, ...] | list[str] = (),
        created_at: float | None = None,
        occurrences: int = 1,
    ) -> str:
        """Record one diagnosis outcome against its signature.

        ``kind`` defaults to the joined issue-kind set when
        ``issue_kinds`` is provided and ``kind`` is empty. ``occurrences``
        weights the signature counter for batched reports (incident
        ingestion). Returns the signature id.
        """
        domain_s = str(domain)
        kind_s = kind.strip() or self.kind_key(issue_kinds)
        surface_s = surface.strip()
        outcome_s = str(outcome)
        weight = max(1, min(int(occurrences), 10_000))
        sig_id = self.signature_id_for(domain_s, kind_s, surface_s)
        now = time.time() if created_at is None else created_at

        counter_col = (
            outcome_s
            if outcome_s in {str(o) for o in _COUNTED_OUTCOMES}
            else None
        )
        with self._lock:
            if self._closed:
                raise RuntimeError("SignatureLibrary is closed")
            self._db.execute(
                """
                INSERT INTO failure_signatures (
                    signature_id, domain, kind, surface,
                    occurrences, first_seen_at, last_seen_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (signature_id) DO UPDATE SET
                    occurrences = failure_signatures.occurrences + excluded.occurrences,
                    last_seen_at = excluded.last_seen_at
                """,
                (sig_id, domain_s, kind_s, surface_s, weight, now, now),
            )
            if counter_col is not None:
                self._db.execute(
                    f"UPDATE failure_signatures SET {counter_col} = {counter_col} + 1"
                    " WHERE signature_id = ?",
                    (sig_id,),
                )
            self._db.execute(
                """
                INSERT OR IGNORE INTO signature_orgs (signature_id, org_id)
                VALUES (?, ?)
                """,
                (sig_id, org_id),
            )
            self._db.execute(
                """
                INSERT INTO signature_events (
                    signature_id, org_id, repo, model_name, fingerprint,
                    outcome, detail, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sig_id,
                    org_id,
                    repo,
                    model_name,
                    fingerprint,
                    outcome_s,
                    detail[:500] if detail else None,
                    now,
                ),
            )
            self._db.commit()
        return sig_id

    def _row_to_signature(
        self, row: tuple[Any, ...], org_count: int
    ) -> FailureSignature:
        return FailureSignature(
            signature_id=str(row[0]),
            domain=str(row[1]),
            kind=str(row[2]),
            surface=str(row[3]),
            occurrences=int(row[4]),
            pr_opened=int(row[5]),
            escalated=int(row[6]),
            github_error=int(row[7]),
            sandbox_error=int(row[8]),
            reverted=int(row[9]),
            org_count=org_count,
            first_seen_at=float(row[10]),
            last_seen_at=float(row[11]),
        )

    _SIG_SELECT = (
        "SELECT signature_id, domain, kind, surface, occurrences,"
        " pr_opened, escalated, github_error, sandbox_error, reverted,"
        " first_seen_at, last_seen_at FROM failure_signatures"
    )

    def get_signature(self, signature_id: str) -> FailureSignature | None:
        """Fetch one signature with its distinct-org count."""
        with self._lock:
            row = self._db.execute(
                self._SIG_SELECT + " WHERE signature_id = ?",
                (signature_id,),
            ).fetchone()
            if row is None:
                return None
            count_row = self._db.execute(
                "SELECT COUNT(*) FROM signature_orgs WHERE signature_id = ?",
                (signature_id,),
            ).fetchone()
        org_count = int(count_row[0]) if count_row else 0
        return self._row_to_signature(row, org_count)

    def find(self, domain: str, kind: str, surface: str) -> FailureSignature | None:
        """Look up a signature by its normalized key parts."""
        return self.get_signature(
            self.signature_id_for(domain, kind, surface)
        )

    def top_signatures(self, limit: int = 20) -> list[FailureSignature]:
        """Most frequent signatures — the 'what keeps breaking' view."""
        with self._lock:
            rows = self._db.execute(
                self._SIG_SELECT + " ORDER BY occurrences DESC LIMIT ?",
                (limit,),
            ).fetchall()
            org_rows = self._db.execute(
                "SELECT signature_id, COUNT(*) FROM signature_orgs"
                " GROUP BY signature_id"
            ).fetchall()
        org_counts = {str(r[0]): int(r[1]) for r in org_rows}
        return [
            self._row_to_signature(row, org_counts.get(str(row[0]), 0))
            for row in rows
        ]

    def list_events(
        self, signature_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Recent raw events for one signature (audit/debug view)."""
        with self._lock:
            rows = self._db.execute(
                """
                SELECT event_id, org_id, repo, model_name, fingerprint,
                       outcome, detail, created_at
                FROM signature_events
                WHERE signature_id = ?
                ORDER BY event_id DESC LIMIT ?
                """,
                (signature_id, limit),
            ).fetchall()
        return [
            {
                "event_id": int(r[0]),
                "org_id": str(r[1]),
                "repo": r[2],
                "model_name": r[3],
                "fingerprint": r[4],
                "outcome": str(r[5]),
                "detail": r[6],
                "created_at": float(r[7]),
            }
            for r in rows
        ]

    def list_org_events(
        self, org_id: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        """Recent signature events for one org, joined with signature dims."""
        with self._lock:
            rows = self._db.execute(
                """
                SELECT e.event_id, e.org_id, e.repo, e.model_name,
                       e.fingerprint, e.outcome, e.detail, e.created_at,
                       s.domain, s.kind, s.surface
                FROM signature_events e
                JOIN failure_signatures s ON s.signature_id = e.signature_id
                WHERE e.org_id = ?
                ORDER BY e.event_id DESC LIMIT ?
                """,
                (org_id, limit),
            ).fetchall()
        return [
            {
                "event_id": int(r[0]),
                "org_id": str(r[1]),
                "repo": r[2],
                "model_name": r[3],
                "fingerprint": r[4],
                "outcome": str(r[5]),
                "detail": r[6],
                "created_at": float(r[7]),
                "domain": str(r[8]),
                "kind": str(r[9]),
                "surface": str(r[10]),
            }
            for r in rows
        ]

    def stats(self) -> dict[str, Any]:
        """Aggregate library health for dashboards/metrics."""
        with self._lock:
            sig_count = self._db.execute(
                "SELECT COUNT(*) FROM failure_signatures"
            ).fetchone()
            event_count = self._db.execute(
                "SELECT COUNT(*) FROM signature_events"
            ).fetchone()
            pr_opened = self._db.execute(
                "SELECT COALESCE(SUM(pr_opened), 0) FROM failure_signatures"
            ).fetchone()
            escalated = self._db.execute(
                "SELECT COALESCE(SUM(escalated), 0) FROM failure_signatures"
            ).fetchone()
            reverted = self._db.execute(
                "SELECT COALESCE(SUM(reverted), 0) FROM failure_signatures"
            ).fetchone()
        opened = int(pr_opened[0]) if pr_opened else 0
        esc = int(escalated[0]) if escalated else 0
        decided = opened + esc
        return {
            "signatures": int(sig_count[0]) if sig_count else 0,
            "events": int(event_count[0]) if event_count else 0,
            "pr_opened": opened,
            "escalated": esc,
            "reverted": int(reverted[0]) if reverted else 0,
            "remediation_rate": (opened / decided) if decided else None,
        }

    def ping(self) -> bool:
        try:
            with self._lock:
                self._db.execute("SELECT 1").fetchone()
            return True
        except Exception:  # noqa: BLE001 - health probe
            return False

    def close(self) -> None:
        with self._lock:
            self._closed = True
        self._db.close()

    def to_dict(self, signature: FailureSignature) -> dict[str, Any]:
        """JSON-safe serialization helper for API surfaces."""
        return signature.model_dump()
