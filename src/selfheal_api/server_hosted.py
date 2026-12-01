"""Hosted control-plane routes (install flow, connect, billing, console).

Kept out of ``server.py`` per ARCH-1: all EXP-6..EXP-21 hosted surface lives
here. ``dispatch`` is called at the top of each ``do_*`` verb and returns
True when the path was handled.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from selfheal_api.server import SelfHealRequestHandler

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
        if resolved != ":memory:" and not resolved.startswith("file:"):
            Path(resolved).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(resolved, check_same_thread=False)
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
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
            """
        )
        self._conn.commit()

    @staticmethod
    def _hash(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def issue_state_nonce(self, org_id: str, ttl: float = _STATE_NONCE_TTL_SECONDS) -> str:
        """Persist a single-use nonce bound to ``org_id``; returns the nonce."""
        nonce = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock:
            self._conn.execute(
                "INSERT INTO state_nonces (nonce, org_id, expires_at, created_at)"
                " VALUES (?, ?, ?, ?)",
                (nonce, org_id, now + ttl, now),
            )
            self._conn.commit()
        return nonce

    def consume_state_nonce(self, nonce: str) -> str | None:
        """Atomically consume a nonce, returning its org_id or None."""
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT org_id, expires_at FROM state_nonces WHERE nonce = ?",
                (nonce,),
            ).fetchone()
            if row is None:
                return None
            org_id, expires_at = str(row[0]), float(row[1])
            self._conn.execute(
                "DELETE FROM state_nonces WHERE nonce = ?", (nonce,)
            )
            self._conn.commit()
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
            self._conn.execute(
                "INSERT INTO install_tokens"
                " (token_hash, org_id, installation_id, expires_at, used_at, created_at)"
                " VALUES (?, ?, ?, ?, NULL, ?)",
                (self._hash(raw), org_id, installation_id, now + ttl, now),
            )
            self._conn.commit()
        return raw

    def consume_install_token(self, raw: str) -> tuple[str, int] | None:
        """Atomically consume an install token; returns (org_id, installation_id)."""
        now = time.time()
        token_hash = self._hash(raw)
        with self._lock:
            row = self._conn.execute(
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
            cur = self._conn.execute(
                "UPDATE install_tokens SET used_at = ?"
                " WHERE token_hash = ? AND used_at IS NULL",
                (now, token_hash),
            )
            self._conn.commit()
        if cur.rowcount != 1 or expires_at <= now:
            return None
        return org_id, installation_id

    def org_owns_installation(self, org_id: str, installation_id: int) -> bool:
        """True if the org has ever been issued an install token for this installation."""
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM install_tokens WHERE org_id = ? AND installation_id = ?"
                " LIMIT 1",
                (org_id, installation_id),
            ).fetchone()
        return row is not None

    def ping(self) -> bool:
        try:
            with self._lock:
                self._conn.execute("SELECT 1").fetchone()
        except sqlite3.Error:
            return False
        return True

    def close(self) -> None:
        with self._lock:
            self._conn.close()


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
        f"default-src 'none'; style-src 'unsafe-inline'; {script_src}",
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


def _sign_state(handler: SelfHealRequestHandler, nonce: str, org_id: str) -> str:
    secret = _state_secret(handler)
    assert secret is not None
    mac = hmac.new(
        secret.encode("utf-8"), f"{nonce}:{org_id}".encode(), hashlib.sha256
    ).hexdigest()[:32]
    return f"{nonce}.{mac}"


