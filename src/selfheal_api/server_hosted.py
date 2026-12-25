"""Hosted control-plane routes (install flow, connect, billing, console).

Kept out of ``server.py`` per ARCH-1: all EXP-6..EXP-21 hosted surface lives
here. ``dispatch`` is called at the top of each ``do_*`` verb and returns
True when the path was handled.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.cookies import SimpleCookie
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from selfheal_api.server import SelfHealRequestHandler

from selfheal_api.billing import StripeAPIError
from selfheal_api.dashboard import (
    _DATA_PI_CSS,
    _FAVICON_LINK,
    _FONT_LINKS,
    ConsoleSnapshot,
    render_console_html,
)
from selfheal_api.db import Database
from selfheal_api.github_app import GitHubAPIError
from selfheal_api.metrics import compute_remediation_metrics
from selfheal_api.specwatch import (
    MAX_WATCHED_SPECS_PER_ORG,
    run_spec_watch_cycle,
)

logger = logging.getLogger(__name__)

_ORG_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_STATE_NONCE_TTL_SECONDS = 600.0
_INSTALL_TOKEN_TTL_SECONDS = 600.0
_HOSTED_RATE_LIMIT_PER_MINUTE = 30


class HostedStateStore:
    """SQLite-backed store for install-flow state nonces and install tokens.

    Shares ``SELFHEAL_DB_PATH`` with the other control-plane stores.
    """

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        resolved = str(db_path)
        self._lock = threading.Lock()
        self._db = Database(resolved)
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS state_nonces (
                nonce TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                expires_at REAL NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS install_tokens (
                token_hash TEXT PRIMARY KEY,
                org_id TEXT NOT NULL,
                installation_id INTEGER NOT NULL,
                expires_at REAL NOT NULL,
                used_at REAL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_install_tokens_org
                ON install_tokens(org_id, installation_id);
            CREATE TABLE IF NOT EXISTS api_keys (
                key_id TEXT PRIMARY KEY,
                key_hash TEXT NOT NULL UNIQUE,
                org_id TEXT NOT NULL,
                created_at REAL NOT NULL,
                revoked_at REAL
            );
            CREATE INDEX IF NOT EXISTS idx_api_keys_org
                ON api_keys(org_id);
            CREATE TABLE IF NOT EXISTS idempotency_keys (
                key TEXT PRIMARY KEY,
                response_json TEXT,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS repo_bindings (
                org_id TEXT NOT NULL,
                repo TEXT NOT NULL,
                installation_id INTEGER NOT NULL,
                base_branch TEXT NOT NULL,
                models_map_json TEXT NOT NULL,
                updated_at REAL NOT NULL,
                PRIMARY KEY (org_id, repo)
            );
            CREATE TABLE IF NOT EXISTS autoheal_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id TEXT NOT NULL,
                repo TEXT NOT NULL,
                model_name TEXT NOT NULL,
                model_path TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                original_source TEXT NOT NULL,
                status TEXT NOT NULL,
                pr_url TEXT,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_autoheal_runs_lookup
                ON autoheal_runs(org_id, repo, model_name, run_id DESC);
            CREATE TABLE IF NOT EXISTS watched_specs (
                org_id TEXT NOT NULL,
                repo TEXT NOT NULL,
                spec_url TEXT NOT NULL,
                etag TEXT,
                last_seen_version TEXT,
                last_seen_hash TEXT,
                updated_at REAL NOT NULL,
                PRIMARY KEY (org_id, repo, spec_url)
            );
            CREATE TABLE IF NOT EXISTS spec_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                org_id TEXT NOT NULL,
                repo TEXT NOT NULL,
                spec_url TEXT NOT NULL,
                old_version TEXT,
                new_version TEXT,
                old_hash TEXT,
                new_hash TEXT,
                detected_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_spec_events_org
                ON spec_events(org_id, event_id DESC);
            CREATE TABLE IF NOT EXISTS scheduler_leases (
                name TEXT PRIMARY KEY,
                owner TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rate_counters (
                key TEXT NOT NULL,
                window_start INTEGER NOT NULL,
                count INTEGER NOT NULL,
                PRIMARY KEY (key, window_start)
            );
            """
        )
        self._db.commit()

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def issue_state_nonce(self, org_id: str, ttl: float = _STATE_NONCE_TTL_SECONDS) -> str:
        """Persist a single-use nonce bound to ``org_id``; returns the nonce."""
        nonce = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT INTO state_nonces (nonce, org_id, expires_at, created_at)"
                " VALUES (?, ?, ?, ?)",
                (nonce, org_id, now + ttl, now),
            )
            self._db.commit()
        return nonce

    def consume_state_nonce(self, nonce: str) -> str | None:
        """Atomically consume a nonce, returning its org_id or None."""
        now = time.time()
        with self._lock:
            row = self._db.execute(
                "SELECT org_id, expires_at FROM state_nonces WHERE nonce = ?",
                (nonce,),
            ).fetchone()
            if row is None:
                return None
            org_id, expires_at = str(row[0]), float(row[1])
            self._db.execute(
                "DELETE FROM state_nonces WHERE nonce = ?", (nonce,)
            )
            self._db.commit()
        if expires_at <= now:
            return None
        return org_id

    def issue_install_token(
        self,
        org_id: str,
        installation_id: int,
        ttl: float = _INSTALL_TOKEN_TTL_SECONDS,
    ) -> str:
        """Mint a single-use install token; returns the raw token once."""
        raw = "sit_" + secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT INTO install_tokens"
                " (token_hash, org_id, installation_id, expires_at, used_at, created_at)"
                " VALUES (?, ?, ?, ?, NULL, ?)",
                (self._hash(raw), org_id, installation_id, now + ttl, now),
            )
            self._db.commit()
        return raw

    def consume_install_token(self, raw: str) -> tuple[str, int] | None:
        """Atomically consume an install token; returns (org_id, installation_id)."""
        now = time.time()
        token_hash = self._hash(raw)
        with self._lock:
            row = self._db.execute(
                "SELECT org_id, installation_id, expires_at FROM install_tokens"
                " WHERE token_hash = ? AND used_at IS NULL",
                (token_hash,),
            ).fetchone()
            if row is None:
                return None
            org_id, installation_id, expires_at = (
                str(row[0]),
                int(row[1]),
                float(row[2]),
            )
            # Atomic claim: only one concurrent consumer wins.
            cur = self._db.execute(
                "UPDATE install_tokens SET used_at = ?"
                " WHERE token_hash = ? AND used_at IS NULL",
                (now, token_hash),
            )
            self._db.commit()
        if cur.rowcount != 1 or expires_at <= now:
            return None
        return org_id, installation_id

    def org_owns_installation(self, org_id: str, installation_id: int) -> bool:
        """True if the org has ever been issued an install token for this installation."""
        with self._lock:
            row = self._db.execute(
                "SELECT 1 FROM install_tokens WHERE org_id = ? AND installation_id = ?"
                " LIMIT 1",
                (org_id, installation_id),
            ).fetchone()
        return row is not None

    def issue_api_key(self, org_id: str) -> tuple[str, str]:
        """Mint an org API key; returns (key_id, raw ``shk_*`` key) once."""
        key_id = "key_" + secrets.token_hex(8)
        raw = "shk_" + secrets.token_hex(16)
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT INTO api_keys (key_id, key_hash, org_id, created_at, revoked_at)"
                " VALUES (?, ?, ?, ?, NULL)",
                (key_id, self._hash(raw), org_id, now),
            )
            self._db.commit()
        return key_id, raw

    def lookup_api_key(self, raw: str) -> str | None:
        """Return org_id for a valid, unrevoked ``shk_*`` key, else None."""
        if not raw.startswith("shk_"):
            return None
        with self._lock:
            row = self._db.execute(
                "SELECT org_id FROM api_keys"
                " WHERE key_hash = ? AND revoked_at IS NULL",
                (self._hash(raw),),
            ).fetchone()
        return str(row[0]) if row is not None else None

    def revoke_api_key(self, org_id: str, key_id: str) -> bool:
        """Revoke a key owned by ``org_id``. Returns True if a row was revoked."""
        now = time.time()
        with self._lock:
            cur = self._db.execute(
                "UPDATE api_keys SET revoked_at = ?"
                " WHERE key_id = ? AND org_id = ? AND revoked_at IS NULL",
                (now, key_id, org_id),
            )
            self._db.commit()
        return cur.rowcount == 1

    def revoke_key_by_hash(self, raw: str) -> bool:
        """Revoke the key matching ``raw`` (used by rotate)."""
        now = time.time()
        with self._lock:
            cur = self._db.execute(
                "UPDATE api_keys SET revoked_at = ?"
                " WHERE key_hash = ? AND revoked_at IS NULL",
                (now, self._hash(raw)),
            )
            self._db.commit()
        return cur.rowcount == 1

    def upsert_repo_binding(
        self,
        org_id: str,
        installation_id: int,
        repo: str,
        base_branch: str,
        models_map: dict[str, str],
    ) -> None:
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT INTO repo_bindings"
                " (org_id, repo, installation_id, base_branch, models_map_json, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(org_id, repo) DO UPDATE SET"
                " installation_id = excluded.installation_id,"
                " base_branch = excluded.base_branch,"
                " models_map_json = excluded.models_map_json,"
                " updated_at = excluded.updated_at",
                (
                    org_id,
                    repo,
                    installation_id,
                    base_branch,
                    json.dumps(models_map, sort_keys=True),
                    now,
                ),
            )
            self._db.commit()

    def get_repo_binding(
        self, org_id: str, repo: str
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT installation_id, base_branch, models_map_json, updated_at"
                " FROM repo_bindings WHERE org_id = ? AND repo = ?",
                (org_id, repo),
            ).fetchone()
        if row is None:
            return None
        return {
            "installation_id": int(row[0]),
            "base_branch": str(row[1]),
            "models_map": json.loads(str(row[2])),
            "updated_at": float(row[3]),
        }

    def list_repo_bindings(self, org_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT repo, installation_id, base_branch, models_map_json, updated_at"
                " FROM repo_bindings WHERE org_id = ? ORDER BY repo",
                (org_id,),
            ).fetchall()
        return [
            {
                "repo": str(r[0]),
                "installation_id": int(r[1]),
                "base_branch": str(r[2]),
                "models_map": json.loads(str(r[3])),
                "updated_at": float(r[4]),
            }
            for r in rows
        ]

    def record_repair_run(
        self,
        *,
        org_id: str,
        repo: str,
        model_name: str,
        model_path: str,
        fingerprint: str,
        original_source: str,
        status: str,
        pr_url: str | None = None,
    ) -> int:
        """Persist an auto-heal run for revert provenance; returns run_id."""
        now = time.time()
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO autoheal_runs"
                " (org_id, repo, model_name, model_path, fingerprint,"
                "  original_source, status, pr_url, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    org_id,
                    repo,
                    model_name,
                    model_path,
                    fingerprint,
                    original_source,
                    status,
                    pr_url,
                    now,
                ),
            )
            self._db.commit()
            return int(cur.lastrowid or 0)

    def list_repair_runs(self, org_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Recent auto-heal runs for the console, newest first."""
        with self._lock:
            rows = self._db.execute(
                "SELECT run_id, repo, model_name, model_path, fingerprint,"
                " status, pr_url, created_at"
                " FROM autoheal_runs WHERE org_id = ?"
                " ORDER BY run_id DESC LIMIT ?",
                (org_id, limit),
            ).fetchall()
        return [
            {
                "run_id": int(r[0]),
                "repo": str(r[1]),
                "model_name": str(r[2]),
                "model_path": str(r[3]),
                "fingerprint": str(r[4]),
                "status": str(r[5]),
                "pr_url": str(r[6]) if r[6] is not None else None,
                "created_at": float(r[7]),
            }
            for r in rows
        ]

    def list_all_repair_runs(self, limit: int = 1000) -> list[dict[str, Any]]:
        """Recent auto-heal runs across all orgs (metrics rollup)."""
        with self._lock:
            rows = self._db.execute(
                "SELECT org_id, repo, model_name, model_path, fingerprint,"
                " status, pr_url, created_at"
                " FROM autoheal_runs ORDER BY run_id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "org_id": str(r[0]),
                "repo": str(r[1]),
                "model_name": str(r[2]),
                "model_path": str(r[3]),
                "fingerprint": str(r[4]),
                "status": str(r[5]),
                "pr_url": str(r[6]) if r[6] is not None else None,
                "created_at": float(r[7]),
            }
            for r in rows
        ]

    def latest_pr_opened_run(
        self, org_id: str, repo: str, model_name: str
    ) -> dict[str, Any] | None:
        """Most recent ``pr_opened`` auto-heal run for revert lookups."""
        with self._lock:
            row = self._db.execute(
                "SELECT run_id, model_path, fingerprint, original_source, pr_url"
                " FROM autoheal_runs"
                " WHERE org_id = ? AND repo = ? AND model_name = ?"
                " AND status = 'pr_opened'"
                " ORDER BY run_id DESC LIMIT 1",
                (org_id, repo, model_name),
            ).fetchone()
        if row is None:
            return None
        return {
            "run_id": int(row[0]),
            "model_path": str(row[1]),
            "fingerprint": str(row[2]),
            "original_source": str(row[3]),
            "pr_url": str(row[4]) if row[4] is not None else None,
        }

    def upsert_watched_spec(self, org_id: str, repo: str, spec_url: str) -> None:
        now = time.time()
        with self._lock:
            self._db.execute(
                "INSERT INTO watched_specs"
                " (org_id, repo, spec_url, etag, last_seen_version,"
                "  last_seen_hash, updated_at)"
                " VALUES (?, ?, ?, NULL, NULL, NULL, ?)"
                " ON CONFLICT(org_id, repo, spec_url) DO UPDATE SET"
                " updated_at = excluded.updated_at",
                (org_id, repo, spec_url, now),
            )
            self._db.commit()

    def count_watched_specs(self, org_id: str) -> int:
        with self._lock:
            row = self._db.execute(
                "SELECT COUNT(*) FROM watched_specs WHERE org_id = ?",
                (org_id,),
            ).fetchone()
        return int(row[0]) if row else 0

    def list_watched_specs(self, org_id: str | None = None) -> list[dict[str, Any]]:
        query = (
            "SELECT org_id, repo, spec_url, etag, last_seen_version,"
            " last_seen_hash, updated_at FROM watched_specs"
        )
        params: list[Any] = []
        if org_id is not None:
            query += " WHERE org_id = ?"
            params.append(org_id)
        query += " ORDER BY org_id, repo, spec_url"
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [
            {
                "org_id": str(r[0]),
                "repo": str(r[1]),
                "spec_url": str(r[2]),
                "etag": str(r[3]) if r[3] is not None else None,
                "last_seen_version": str(r[4]) if r[4] is not None else None,
                "last_seen_hash": str(r[5]) if r[5] is not None else None,
                "updated_at": float(r[6]),
            }
            for r in rows
        ]

    def update_watched_spec_signature(
        self,
        org_id: str,
        repo: str,
        spec_url: str,
        *,
        etag: str | None,
        version: str | None,
        content_hash: str,
    ) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE watched_specs SET etag = ?, last_seen_version = ?,"
                " last_seen_hash = ?, updated_at = ?"
                " WHERE org_id = ? AND repo = ? AND spec_url = ?",
                (etag, version, content_hash, time.time(), org_id, repo, spec_url),
            )
            self._db.commit()

    def update_watched_spec_etag(
        self, org_id: str, repo: str, spec_url: str, etag: str
    ) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE watched_specs SET etag = ?, updated_at = ?"
                " WHERE org_id = ? AND repo = ? AND spec_url = ?",
                (etag, time.time(), org_id, repo, spec_url),
            )
            self._db.commit()

    def record_spec_event(
        self,
        *,
        org_id: str,
        repo: str,
        spec_url: str,
        old_version: str | None,
        new_version: str | None,
        old_hash: str | None,
        new_hash: str,
    ) -> int:
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO spec_events"
                " (org_id, repo, spec_url, old_version, new_version,"
                "  old_hash, new_hash, detected_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    org_id,
                    repo,
                    spec_url,
                    old_version,
                    new_version,
                    old_hash,
                    new_hash,
                    time.time(),
                ),
            )
            self._db.commit()
            return int(cur.lastrowid or 0)

    def list_spec_events(
        self, org_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        query = (
            "SELECT event_id, org_id, repo, spec_url, old_version,"
            " new_version, detected_at FROM spec_events"
        )
        params: list[Any] = []
        if org_id is not None:
            query += " WHERE org_id = ?"
            params.append(org_id)
        query += " ORDER BY event_id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._db.execute(query, params).fetchall()
        return [
            {
                "event_id": int(r[0]),
                "org_id": str(r[1]),
                "repo": str(r[2]),
                "spec_url": str(r[3]),
                "old_version": str(r[4]) if r[4] is not None else None,
                "new_version": str(r[5]) if r[5] is not None else None,
                "detected_at": float(r[6]),
            }
            for r in rows
        ]

    def begin_idempotency(self, key: str, ttl: float = 3600.0) -> bool:
        """Claim an idempotency key; False if already claimed within TTL."""
        now = time.time()
        with self._lock:
            self._db.execute(
                "DELETE FROM idempotency_keys WHERE created_at < ?", (now - ttl,)
            )
            if self._db.dialect == "postgres":
                idem_sql = (
                    "INSERT INTO idempotency_keys"
                    " (key, response_json, created_at) VALUES (?, NULL, ?)"
                    " ON CONFLICT DO NOTHING"
                )
            else:
                idem_sql = (
                    "INSERT OR IGNORE INTO idempotency_keys"
                    " (key, response_json, created_at) VALUES (?, NULL, ?)"
                )
            cur = self._db.execute(idem_sql, (key, now))
            self._db.commit()
        return cur.rowcount == 1

    def finish_idempotency(self, key: str, response: dict[str, Any]) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE idempotency_keys SET response_json = ? WHERE key = ?",
                (json.dumps(response), key),
            )
            self._db.commit()

    def get_idempotency(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT response_json FROM idempotency_keys WHERE key = ?",
                (key,),
            ).fetchone()
        if row is None or row[0] is None:
            return None
        try:
            data: Any = json.loads(str(row[0]))
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def claim_scheduler_lease(
        self, name: str, owner: str, ttl_seconds: float
    ) -> bool:
        """Claim (or renew) a named scheduler lease; True iff we hold it.

        Lease-table leader election that works through transaction-mode
        poolers (Neon/Supabase), unlike session advisory locks: the claim
        is an atomic UPDATE-then-INSERT guarded by ``expires_at``, so
        exactly one owner wins per lease name. The holder renews each
        cycle; if it dies the lease expires and another instance claims
        it on its next tick.
        """
        now = time.time()
        expires = now + ttl_seconds
        with self._lock:
            cur = self._db.execute(
                "UPDATE scheduler_leases"
                " SET owner = ?, expires_at = ?"
                " WHERE name = ? AND expires_at <= ?",
                (owner, expires, name, now),
            )
            if cur.rowcount == 0:
                self._db.execute(
                    "INSERT OR IGNORE INTO scheduler_leases"
                    " (name, owner, expires_at) VALUES (?, ?, ?)",
                    (name, owner, expires),
                )
            row = self._db.execute(
                "SELECT owner FROM scheduler_leases WHERE name = ?",
                (name,),
            ).fetchone()
            self._db.commit()
        return row is not None and str(row[0]) == owner

    def allow_rate(
        self, key: str, limit_per_minute: int, window_seconds: int = 60
    ) -> bool:
        """Fixed-window rate limit shared across instances.

        Atomically increments a ``rate_counters`` row for the current
        window; returns False once ``limit_per_minute`` is exceeded.
        Works through transaction-mode poolers because each statement is
        self-contained. Expired windows are pruned on each call.
        """
        window = int(time.time() // window_seconds)
        cutoff = window - 2
        with self._lock:
            self._db.execute(
                "DELETE FROM rate_counters WHERE window_start < ?",
                (cutoff,),
            )
            if self._db.dialect == "postgres":
                upsert = (
                    "INSERT INTO rate_counters (key, window_start, count)"
                    " VALUES (?, ?, 1)"
                    " ON CONFLICT (key, window_start)"
                    " DO UPDATE SET count = rate_counters.count + 1"
                )
            else:
                upsert = (
                    "INSERT INTO rate_counters (key, window_start, count)"
                    " VALUES (?, ?, 1)"
                    " ON CONFLICT (key, window_start)"
                    " DO UPDATE SET count = count + 1"
                )
            self._db.execute(upsert, (key, window))
            row = self._db.execute(
                "SELECT count FROM rate_counters"
                " WHERE key = ? AND window_start = ?",
                (key, window),
            ).fetchone()
            self._db.commit()
        return row is not None and int(row[0]) <= limit_per_minute

    def ping(self) -> bool:
        try:
            with self._lock:
                self._db.execute("SELECT 1").fetchone()
        except self._db.error_exc:
            return False
        return True

    def close(self) -> None:
        with self._lock:
            self._db.close()


class _PerKeyRateLimiter:
    """Simple fixed-window per-key rate limiter for hosted public routes."""

    def __init__(self, limit_per_minute: int = _HOSTED_RATE_LIMIT_PER_MINUTE) -> None:
        self._limit = limit_per_minute
        self._hits: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.time()
        window = int(now // 60)
        with self._lock:
            count, stored_window = self._hits.get(key, (0, window))
            if stored_window != window:
                count = 0
                stored_window = window
            if count >= self._limit:
                self._hits[key] = (count, stored_window)
                return False
            self._hits[key] = (count + 1, stored_window)
            if len(self._hits) > 10_000:
                cutoff = window - 2
                self._hits = {
                    k: v for k, v in self._hits.items() if v[1] >= cutoff
                }
            return True


_RATE_LIMITER = _PerKeyRateLimiter()


def _hosted_rate_limit_allow(
    handler: SelfHealRequestHandler, key: str
) -> bool:
    """Rate-limit check shared across instances when Postgres-backed.

    Uses ``HostedStateStore.allow_rate`` (DB counter) whenever the
    server's hosted store supports it; falls back to the in-memory
    limiter for SQLite test doubles and non-hosted servers.
    """
    store = getattr(getattr(handler, "server", None), "hosted_store", None)
    allow = getattr(store, "allow_rate", None)
    if allow is not None:
        return bool(allow(key, _HOSTED_RATE_LIMIT_PER_MINUTE))
    return _RATE_LIMITER.allow(key)


def _client_ip(handler: SelfHealRequestHandler) -> str:
    forwarded = handler.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()[:64]
    return handler.client_address[0]


def _json(
    handler: SelfHealRequestHandler, status: HTTPStatus, payload: dict[str, Any]
) -> None:
    handler._send_json(status, payload)


def _html(
    handler: SelfHealRequestHandler,
    status: HTTPStatus,
    html_body: str,
    *,
    allow_inline_script: bool = False,
) -> None:
    body = html_body.encode("utf-8")
    handler.send_response(status.value)
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("X-Request-Id", handler._get_request_id())
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-Frame-Options", "DENY")
    script_src = "script-src 'unsafe-inline'; " if allow_inline_script else ""
    handler.send_header(
        "Content-Security-Policy",
        "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com;"
        f" font-src https://fonts.gstatic.com; {script_src}",
    )
    handler.end_headers()
    handler.wfile.write(body)


def _redirect(handler: SelfHealRequestHandler, location: str) -> None:
    handler.send_response(HTTPStatus.FOUND.value)
    handler.send_header("Location", location)
    handler.send_header("X-Request-Id", handler._get_request_id())
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()


def _state_secret(handler: SelfHealRequestHandler) -> str | None:
    secret = getattr(handler.server, "state_secret", "") or ""
    return secret or None


def _app_slug(handler: SelfHealRequestHandler) -> str | None:
    return getattr(handler.server, "github_app_slug", None) or None


def _hosted_configured(handler: SelfHealRequestHandler) -> bool:
    return _app_slug(handler) is not None and _state_secret(handler) is not None


_CONSOLE_COOKIE = "selfheal_console"
_CONSOLE_SESSION_TTL_SECONDS = 12 * 3600
_PAID_ACTIVE_STATUSES = {"active", "trialing", "past_due"}


def _console_cookie_value(handler: SelfHealRequestHandler, org_id: str) -> str:
    """Mint a signed console-session cookie value: ``org.exp.sig``."""
    secret = _state_secret(handler)
    assert secret is not None
    exp = int(time.time()) + _CONSOLE_SESSION_TTL_SECONDS
    sig = hmac.new(
        secret.encode("utf-8"), f"console:{org_id}:{exp}".encode(), hashlib.sha256
    ).hexdigest()[:32]
    return f"{org_id}.{exp}.{sig}"


def _console_session_org(handler: SelfHealRequestHandler) -> str | None:
    """Return the org_id from a valid console-session cookie, else None."""
    secret = _state_secret(handler)
    if secret is None:
        return None
    raw = handler.headers.get("Cookie", "")
    if not raw:
        return None
    jar = SimpleCookie()
    try:
        jar.load(raw)
    except Exception:
        return None
    morsel = jar.get(_CONSOLE_COOKIE)
    if morsel is None:
        return None
    parts = morsel.value.split(".")
    if len(parts) != 3:
        return None
    org_id, exp_raw, sig = parts
    if not _ORG_ID_RE.match(org_id) or not exp_raw.isdigit():
        return None
    exp = int(exp_raw)
    if exp <= int(time.time()):
        return None
    expected = hmac.new(
        secret.encode("utf-8"),
        f"console:{org_id}:{exp}".encode(),
        hashlib.sha256,
    ).hexdigest()[:32]
    if not hmac.compare_digest(expected, sig):
        return None
    return org_id


def resolve_console_org(handler: SelfHealRequestHandler) -> str | None:
    """Return the authenticated console org, or None — never sends a response.

    Accepts an ``shk_*`` bearer key or a valid console-session cookie.
    """
    token = _bearer_token(handler)
    if token:
        org_id = handler.server.hosted_store.lookup_api_key(token)
        if org_id is not None:
            return org_id
    return _console_session_org(handler)


def _require_console_org(handler: SelfHealRequestHandler) -> str | None:
    """Console auth: ``shk_*`` bearer OR a valid console-session cookie."""
    org_id = resolve_console_org(handler)
    if org_id is None:
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return None
    return org_id


def _sign_state(handler: SelfHealRequestHandler, nonce: str, org_id: str) -> str:
    secret = _state_secret(handler)
    assert secret is not None
    mac = hmac.new(
        secret.encode("utf-8"), f"{nonce}:{org_id}".encode(), hashlib.sha256
    ).hexdigest()[:32]
    return f"{nonce}.{mac}"


def _wants_html(handler: SelfHealRequestHandler) -> bool:
    return "text/html" in (handler.headers.get("Accept") or "")


def _onboarding_page(title: str, body_html: str) -> str:
    """Shared DataPI-styled shell for onboarding pages."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} — SelfHeal</title>
{_FONT_LINKS}{_FAVICON_LINK}  <style>
{_DATA_PI_CSS}
  .ob-wrap {{ max-width: 560px; margin: 0 auto; padding: 3rem 1.25rem; }}
  .ob-eyebrow {{
    font-family: 'IBM Plex Mono', monospace;
    font-size: 11px;
    letter-spacing: .14em;
    text-transform: uppercase;
    color: var(--accent-ink);
  }}
  .ob-label {{
    display: block;
    font-size: 12px;
    font-weight: 600;
    color: var(--ink);
    margin-bottom: .35rem;
  }}
  .ob-card {{
    background: var(--paper);
    border: 1px solid var(--rule);
    border-radius: 14px;
    padding: 2rem;
    margin-top: 1.25rem;
  }}
  .ob-steps {{ margin: 1.25rem 0; padding-left: 1.25rem; }}
  .ob-steps li {{ margin: .5rem 0; }}
  code {{
    font-family: 'IBM Plex Mono', monospace;
    font-size: .85em;
    background: var(--canvas);
    padding: .15rem .4rem;
    border-radius: 4px;
  }}
  .ob-form {{ display: flex; gap: .6rem; margin-top: 1rem; }}
  .ob-form input {{
    flex: 1;
    padding: .6rem .8rem;
    border: 1px solid var(--rule);
    border-radius: 8px;
    font: inherit;
    background: var(--paper);
    color: var(--ink);
  }}
  .ob-form button, .btn {{
    display: inline-block;
    padding: .6rem 1.1rem;
    border-radius: 8px;
    border: 1px solid var(--ink);
    background: var(--ink);
    color: var(--paper);
    font: inherit;
    font-weight: 600;
    text-decoration: none;
    cursor: pointer;
  }}
  .btn.ghost {{ background: transparent; color: var(--ink); }}
  .ob-token {{
    word-break: break-all;
    background: var(--canvas);
    border: 1px solid var(--rule);
    border-radius: 8px;
    padding: .75rem 1rem;
    font-family: 'IBM Plex Mono', monospace;
    font-size: .85rem;
    display: none;
  }}
  .ob-note {{ font-size: .85rem; color: var(--muted); }}
  .ob-form {{ flex-wrap: wrap; }}
  .ob-form .ob-label {{ flex-basis: 100%; }}
  .ob-form input {{ min-width: 0; }}
</style></head><body>
<a class="skip-link" href="#main-content">Skip to main content</a>
<main id="main-content" class="ob-wrap">
  <div class="ob-eyebrow">SelfHeal · Onboarding</div>
  <h1 class="page-title">{html.escape(title)}</h1>
  <div class="ob-card">
{body_html}
  </div>
</main>
</body></html>"""


def _onboarding_error(
    handler: SelfHealRequestHandler, status: HTTPStatus, detail: str
) -> None:
    """Error response for browser-facing onboarding routes (HTML) or API (JSON)."""
    if _wants_html(handler):
        body = (
            '<p style="margin-top:0">' + html.escape(detail) + "</p>"
            '<p><a class="btn ghost" href="/start">Back to setup</a></p>'
        )
        _html(handler, status, _onboarding_page("Something went wrong", body))
    else:
        _json(handler, status, {"error": detail})


def _handle_start(handler: SelfHealRequestHandler) -> None:
    """GET /start — public onboarding entry point."""
    if not _hosted_rate_limit_allow(handler, f"start:{_client_ip(handler)}"):
        _onboarding_error(handler, HTTPStatus.TOO_MANY_REQUESTS, "rate_limited")
        return
    body = """
<p style="margin-top:0">SelfHeal watches your APIs for schema drift and opens
verified draft pull requests when upstream contracts change.</p>
<ol class="ob-steps">
  <li>Enter your <strong>GitHub organization or username</strong> — this becomes
your SelfHeal org.</li>
  <li>Install the SelfHeal GitHub App on the repositories you want monitored.</li>
  <li>Run <code>selfheal connect</code> with the one-time token shown after
install to get your org API key and console access.</li>
</ol>
<p class="ob-note">Requires <code>pip install datapi-selfheal</code> for the CLI.
Free plan includes 30 requests/min and 10 model generations.</p>
<form class="ob-form" method="get" action="/install/link">
  <label class="ob-label" for="org-id">GitHub organization or username</label>
  <input id="org-id" name="org_id" required maxlength="128"
    pattern="[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
    placeholder="github-org-or-username" autocomplete="off">
  <button type="submit">Continue to GitHub</button>
</form>"""
    _html(handler, HTTPStatus.OK, _onboarding_page("Connect your GitHub org", body))


def _handle_install_link(handler: SelfHealRequestHandler, query: dict[str, list[str]]) -> None:
    org_vals = query.get("org_id")
    org_id = org_vals[0].strip() if org_vals else ""
    if not org_id or not _ORG_ID_RE.match(org_id):
        _onboarding_error(
            handler, HTTPStatus.BAD_REQUEST, "missing or invalid org_id"
        )
        return
    if not _hosted_configured(handler):
        _onboarding_error(handler, HTTPStatus.SERVICE_UNAVAILABLE, "not_configured")
        return
    if not _hosted_rate_limit_allow(handler, f"install-link:{org_id}:{_client_ip(handler)}"):
        _onboarding_error(handler, HTTPStatus.TOO_MANY_REQUESTS, "rate_limited")
        return
    store: HostedStateStore = handler.server.hosted_store
    nonce = store.issue_state_nonce(org_id)
    state = _sign_state(handler, nonce, org_id)
    slug = _app_slug(handler)
    assert slug is not None
    install_url = (
        f"https://github.com/apps/{urllib.parse.quote(slug, safe='')}"
        f"/installations/new?state={urllib.parse.quote(state, safe='')}"
    )
    if _wants_html(handler):
        _redirect(handler, install_url)
        return
    _json(handler, HTTPStatus.OK, {"install_url": install_url})


def _handle_install_callback(
    handler: SelfHealRequestHandler, query: dict[str, list[str]]
) -> None:
    if not _hosted_rate_limit_allow(handler, f"install-callback:{_client_ip(handler)}"):
        _onboarding_error(handler, HTTPStatus.TOO_MANY_REQUESTS, "rate_limited")
        return
    if not _hosted_configured(handler):
        _onboarding_error(handler, HTTPStatus.SERVICE_UNAVAILABLE, "not_configured")
        return
    state = (query.get("state") or [""])[0].strip()
    installation_raw = (query.get("installation_id") or [""])[0].strip()
    setup_action = (query.get("setup_action") or [""])[0].strip()
    if not state or "." not in state or not installation_raw.isdigit():
        _onboarding_error(
            handler,
            HTTPStatus.BAD_REQUEST,
            "This install link is invalid or incomplete — start again from "
            "/start.",
        )
        return
    nonce, mac = state.rsplit(".", 1)
    store: HostedStateStore = handler.server.hosted_store
    claimed_org = store.consume_state_nonce(nonce)
    if claimed_org is None:
        _onboarding_error(
            handler,
            HTTPStatus.BAD_REQUEST,
            "This install link expired or was already used — start again "
            "from /start.",
        )
        return
    expected = _sign_state(handler, nonce, claimed_org).rsplit(".", 1)[1]
    if not hmac.compare_digest(expected, mac):
        _onboarding_error(
            handler, HTTPStatus.BAD_REQUEST, "Invalid install state signature."
        )
        return
    installation_id = int(installation_raw)
    if setup_action not in {"install", "update"}:
        _onboarding_error(
            handler,
            HTTPStatus.BAD_REQUEST,
            f"Unsupported setup_action: {setup_action}",
        )
        return

    # Prove the claimed org_id is the GitHub account that installed the app.
    # Without this check anyone could mint an install link for an arbitrary
    # org_id and take over that tenant namespace.
    auth = getattr(handler.server, "github_app_auth", None)
    org_id = claimed_org
    if auth is not None:
        try:
            account_login = auth.get_installation_account_login(installation_id)
        except GitHubAPIError:
            logger.warning(
                "install callback: could not verify installation %s",
                installation_id,
            )
            _onboarding_error(
                handler,
                HTTPStatus.BAD_GATEWAY,
                "Could not verify the GitHub installation — please try again.",
            )
            return
        if account_login.lower() != claimed_org.lower():
            _onboarding_error(
                handler,
                HTTPStatus.FORBIDDEN,
                f"org_id '{claimed_org}' does not match the GitHub account "
                f"'{account_login}' that installed the app. Start again from "
                "/start with your GitHub org or username.",
            )
            return
        org_id = account_login
    else:
        logger.warning(
            "install callback: github_app_auth not configured — skipping "
            "org/account verification for org %s",
            org_id,
        )

    install_token = store.issue_install_token(org_id, installation_id)
    # Token travels in the URL fragment — never logged by servers/proxies.
    _redirect(handler, f"/install/done#token={urllib.parse.quote(install_token, safe='')}")


def _read_json_body(handler: SelfHealRequestHandler) -> dict[str, Any] | None:
    """Read + parse a JSON object body; sends 400 and returns None on failure."""
    length = handler.headers.get("Content-Length")
    try:
        size = int(length) if length else 0
    except ValueError:
        size = 0
    if size <= 0 or size > 64 * 1024:
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid body"})
        return None
    try:
        body: Any = json.loads(handler.rfile.read(size).decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid JSON body"})
        return None
    if not isinstance(body, dict):
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "expected JSON object"})
        return None
    return body


def _bearer_token(handler: SelfHealRequestHandler) -> str:
    auth = handler.headers.get("Authorization", "").strip()
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return ""


def _require_api_key(handler: SelfHealRequestHandler) -> str | None:
    """Authenticate via ``shk_*`` bearer; returns org_id or None (401 sent)."""
    token = _bearer_token(handler)
    org_id = handler.server.hosted_store.lookup_api_key(token)
    if org_id is None:
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "invalid or revoked api key"})
        return None
    return org_id


def _handle_connect_exchange(handler: SelfHealRequestHandler) -> None:
    if not _hosted_rate_limit_allow(handler, f"connect-exchange:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    body = _read_json_body(handler)
    if body is None:
        return
    install_token = str(body.get("install_token") or "").strip()
    if not install_token:
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "missing install_token"})
        return
    store: HostedStateStore = handler.server.hosted_store
    consumed = store.consume_install_token(install_token)
    if consumed is None:
        _json(
            handler,
            HTTPStatus.UNAUTHORIZED,
            {"error": "install token invalid, expired, or already used"},
        )
        return
    org_id, installation_id = consumed
    key_id, api_key = store.issue_api_key(org_id)
    _json(
        handler,
        HTTPStatus.OK,
        {
            "org_id": org_id,
            "api_key": api_key,
            "key_id": key_id,
            "installation_id": installation_id,
        },
    )


def _handle_connect_verify(handler: SelfHealRequestHandler) -> None:
    org_id = _require_api_key(handler)
    if org_id is not None:
        _json(handler, HTTPStatus.OK, {"org_id": org_id})


def _handle_connect_rotate(handler: SelfHealRequestHandler) -> None:
    token = _bearer_token(handler)
    org_id = handler.server.hosted_store.lookup_api_key(token)
    if org_id is None:
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "invalid or revoked api key"})
        return
    if not _hosted_rate_limit_allow(handler, f"connect-rotate:{org_id}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    store: HostedStateStore = handler.server.hosted_store
    store.revoke_key_by_hash(token)
    key_id, api_key = store.issue_api_key(org_id)
    _json(handler, HTTPStatus.OK, {"org_id": org_id, "api_key": api_key, "key_id": key_id})


def _handle_connect_key_delete(
    handler: SelfHealRequestHandler, key_id: str
) -> None:
    org_id = _require_api_key(handler)
    if org_id is None:
        return
    store: HostedStateStore = handler.server.hosted_store
    if not store.revoke_api_key(org_id, key_id):
        _json(handler, HTTPStatus.NOT_FOUND, {"error": "key not found"})
        return
    _json(handler, HTTPStatus.OK, {"revoked": True, "key_id": key_id})


def _handle_connect_bind(handler: SelfHealRequestHandler) -> None:
    org_id = _require_api_key(handler)
    if org_id is None:
        return
    if not _hosted_rate_limit_allow(handler, f"connect-bind:{org_id}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    body = _read_json_body(handler)
    if body is None:
        return
    installation_raw = body.get("installation_id")
    repo = str(body.get("repo") or "").strip()
    base_branch = str(body.get("base_branch") or "").strip() or "main"
    models_map = body.get("models_map") or {}
    if (
        not isinstance(installation_raw, int)
        or isinstance(installation_raw, bool)
        or installation_raw <= 0
        or not repo
        or len(repo) > 256
        or not isinstance(models_map, dict)
        or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in models_map.items()
        )
    ):
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {
                "error": "expected {installation_id:int, repo:str, "
                "base_branch?:str, models_map?:{name:path}}"
            },
        )
        return
    store: HostedStateStore = handler.server.hosted_store
    registry = handler.server.installation_registry
    installation = registry.get_by_installation(installation_raw)
    owns_via_registry = (
        installation is not None and installation.org_id == org_id
    )
    owns_via_token = store.org_owns_installation(org_id, installation_raw)
    if not (owns_via_registry or owns_via_token):
        _json(
            handler,
            HTTPStatus.FORBIDDEN,
            {"error": "installation_id is not bound to this org"},
        )
        return
    store.upsert_repo_binding(
        org_id=org_id,
        installation_id=installation_raw,
        repo=repo,
        base_branch=base_branch,
        models_map=dict(models_map),
    )
    _json(
        handler,
        HTTPStatus.OK,
        {
            "bound": True,
            "org_id": org_id,
            "repo": repo,
            "installation_id": installation_raw,
        },
    )


def _stripe_checkout_session(
    handler: SelfHealRequestHandler, org_id: str, plan: str
) -> tuple[dict[str, Any] | None, str | None]:
    """Create a Stripe Checkout Session; returns ``(session, error_code)``."""
    stripe_api = getattr(handler.server, "stripe_api", None)
    if stripe_api is None:
        return None, "not_configured"
    price_ids = getattr(handler.server, "stripe_price_ids", {}) or {}
    price_id = price_ids.get(plan, "")
    if not price_id:
        return None, "unknown_plan"
    base = getattr(handler.server, "public_base_url", "http://127.0.0.1:8080")
    try:
        session = stripe_api.post_form(
            "/v1/checkout/sessions",
            {
                "mode": "subscription",
                "client_reference_id": org_id,
                "metadata[org_id]": org_id,
                "metadata[plan]": plan,
                "subscription_data[metadata][org_id]": org_id,
                "subscription_data[metadata][plan]": plan,
                "line_items[0][price]": price_id,
                "line_items[0][quantity]": "1",
                "success_url": f"{base}/console?billing=success",
                "cancel_url": f"{base}/console?billing=cancel",
            },
        )
    except StripeAPIError:
        return None, "billing_provider_error"
    url = session.get("url")
    if not isinstance(url, str) or not url:
        return None, "billing_provider_error"
    return session, None


def _stripe_portal_url(handler: SelfHealRequestHandler, org_id: str) -> str | None:
    """Create a Stripe Billing Portal session; returns the URL or None."""
    stripe_api = getattr(handler.server, "stripe_api", None)
    if stripe_api is None:
        return None
    sub = handler.server.billing_store.get_subscription(org_id)
    customer_id = sub.stripe_customer_id
    if not customer_id:
        return None
    base = getattr(handler.server, "public_base_url", "http://127.0.0.1:8080")
    try:
        session = stripe_api.post_form(
            "/v1/billing_portal/sessions",
            {
                "customer": customer_id,
                "return_url": f"{base}/console",
            },
        )
    except StripeAPIError:
        return None
    url = session.get("url")
    return url if isinstance(url, str) and url else None


def _has_active_paid_subscription(handler: SelfHealRequestHandler, org_id: str) -> bool:
    sub = handler.server.billing_store.get_subscription(org_id)
    return sub.status in _PAID_ACTIVE_STATUSES and sub.plan.value != "free"


def _handle_billing_checkout(handler: SelfHealRequestHandler) -> None:
    org_id = _require_api_key(handler)
    if org_id is None:
        return
    if not _hosted_rate_limit_allow(handler, f"billing-checkout:{org_id}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if getattr(handler.server, "stripe_api", None) is None:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    body = _read_json_body(handler)
    if body is None:
        return
    plan = str(body.get("plan") or "").strip().lower()
    if plan == "free":
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": "free plan has no checkout; use portal to manage"},
        )
        return
    if _has_active_paid_subscription(handler, org_id):
        portal_url = _stripe_portal_url(handler, org_id)
        _json(
            handler,
            HTTPStatus.CONFLICT,
            {
                "error": "already_subscribed",
                "detail": "org already has an active paid subscription; "
                "use the billing portal to change plans",
                "portal_url": portal_url,
            },
        )
        return
    session, err = _stripe_checkout_session(handler, org_id, plan)
    if err == "unknown_plan":
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": f"unknown or unconfigured plan: {plan!r}"},
        )
        return
    if session is None:
        _json(handler, HTTPStatus.BAD_GATEWAY, {"error": err or "billing_provider_error"})
        return
    _json(
        handler,
        HTTPStatus.OK,
        {"checkout_url": session.get("url"), "session_id": session.get("id")},
    )


def _handle_billing_portal(handler: SelfHealRequestHandler) -> None:
    org_id = _require_api_key(handler)
    if org_id is None:
        return
    if not _hosted_rate_limit_allow(handler, f"billing-portal:{org_id}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if getattr(handler.server, "stripe_api", None) is None:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    url = _stripe_portal_url(handler, org_id)
    if url is None:
        _json(
            handler,
            HTTPStatus.CONFLICT,
            {"error": "no stripe customer for org; complete checkout first"},
        )
        return
    _json(handler, HTTPStatus.OK, {"portal_url": url})


def _handle_billing_upgrade(handler: SelfHealRequestHandler, query: dict[str, list[str]]) -> None:
    """GET /billing/upgrade?plan=pro|team — browser checkout redirect.

    Accepts the console-session cookie (or ``shk_*`` bearer) so the
    self-serve billing card on ``/console`` works without JavaScript.
    """
    org_id = _require_console_org(handler)
    if org_id is None:
        return
    if not _hosted_rate_limit_allow(handler, f"billing-upgrade:{org_id}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if getattr(handler.server, "stripe_api", None) is None:
        _redirect(handler, "/console?billing=error")
        return
    plan_vals = query.get("plan")
    plan = plan_vals[0].strip().lower() if plan_vals else ""
    if plan not in {"pro", "team"}:
        _redirect(handler, "/console?billing=error")
        return
    if _has_active_paid_subscription(handler, org_id):
        portal_url = _stripe_portal_url(handler, org_id)
        _redirect(handler, portal_url or "/console?billing=error")
        return
    session, _err = _stripe_checkout_session(handler, org_id, plan)
    url = session.get("url") if session else None
    _redirect(handler, url if isinstance(url, str) and url else "/console?billing=error")


def _handle_billing_manage(handler: SelfHealRequestHandler) -> None:
    """GET /billing/manage — browser redirect to the Stripe portal."""
    org_id = _require_console_org(handler)
    if org_id is None:
        return
    if not _hosted_rate_limit_allow(handler, f"billing-manage:{org_id}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if getattr(handler.server, "stripe_api", None) is None:
        _redirect(handler, "/console?billing=error")
        return
    url = _stripe_portal_url(handler, org_id)
    _redirect(handler, url or "/console?billing=no_subscription")


def _handle_jobs_digest(handler: SelfHealRequestHandler) -> None:
    jobs_token = getattr(handler.server, "jobs_token", "") or ""
    if not jobs_token:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    if not _hosted_rate_limit_allow(handler, f"jobs-digest:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if not hmac.compare_digest(_bearer_token(handler), jobs_token):
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return
    idem_key = handler.headers.get("Idempotency-Key", "").strip()
    store: HostedStateStore = handler.server.hosted_store
    if idem_key:
        prior = store.get_idempotency(idem_key)
        if prior is not None:
            _json(handler, HTTPStatus.OK, {**prior, "deduplicated": True})
            return
        if not store.begin_idempotency(idem_key):
            _json(handler, HTTPStatus.CONFLICT, {"error": "request in progress"})
            return
    raw_len = handler.headers.get("Content-Length", "")
    body: dict[str, Any] = {}
    try:
        has_body = bool(raw_len) and int(raw_len) > 0
    except ValueError:
        has_body = False
    if has_body:
        parsed_body = _read_json_body(handler)
        if parsed_body is None:
            return
        body = parsed_body
    org_id = str(body.get("org_id") or "").strip() or None
    try:
        days = float(body.get("days", 7))
    except (TypeError, ValueError):
        days = 7.0
    days = min(max(days, 0.04), 90.0)
    result = run_org_digests(handler.server, days=days, org_id=org_id)
    result["days"] = days
    if idem_key:
        store.finish_idempotency(idem_key, result)
    _json(handler, HTTPStatus.OK, result)


def _handle_jobs_revert(handler: SelfHealRequestHandler) -> None:
    """POST /jobs/revert — open a draft PR restoring pre-remediation source."""
    jobs_token = getattr(handler.server, "jobs_token", "") or ""
    if not jobs_token:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    if not _hosted_rate_limit_allow(handler, f"jobs-revert:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if not hmac.compare_digest(_bearer_token(handler), jobs_token):
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return
    idem_key = handler.headers.get("Idempotency-Key", "").strip()
    store: HostedStateStore = handler.server.hosted_store
    if idem_key:
        prior = store.get_idempotency(idem_key)
        if prior is not None:
            _json(handler, HTTPStatus.OK, {**prior, "deduplicated": True})
            return
        if not store.begin_idempotency(idem_key):
            _json(handler, HTTPStatus.CONFLICT, {"error": "request in progress"})
            return

    body = _read_json_body(handler)
    if body is None:
        return
    org_id = str(body.get("org_id") or "").strip()
    repo = str(body.get("repo") or "").strip()
    model_name = str(body.get("model_name") or "").strip()
    if not org_id or not repo or not model_name:
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": "expected {org_id, repo, model_name}"},
        )
        return

    run_row = store.latest_pr_opened_run(org_id, repo, model_name)
    if run_row is None:
        result = {
            "reverted": False,
            "error": "no pr_opened auto-heal run found",
        }
        if idem_key:
            store.finish_idempotency(idem_key, result)
        _json(handler, HTTPStatus.NOT_FOUND, result)
        return

    auth = getattr(handler.server, "github_app_auth", None)
    if auth is None:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    binding = store.get_repo_binding(org_id, repo)
    if binding is None:
        _json(handler, HTTPStatus.NOT_FOUND, {"error": "no repo binding"})
        return
    if "/" not in repo:
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "repo must be owner/name"})
        return
    owner, repo_name = repo.split("/", 1)
    installation_id = int(binding["installation_id"])
    base_branch = str(binding["base_branch"])
    model_path = run_row["model_path"]
    fingerprint = run_row["fingerprint"]

    try:
        base_sha = auth.get_branch_sha(
            installation_id, owner, repo_name, base_branch
        )
        commit = auth.get_commit(installation_id, owner, repo_name, base_sha)
        tree_obj = commit.get("tree") if isinstance(commit, dict) else None
        base_tree_sha = (
            str(tree_obj.get("sha"))
            if isinstance(tree_obj, dict) and tree_obj.get("sha")
            else ""
        )
        if not base_tree_sha:
            raise ValueError("base commit missing tree.sha")
        blob_sha = auth.create_blob(
            installation_id,
            owner,
            repo_name,
            run_row["original_source"].encode("utf-8"),
        )
        tree_sha = auth.create_tree(
            installation_id,
            owner,
            repo_name,
            base_tree_sha,
            [
                {
                    "path": model_path,
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha,
                }
            ],
        )
        revert_sha = auth.create_commit(
            installation_id,
            owner,
            repo_name,
            f"revert(selfheal): restore {model_name} schema",
            tree_sha,
            [base_sha],
        )
        revert_ref = (
            f"selfheal-revert/{model_name.lower()}-{fingerprint[:8]}"
        )
        auth.create_ref(installation_id, owner, repo_name, revert_ref, revert_sha)
        client = auth.client_for_installation(installation_id)
        pr_payload = client.open_pull_request(
            owner=owner,
            repo=repo_name,
            title=f"revert(selfheal): restore {model_name} schema",
            head=revert_ref,
            base=base_branch,
            body=(
                "## SelfHeal Revert\n\n"
                f"Restores `{model_path}` to the pre-remediation source "
                f"from auto-heal run `{run_row['run_id']}` "
                f"(fingerprint `{fingerprint}`).\n\n"
                f"Original remediation PR: {run_row.get('pr_url') or 'n/a'}\n"
            ),
            draft=True,
        )
        raw_url = pr_payload.get("html_url")
        pr_url = str(raw_url) if isinstance(raw_url, str) and raw_url else None
    except Exception as exc:  # noqa: BLE001 - report provider failure
        logger.warning("jobs_revert failed org=%s repo=%s: %s", org_id, repo, exc)
        result = {"reverted": False, "error": "revert_failed", "detail": str(exc)[:300]}
        if idem_key:
            store.finish_idempotency(idem_key, result)
        _json(handler, HTTPStatus.BAD_GATEWAY, result)
        return

    store.record_repair_run(
        org_id=org_id,
        repo=repo,
        model_name=model_name,
        model_path=model_path,
        fingerprint=fingerprint,
        original_source=run_row["original_source"],
        status="reverted",
        pr_url=pr_url,
    )
    result = {
        "reverted": True,
        "org_id": org_id,
        "repo": repo,
        "model_name": model_name,
        "run_id": run_row["run_id"],
        "pr_url": pr_url,
    }
    if idem_key:
        store.finish_idempotency(idem_key, result)
    _json(handler, HTTPStatus.OK, result)


def run_org_digests(
    server: Any, *, days: float = 7.0, org_id: str | None = None
) -> dict[str, Any]:
    """Build (and email, when configured) a per-org weekly drift digest."""
    registry = server.installation_registry
    ledger = server.drift_ledger
    orgs = [org_id] if org_id else registry.list_org_ids()
    since = time.time() - days * 86400.0
    email_notifier = getattr(server, "email_notifier", None)
    results: dict[str, Any] = {"orgs": {}, "emailed": []}
    for org in orgs:
        events = ledger.list_events(org_id=org, since=since, limit=1000)
        by_model: dict[str, int] = {}
        by_kind: dict[str, int] = {}
        prs = 0
        for event in events:
            if event.has_drift:
                by_model[event.model_name] = by_model.get(event.model_name, 0) + 1
                for kind in event.issue_kinds:
                    by_kind[kind] = by_kind.get(kind, 0) + 1
            if event.pr_url:
                prs += 1
        top_models = dict(
            sorted(by_model.items(), key=lambda kv: -kv[1])[:10]
        )
        issue_kinds = dict(sorted(by_kind.items()))
        digest: dict[str, Any] = {
            "events": len(events),
            "drift_events": sum(by_model.values()),
            "prs_opened": prs,
            "top_models": top_models,
            "issue_kinds": issue_kinds,
        }
        results["orgs"][org] = digest
        if email_notifier is not None and int(digest["drift_events"]) > 0:
            lines = [
                f"SelfHeal weekly digest — last {days:g} days",
                f"Org: {org}",
                f"Drift events: {digest['drift_events']} "
                f"(PRs opened: {prs})",
                "",
                "Top models:",
            ]
            for model, count in top_models.items():
                lines.append(f"  - {model}: {count}")
            if issue_kinds:
                lines.append("")
                lines.append("Issue kinds:")
                for kind, count in issue_kinds.items():
                    lines.append(f"  - {kind}: {count}")
            body_text = "\n".join(lines) + "\n"
            if email_notifier.send_digest(
                org, f"[SelfHeal] Weekly digest ({org})", body_text
            ):
                results["emailed"].append(org)
    return results


# Lease names electing which instance runs each periodic job. The lease
# TTL is renewed every cycle; a dead holder's lease expires and another
# instance claims it on its next tick (failover).
_DIGEST_LEASE = "digest"
_SPECWATCH_LEASE = "specwatch"
_INSTANCE_ID = f"{socket.gethostname()}:{os.getpid()}"


def _scheduler_lock_held(
    server: Any, lease_name: str, ttl_seconds: float
) -> bool:
    """True when this instance may run the scheduled cycle.

    Claims a row in ``scheduler_leases`` — an atomic lease that works
    through transaction-mode poolers (Neon/Supabase), unlike session
    advisory locks. On SQLite or test doubles without a hosted store
    there is no cross-instance contention, so this returns True,
    preserving single-process behavior.
    """
    store = getattr(server, "hosted_store", None)
    claim = getattr(store, "claim_scheduler_lease", None)
    if claim is None:
        return True
    return bool(claim(lease_name, _INSTANCE_ID, ttl_seconds))


def start_digest_scheduler(server: Any, *, interval_seconds: float) -> threading.Thread:
    """In-process weekly digest fallback (SELFHEAL_DIGEST_SCHEDULER=inprocess)."""

    def _loop() -> None:
        while True:
            time.sleep(interval_seconds)
            if not _scheduler_lock_held(
                server, _DIGEST_LEASE, max(interval_seconds, 60.0)
            ):
                continue
            try:
                run_org_digests(server)
            except Exception:
                logger.exception("digest run failed")

    thread = threading.Thread(target=_loop, name="selfheal-digest", daemon=True)
    thread.start()
    return thread


def start_specwatch_scheduler(
    server: Any, *, interval_seconds: float
) -> threading.Thread:
    """In-process hourly spec-watch poller (EXP-19)."""

    def _loop() -> None:
        while True:
            time.sleep(interval_seconds)
            if not _scheduler_lock_held(
                server, _SPECWATCH_LEASE, max(interval_seconds, 60.0)
            ):
                continue
            try:
                run_spec_watch_cycle(server.hosted_store)
            except Exception:
                logger.exception("spec-watch cycle failed")

    thread = threading.Thread(target=_loop, name="selfheal-specwatch", daemon=True)
    thread.start()
    return thread


def _handle_org_settings_patch(
    handler: SelfHealRequestHandler, org_id: str
) -> None:
    """PATCH /orgs/<id>/settings — per-org alerting/auto-heal settings."""
    caller_org = _require_api_key(handler)
    if caller_org is None:
        return
    if caller_org != org_id:
        _json(handler, HTTPStatus.FORBIDDEN, {"error": "org_id mismatch"})
        return
    if not _hosted_rate_limit_allow(handler, f"org-settings:{caller_org}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    body = _read_json_body(handler)
    if body is None:
        return
    allowed = {
        "auto_heal_enabled",
        "auto_heal_allowed_kinds",
        "alert_email",
        "pagerduty_routing_key",
    }
    unknown = set(body) - allowed
    if unknown:
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": f"unknown settings fields: {sorted(unknown)}"},
        )
        return
    auto_heal = body.get("auto_heal_enabled")
    if auto_heal is not None and not isinstance(auto_heal, bool):
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": "auto_heal_enabled must be a boolean"},
        )
        return
    allowed_kinds = body.get("auto_heal_allowed_kinds")
    if allowed_kinds is not None and (
        not isinstance(allowed_kinds, list)
        or not all(isinstance(k, str) for k in allowed_kinds)
    ):
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": "auto_heal_allowed_kinds must be a list of strings"},
        )
        return
    for field in ("alert_email", "pagerduty_routing_key"):
        value = body.get(field)
        if value is not None and not isinstance(value, str):
            _json(
                handler,
                HTTPStatus.BAD_REQUEST,
                {"error": f"{field} must be a string"},
            )
            return
    registry = handler.server.installation_registry
    record = registry.update_org_settings(
        org_id,
        auto_heal_enabled=auto_heal,
        auto_heal_allowed_kinds=allowed_kinds,
        alert_email=body.get("alert_email"),
        pagerduty_routing_key=body.get("pagerduty_routing_key"),
    )
    if record is None:
        _json(handler, HTTPStatus.NOT_FOUND, {"error": "unknown org"})
        return
    _json(
        handler,
        HTTPStatus.OK,
        {
            "org_id": org_id,
            "auto_heal_enabled": record.auto_heal_enabled,
            "auto_heal_allowed_kinds": list(record.auto_heal_allowed_kinds),
            "alert_email": record.alert_email,
            "pagerduty_routing_key_set": record.pagerduty_routing_key is not None,
        },
    )


def _handle_install_done(handler: SelfHealRequestHandler) -> None:
    base = getattr(handler.server, "public_base_url", "") or ""
    connect_cmd = (
        f"selfheal connect --server {html.escape(base)} --token <token>"
        if base
        else "selfheal connect --token <token>"
    )
    body = f"""
<p style="margin-top:0">The SelfHeal GitHub App is installed. Copy this
one-time install token (valid 10 minutes), then run:</p>
<p><code>{connect_cmd}</code></p>
<p class="ob-note">The CLI exchanges the token for your org API key
(<code>shk_*</code>), links this repo, and prints your console sign-in URL.</p>
<div class="ob-token" id="token" role="status" aria-live="polite"></div>
<p aria-live="polite"><button class="btn" id="copy" type="button">Copy token</button></p>
<p class="ob-note" id="manual" hidden>Token: <code id="tokval"></code></p>
<noscript><p class="ob-note" style="color:var(--danger)">JavaScript is
disabled — the token is in this page's URL fragment. Copy everything after
<code>#token=</code> from the address bar manually.</p></noscript>
<script>
(function(){{
  var m = /[#&]token=([^&]+)/.exec(location.hash + '&');
  var tok = m ? decodeURIComponent(m[1]) : '';
  var el = document.getElementById('token');
  if (tok) {{ el.textContent = tok; el.style.display='block';
    document.getElementById('copy').onclick = function(){{
      navigator.clipboard.writeText(tok).then(function(){{
        document.getElementById('copy').textContent='Copied';
      }});
    }};
  }} else {{
    document.getElementById('manual').hidden = false;
    document.getElementById('copy').hidden = true;
  }}
}})();
</script>"""
    _html(
        handler,
        HTTPStatus.OK,
        _onboarding_page("Install complete", body),
        allow_inline_script=True,
    )


def _handle_connect_specs_list(handler: SelfHealRequestHandler) -> None:
    org_id = _require_api_key(handler)
    if org_id is None:
        return
    specs = handler.server.hosted_store.list_watched_specs(org_id)
    _json(handler, HTTPStatus.OK, {"org_id": org_id, "specs": specs})


def _handle_connect_specs_add(handler: SelfHealRequestHandler) -> None:
    org_id = _require_api_key(handler)
    if org_id is None:
        return
    body = _read_json_body(handler)
    if body is None:
        return
    repo = str(body.get("repo") or "").strip()
    spec_url = str(body.get("spec_url") or "").strip()
    if not repo or "/" not in repo:
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "repo must be owner/name"})
        return
    if not spec_url.startswith(("https://", "http://")):
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": "spec_url must be http(s)"},
        )
        return
    store: HostedStateStore = handler.server.hosted_store
    if store.get_repo_binding(org_id, repo) is None:
        _json(handler, HTTPStatus.NOT_FOUND, {"error": "no repo binding"})
        return
    if store.count_watched_specs(org_id) >= MAX_WATCHED_SPECS_PER_ORG:
        _json(handler, HTTPStatus.CONFLICT, {"error": "spec_watch_limit"})
        return
    store.upsert_watched_spec(org_id, repo, spec_url)
    _json(handler, HTTPStatus.OK, {"org_id": org_id, "repo": repo, "spec_url": spec_url})


def _handle_jobs_spec_watch(handler: SelfHealRequestHandler) -> None:
    """POST /jobs/spec-watch — one poll cycle over watched specs (JOBS_TOKEN)."""
    jobs_token = getattr(handler.server, "jobs_token", "") or ""
    if not jobs_token:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    if not _hosted_rate_limit_allow(handler, f"jobs-specwatch:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if not hmac.compare_digest(_bearer_token(handler), jobs_token):
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return
    body = _read_json_body(handler) or {}
    org_id = str(body.get("org_id") or "").strip() or None
    summary = run_spec_watch_cycle(handler.server.hosted_store, org_id=org_id)
    _json(handler, HTTPStatus.OK, summary)


_BILLING_NOTICES = {
    "success": "Subscription activated — your plan is now live.",
    "cancel": "Checkout canceled — no charge was made.",
    "no_subscription": "No billing account yet — choose a plan below.",
    "error": "Billing is unavailable right now — please try again later.",
}


def _exchange_console_key(handler: SelfHealRequestHandler, token: str) -> str | None:
    """Validate an ``shk_*`` key and return its org_id, else None."""
    return handler.server.hosted_store.lookup_api_key(token)


def _issue_console_session(handler: SelfHealRequestHandler, org_id: str) -> None:
    """Set the signed console-session cookie and redirect to ``/console``."""
    value = _console_cookie_value(handler, org_id)
    base = getattr(handler.server, "public_base_url", "") or ""
    secure_attr = "; Secure" if base.startswith("https://") else ""
    handler.send_response(HTTPStatus.FOUND.value)
    handler.send_header("Location", "/console")
    handler.send_header(
        "Set-Cookie",
        f"{_CONSOLE_COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict;"
        f" Max-Age={_CONSOLE_SESSION_TTL_SECONDS}{secure_attr}",
    )
    handler.send_header("X-Request-Id", handler._get_request_id())
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()


def _handle_console_key_signin(handler: SelfHealRequestHandler, token: str) -> None:
    """GET /console?key=shk_… — legacy key exchange for printed links.

    Browsers cannot send ``Authorization`` headers on navigation, so the
    console offers a one-time key exchange: validate the key, set an
    HttpOnly SameSite=Strict cookie, and redirect to the clean URL.
    New links use ``/console#key=…`` + POST ``/console/session`` so the
    key never appears in a request URL; this GET path remains for
    backward compatibility with already-printed links.
    """
    if not _hosted_rate_limit_allow(handler, f"console-signin:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    org_id = _exchange_console_key(handler, token)
    if org_id is None:
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "invalid or revoked api key"})
        return
    if _state_secret(handler) is None:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    _issue_console_session(handler, org_id)


def _read_form_field(handler: SelfHealRequestHandler, name: str) -> str | None:
    """Read one field from an ``application/x-www-form-urlencoded`` body."""
    ctype = (handler.headers.get("Content-Type") or "").split(";")[0].strip().lower()
    if ctype != "application/x-www-form-urlencoded":
        return None
    length = handler.headers.get("Content-Length")
    try:
        size = int(length) if length else 0
    except ValueError:
        size = 0
    if size <= 0 or size > 8 * 1024:
        return None
    try:
        raw = handler.rfile.read(size).decode("utf-8")
    except UnicodeDecodeError:
        return None
    values = urllib.parse.parse_qs(raw).get(name)
    if not values:
        return None
    return values[0].strip()


def _console_signin_page(error: str | None = None) -> str:
    """Console sign-in form; posts the key so it never enters a URL."""
    notice = ""
    if error:
        notice = (
            f'<p class="ob-note" role="alert" style="color:var(--danger, #b42318)">'
            f"{html.escape(error)}</p>"
        )
    return f"""
<p style="margin-top:0">Sign in with your organization API key
(<code>shk_*</code>) to view integration health, drift events, and
remediation proposals.</p>
{notice}
<p class="ob-note">Your key is exchanged for a signed session cookie and is
never stored by this page. New here? <a href="/start">Set up SelfHeal</a>
first — the install flow prints your key and console link.</p>
<form class="ob-form" id="console-signin-form" method="post"
  action="/console/session">
  <label class="ob-label" for="console-key">API key</label>
  <input id="console-key" name="key" type="password" required
    autocomplete="off" spellcheck="false"
    placeholder="shk_…">
  <button type="submit">Sign in</button>
</form>
<script>
(function () {{
  var m = /(?:^|[#&])key=([^&]+)/.exec(window.location.hash || "");
  if (!m) {{ return; }}
  window.history.replaceState(null, "", window.location.pathname);
  var field = document.getElementById("console-key");
  if (field) {{
    field.value = decodeURIComponent(m[1]);
    document.getElementById("console-signin-form").submit();
  }}
}})();
</script>"""


def _handle_console_session_post(handler: SelfHealRequestHandler) -> None:
    """POST /console/session — form exchange of an API key for a cookie.

    The sign-in form posts here so credentials travel in the request body,
    not the URL. ``#key=…`` fragment links are lifted client-side and
    submitted through this same path.
    """
    if not _hosted_rate_limit_allow(handler, f"console-signin:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    token = _read_form_field(handler, "key") or ""
    org_id = _exchange_console_key(handler, token) if token else None
    if org_id is None:
        if _wants_html(handler):
            _html(
                handler,
                HTTPStatus.UNAUTHORIZED,
                _onboarding_page(
                    "Console sign-in",
                    _console_signin_page("Invalid or revoked API key."),
                ),
                allow_inline_script=True,
            )
        else:
            _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "invalid or revoked api key"})
        return
    if _state_secret(handler) is None:
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    _issue_console_session(handler, org_id)


def _handle_console_signout(handler: SelfHealRequestHandler) -> None:
    """GET /console/signout — clear the console-session cookie."""
    base = getattr(handler.server, "public_base_url", "") or ""
    secure_attr = "; Secure" if base.startswith("https://") else ""
    handler.send_response(HTTPStatus.FOUND.value)
    handler.send_header("Location", "/console")
    handler.send_header(
        "Set-Cookie",
        f"{_CONSOLE_COOKIE}=; Path=/; HttpOnly; SameSite=Strict;"
        f" Max-Age=0{secure_attr}",
    )
    handler.send_header("X-Request-Id", handler._get_request_id())
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()


def _handle_console(handler: SelfHealRequestHandler, query: dict[str, list[str]]) -> None:
    """GET /console — per-org integration health console (EXP-15).

    Authenticated by ``shk_*`` bearer key or a console-session cookie;
    the credential's org is authoritative. An optional ``org_id`` query
    param must match (else 403). Browsers without credentials get a
    sign-in page instead of a bare JSON 401.
    """
    org_id = resolve_console_org(handler)
    if org_id is None:
        if _wants_html(handler):
            _html(
                handler,
                HTTPStatus.UNAUTHORIZED,
                _onboarding_page("Console sign-in", _console_signin_page()),
                allow_inline_script=True,
            )
        else:
            _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return
    requested = query.get("org_id")
    if requested and requested[0].strip() and requested[0].strip() != org_id:
        _onboarding_error(
            handler, HTTPStatus.FORBIDDEN, "org_mismatch"
        )
        return

    store = handler.server.hosted_store
    bindings = store.list_repo_bindings(org_id)
    repair_runs = store.list_repair_runs(org_id, limit=50)
    summary = handler.server.drift_ledger.get_org_summary(org_id)
    events = handler.server.drift_ledger.list_events(org_id=org_id, limit=15)
    sub = handler.server.billing_store.get_subscription(org_id)
    org_runs = [
        {**r, "org_id": org_id} for r in store.list_repair_runs(org_id, limit=200)
    ]
    org_events = handler.server.drift_ledger.list_events(
        org_id=org_id, limit=500
    )
    rm = compute_remediation_metrics(org_runs, org_events)

    billing_vals = query.get("billing")
    billing_notice = billing_vals[0].strip() if billing_vals else ""

    snap = ConsoleSnapshot(
        org_id=org_id,
        plan=str(sub.plan),
        bindings=bindings,
        total_events=summary.total_events,
        drifted_events=summary.drifted_events,
        recent_events=[ev.model_dump(mode="json") for ev in events],
        repair_runs=repair_runs,
        patch_correctness=rm.patch_correctness,
        regression_rate=rm.regression_rate,
        ttr_seconds_mean=rm.ttr_seconds_mean,
        watched_specs=store.list_watched_specs(org_id),
        spec_events=store.list_spec_events(org_id, limit=20),
        subscription_status=sub.status,
        billing_configured=getattr(handler.server, "stripe_api", None) is not None,
        billing_notice=_BILLING_NOTICES.get(billing_notice),
        signature_events=handler.server.signature_library.list_org_events(
            org_id, limit=20
        ),
    )
    _html(handler, HTTPStatus.OK, render_console_html(snap))


def dispatch(handler: SelfHealRequestHandler) -> bool:
    """Route hosted control-plane paths. Returns True if handled."""
    parsed = urllib.parse.urlparse(handler.path)
    path = parsed.path
    query = urllib.parse.parse_qs(parsed.query)
    method = handler.command

    if method == "GET" and path == "/":
        _redirect(handler, "/start")
        return True
    if method == "GET" and path == "/start":
        _handle_start(handler)
        return True
    if method == "GET" and path == "/install/link":
        _handle_install_link(handler, query)
        return True
    if method == "GET" and path == "/install/callback":
        _handle_install_callback(handler, query)
        return True
    if method == "GET" and path == "/install/done":
        _handle_install_done(handler)
        return True
    if method == "POST" and path == "/console/session":
        _handle_console_session_post(handler)
        return True
    if method == "GET" and path == "/console/signout":
        _handle_console_signout(handler)
        return True
    if method == "GET" and path in {"/console", "/console/"}:
        key_vals = query.get("key")
        if key_vals and key_vals[0].strip():
            _handle_console_key_signin(handler, key_vals[0].strip())
            return True
        _handle_console(handler, query)
        return True
    if method == "GET" and path == "/billing/upgrade":
        _handle_billing_upgrade(handler, query)
        return True
    if method == "GET" and path == "/billing/manage":
        _handle_billing_manage(handler)
        return True
    if method == "POST" and path == "/connect/exchange":
        _handle_connect_exchange(handler)
        return True
    if method == "GET" and path == "/connect/verify":
        _handle_connect_verify(handler)
        return True
    if method == "POST" and path == "/connect/rotate":
        _handle_connect_rotate(handler)
        return True
    if method == "POST" and path == "/connect/bind":
        _handle_connect_bind(handler)
        return True
    if method == "POST" and path == "/billing/checkout-session":
        _handle_billing_checkout(handler)
        return True
    if method == "POST" and path == "/billing/portal-session":
        _handle_billing_portal(handler)
        return True
    if method == "POST" and path == "/jobs/digest":
        _handle_jobs_digest(handler)
        return True
    if method == "POST" and path == "/jobs/revert":
        _handle_jobs_revert(handler)
        return True
    if method == "POST" and path == "/jobs/spec-watch":
        _handle_jobs_spec_watch(handler)
        return True
    if method == "GET" and path == "/connect/specs":
        _handle_connect_specs_list(handler)
        return True
    if method == "POST" and path == "/connect/specs":
        _handle_connect_specs_add(handler)
        return True
    if method == "PATCH" and path.startswith("/orgs/"):
        rest = path[len("/orgs/") :]
        suffix = "/settings"
        if rest.endswith(suffix):
            org = urllib.parse.unquote(rest[: -len(suffix)]).strip("/")
            if org and _ORG_ID_RE.match(org):
                _handle_org_settings_patch(handler, org)
                return True
    if method == "DELETE" and path.startswith("/connect/keys/"):
        key_id = urllib.parse.unquote(path[len("/connect/keys/") :]).strip("/")
        if key_id:
            _handle_connect_key_delete(handler, key_id)
            return True
    return False