def _handle_install_link(handler: SelfHealRequestHandler, query: dict[str, list[str]]) -> None:
    org_vals = query.get("org_id")
    org_id = org_vals[0].strip() if org_vals else ""
    if not org_id or not _ORG_ID_RE.match(org_id):
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "missing or invalid org_id"})
        return
    if not handler._authorize_tenant_read(org_id):
        _json(handler, HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        return
    if not _hosted_configured(handler):
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    if not _RATE_LIMITER.allow(f"install-link:{org_id}:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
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
    _json(handler, HTTPStatus.OK, {"install_url": install_url})


def _handle_install_callback(
    handler: SelfHealRequestHandler, query: dict[str, list[str]]
) -> None:
    if not _RATE_LIMITER.allow(f"install-callback:{_client_ip(handler)}"):
        _json(handler, HTTPStatus.TOO_MANY_REQUESTS, {"error": "rate_limited"})
        return
    if not _hosted_configured(handler):
        _json(handler, HTTPStatus.SERVICE_UNAVAILABLE, {"error": "not_configured"})
        return
    state = (query.get("state") or [""])[0].strip()
    installation_raw = (query.get("installation_id") or [""])[0].strip()
    setup_action = (query.get("setup_action") or [""])[0].strip()
    if not state or "." not in state or not installation_raw.isdigit():
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid callback parameters"})
        return
    nonce, mac = state.rsplit(".", 1)
    store: HostedStateStore = handler.server.hosted_store
    org_id = store.consume_state_nonce(nonce)
    if org_id is None:
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid or expired state"})
        return
    expected = _sign_state(handler, nonce, org_id).rsplit(".", 1)[1]
    if not hmac.compare_digest(expected, mac):
        _json(handler, HTTPStatus.BAD_REQUEST, {"error": "invalid state signature"})
        return
    installation_id = int(installation_raw)
    if setup_action not in {"install", "update"}:
        _json(
            handler,
            HTTPStatus.BAD_REQUEST,
            {"error": f"unsupported setup_action: {setup_action}"},
        )
        return
    install_token = store.issue_install_token(org_id, installation_id)
    # Token travels in the URL fragment — never logged by servers/proxies.
    _redirect(handler, f"/install/done#token={urllib.parse.quote(install_token, safe='')}")


def _handle_install_done(handler: SelfHealRequestHandler) -> None:
    html = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>SelfHeal — install complete</title>
<style>
body{font-family:system-ui,sans-serif;max-width:640px;margin:4rem auto;padding:0 1rem;color:#1a1a1a}
code{background:#f4f4f4;padding:.15rem .4rem;border-radius:4px}
#token{word-break:break-all;background:#f4f4f4;padding:.75rem;border-radius:6px;display:none}
button{padding:.5rem 1rem;cursor:pointer}
</style></head><body>
<h1>SelfHeal installed</h1>
<p>Copy this one-time install token (valid 10 minutes), then run:</p>
<p><code>selfheal connect --token &lt;token&gt;</code></p>
<div id="token"></div>
<button id="copy" type="button">Copy token</button>
<p id="manual" hidden>Token: <code id="tokval"></code></p>
<script>
(function(){
  var m = /[#&]token=([^&]+)/.exec(location.hash + '&');
  var tok = m ? decodeURIComponent(m[1]) : '';
  var el = document.getElementById('token');
  if (tok) { el.textContent = tok; el.style.display='block';
    document.getElementById('copy').onclick = function(){
      navigator.clipboard.writeText(tok).then(function(){
        document.getElementById('copy').textContent='Copied';
      });
    };
  } else {
    document.getElementById('manual').hidden = false;
    document.getElementById('copy').hidden = true;
  }
})();
</script>
</body></html>"""
    _html(handler, HTTPStatus.OK, html, allow_inline_script=True)


def dispatch(handler: SelfHealRequestHandler) -> bool:
    """Route hosted control-plane paths. Returns True if handled."""
    parsed = urllib.parse.urlparse(handler.path)
    path = parsed.path
    query = urllib.parse.parse_qs(parsed.query)
    method = handler.command

    if method == "GET" and path == "/install/link":
        _handle_install_link(handler, query)
        return True
    if method == "GET" and path == "/install/callback":
        _handle_install_callback(handler, query)
        return True
    if method == "GET" and path == "/install/done":
        _handle_install_done(handler)
        return True
    return False
