from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

from selfheal_api.db import Database
from selfheal_api.github_jwt import JwtError, mint_app_jwt

_GITHUB_API_VERSION = "2022-11-28"


def verify_webhook_signature(secret: str, body: bytes, signature_header: str) -> bool:
    """Verify HMAC-SHA256 webhook signature (`sha256=<hex>`)."""
    if not secret or not signature_header:
        return False
    header = signature_header.strip()
    if not header.lower().startswith("sha256="):
        return False
    provided_sig = f"sha256={header[7:].lower()}"
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    expected_sig = f"sha256={digest}"
    return hmac.compare_digest(expected_sig, provided_sig)


class InstallationRecord(BaseModel):
    """Immutable record of a GitHub App installation for an organization."""

    model_config = ConfigDict(frozen=True)

    installation_id: int
    org_id: str
    account_login: str
    repositories: tuple[str, ...] = ()
    suspended: bool = False
    auto_heal_enabled: bool = False
    auto_heal_allowed_kinds: tuple[str, ...] = ()
    installed_by: str | None = None
    alert_email: str | None = None
    pagerduty_routing_key: str | None = None


class InstallationRegistry:
    """Thread-safe SQLite-backed registry mapping org_id and installation_id to installations."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        resolved_path = str(db_path)

        self._lock = threading.Lock()
        self._closed = False
        self._db = Database(resolved_path)
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        with self._lock:
            self._db.execute(
                """
                CREATE TABLE IF NOT EXISTS installations (
                    installation_id INTEGER PRIMARY KEY,
                    org_id TEXT NOT NULL UNIQUE,
                    account_login TEXT NOT NULL,
                    repositories_json TEXT NOT NULL,
                    suspended INTEGER NOT NULL,
                    installed_at REAL NOT NULL,
                    auto_heal_enabled INTEGER NOT NULL DEFAULT 0,
                    installed_by TEXT,
                    alert_email TEXT,
                    pagerduty_routing_key TEXT
                )
                """
            )
            self._migrate_installations_schema()
            self._db.commit()

    def _migrate_installations_schema(self) -> None:
        """Idempotent column adds for pre-migration installations tables."""
        if self._db.dialect == "postgres":
            rows = self._db.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = ?",
                ("installations",),
            ).fetchall()
            existing = {str(row[0]) for row in rows}
        else:
            existing = {
                str(row[1])
                for row in self._db.execute("PRAGMA table_info(installations)")
            }
        for column, ddl in (
            (
                "auto_heal_enabled",
                "ALTER TABLE installations ADD COLUMN auto_heal_enabled"
                " INTEGER NOT NULL DEFAULT 0",
            ),
            ("installed_by", "ALTER TABLE installations ADD COLUMN installed_by TEXT"),
            ("alert_email", "ALTER TABLE installations ADD COLUMN alert_email TEXT"),
            (
                "pagerduty_routing_key",
                "ALTER TABLE installations ADD COLUMN pagerduty_routing_key TEXT",
            ),
            (
                "auto_heal_allowed_kinds",
                "ALTER TABLE installations ADD COLUMN auto_heal_allowed_kinds TEXT",
            ),
        ):
            if column not in existing:
                self._db.execute(ddl)

    _SELECT_COLS = (
        "installation_id, org_id, account_login, repositories_json, suspended,"
        " auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,"
        " pagerduty_routing_key"
    )

    @staticmethod
    def _parse_kinds_column(value: Any) -> tuple[str, ...]:
        if value is None:
            return ()
        try:
            parsed = json.loads(str(value))
        except (json.JSONDecodeError, TypeError):
            return ()
        if not isinstance(parsed, list):
            return ()
        return tuple(str(item) for item in parsed)

    @staticmethod
    def _row_to_record(row: tuple[Any, ...]) -> InstallationRecord:
        raw_repos = json.loads(str(row[3]))
        repos = tuple(str(item) for item in raw_repos) if isinstance(raw_repos, list) else ()
        return InstallationRecord(
            installation_id=int(row[0]),
            org_id=str(row[1]),
            account_login=str(row[2]),
            repositories=repos,
            suspended=bool(int(row[4])),
            auto_heal_enabled=bool(int(row[5])) if len(row) > 5 else False,
            auto_heal_allowed_kinds=InstallationRegistry._parse_kinds_column(
                row[6] if len(row) > 6 else None
            ),
            installed_by=str(row[7]) if len(row) > 7 and row[7] is not None else None,
            alert_email=str(row[8]) if len(row) > 8 and row[8] is not None else None,
            pagerduty_routing_key=(
                str(row[9]) if len(row) > 9 and row[9] is not None else None
            ),
        )

    def upsert(self, record: InstallationRecord) -> InstallationRecord:
        """Insert or replace an installation record."""
        now = time.time()
        repos_json = json.dumps(list(record.repositories))
        suspended_int = 1 if record.suspended else 0
        with self._lock:
            self._db.execute(
                "DELETE FROM installations WHERE org_id = ? AND installation_id != ?",
                (record.org_id, record.installation_id),
            )
            self._db.execute(
                """
                INSERT INTO installations (
                    installation_id,
                    org_id,
                    account_login,
                    repositories_json,
                    suspended,
                    installed_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(installation_id) DO UPDATE SET
                    org_id = excluded.org_id,
                    account_login = excluded.account_login,
                    repositories_json = excluded.repositories_json,
                    suspended = excluded.suspended,
                    installed_at = excluded.installed_at
                """,
                (
                    record.installation_id,
                    record.org_id,
                    record.account_login,
                    repos_json,
                    suspended_int,
                    now,
                ),
            )
            self._db.commit()
        return record

    def list_org_ids(self) -> list[str]:
        with self._lock:
            rows = self._db.execute(
                "SELECT org_id FROM installations ORDER BY org_id ASC"
            ).fetchall()
        return [str(row[0]) for row in rows]

    def remove(self, installation_id: int) -> InstallationRecord | None:
        """Remove an installation by installation_id, returning it if present."""
        with self._lock:
            row = self._db.execute(
                """
                SELECT installation_id, org_id, account_login, repositories_json, suspended,
                    auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,
                    pagerduty_routing_key
                FROM installations
                WHERE installation_id = ?
                """,
                (installation_id,),
            ).fetchone()
            if row is None:
                return None
            self._db.execute(
                "DELETE FROM installations WHERE installation_id = ?",
                (installation_id,),
            )
            self._db.commit()
        return self._row_to_record(row)

    def add_repositories(
        self, installation_id: int, repos: Iterable[str]
    ) -> InstallationRecord | None:
        """Add repositories to an existing installation, preserving order."""
        with self._lock:
            row = self._db.execute(
                """
                SELECT installation_id, org_id, account_login, repositories_json, suspended,
                    auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,
                    pagerduty_routing_key
                FROM installations
                WHERE installation_id = ?
                """,
                (installation_id,),
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_record(row)
            merged = tuple(dict.fromkeys([*record.repositories, *repos]))
            updated = record.model_copy(update={"repositories": merged})
            self._db.execute(
                "UPDATE installations SET repositories_json = ? WHERE installation_id = ?",
                (json.dumps(list(merged)), installation_id),
            )
            self._db.commit()
        return updated

    def remove_repositories(
        self, installation_id: int, repos: Iterable[str]
    ) -> InstallationRecord | None:
        """Remove repositories from an existing installation."""
        to_remove = set(repos)
        with self._lock:
            row = self._db.execute(
                """
                SELECT installation_id, org_id, account_login, repositories_json, suspended,
                    auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,
                    pagerduty_routing_key
                FROM installations
                WHERE installation_id = ?
                """,
                (installation_id,),
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_record(row)
            remaining = tuple(r for r in record.repositories if r not in to_remove)
            updated = record.model_copy(update={"repositories": remaining})
            self._db.execute(
                "UPDATE installations SET repositories_json = ? WHERE installation_id = ?",
                (json.dumps(list(remaining)), installation_id),
            )
            self._db.commit()
        return updated

    def set_suspended(
        self, installation_id: int, suspended: bool
    ) -> InstallationRecord | None:
        """Update the suspended flag for an existing installation."""
        with self._lock:
            row = self._db.execute(
                """
                SELECT installation_id, org_id, account_login, repositories_json, suspended,
                    auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,
                    pagerduty_routing_key
                FROM installations
                WHERE installation_id = ?
                """,
                (installation_id,),
            ).fetchone()
            if row is None:
                return None
            record = self._row_to_record(row)
            updated = record.model_copy(update={"suspended": suspended})
            self._db.execute(
                "UPDATE installations SET suspended = ? WHERE installation_id = ?",
                (1 if suspended else 0, installation_id),
            )
            self._db.commit()
        return updated

    def update_org_settings(
        self,
        org_id: str,
        *,
        alert_email: str | None = None,
        pagerduty_routing_key: str | None = None,
        auto_heal_enabled: bool | None = None,
        auto_heal_allowed_kinds: list[str] | tuple[str, ...] | None = None,
        installed_by: str | None = None,
    ) -> InstallationRecord | None:
        """Update per-org alerting/automation settings; None leaves unchanged."""
        sets: list[str] = []
        params: list[Any] = []
        if alert_email is not None:
            sets.append("alert_email = ?")
            params.append(alert_email)
        if pagerduty_routing_key is not None:
            sets.append("pagerduty_routing_key = ?")
            params.append(pagerduty_routing_key)
        if auto_heal_enabled is not None:
            sets.append("auto_heal_enabled = ?")
            params.append(1 if auto_heal_enabled else 0)
        if auto_heal_allowed_kinds is not None:
            sets.append("auto_heal_allowed_kinds = ?")
            params.append(json.dumps(sorted(set(auto_heal_allowed_kinds))))
        if installed_by is not None:
            sets.append("installed_by = ?")
            params.append(installed_by)
        if not sets:
            return self.get_by_org(org_id)
        with self._lock:
            cur = self._db.execute(
                f"UPDATE installations SET {', '.join(sets)} WHERE org_id = ?",
                (*params, org_id),
            )
            self._db.commit()
            if cur.rowcount == 0:
                return None
        return self.get_by_org(org_id)

    def get_by_org(self, org_id: str) -> InstallationRecord | None:
        """Look up an installation record by org_id."""
        with self._lock:
            row = self._db.execute(
                """
                SELECT installation_id, org_id, account_login, repositories_json, suspended,
                    auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,
                    pagerduty_routing_key
                FROM installations
                WHERE org_id = ?
                """,
                (org_id,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def get_by_installation(self, installation_id: int) -> InstallationRecord | None:
        """Look up an installation record by installation_id."""
        with self._lock:
            row = self._db.execute(
                """
                SELECT installation_id, org_id, account_login, repositories_json, suspended,
                    auto_heal_enabled, auto_heal_allowed_kinds, installed_by, alert_email,
                    pagerduty_routing_key
                FROM installations
                WHERE installation_id = ?
                """,
                (installation_id,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def ping(self) -> bool:
        """Check database connectivity, returning False if closed or on SQLite errors."""
        with self._lock:
            if self._closed:
                return False
            try:
                self._db.execute("SELECT 1").fetchone()
            except self._db.error_exc:
                return False
        return True

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            if not self._closed:
                self._db.close()
                self._closed = True


def _extract_repo_names(raw_repos: Any) -> tuple[str, ...]:
    if not isinstance(raw_repos, list):
        return ()
    names: list[str] = []
    for item in raw_repos:
        if isinstance(item, dict):
            name = item.get("full_name") or item.get("name")
            if isinstance(name, str) and name:
                names.append(name)
        elif isinstance(item, str) and item:
            names.append(item)
    return tuple(dict.fromkeys(names))


def _is_valid_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def handle_github_webhook(
    secret: str,
    body: bytes,
    signature_header: str,
    event_type: str,
    registry: InstallationRegistry,
) -> tuple[int, dict[str, Any]]:
    """Verify and process a GitHub App webhook event."""
    if not verify_webhook_signature(secret, body, signature_header):
        return 401, {"error": "Invalid webhook signature"}

    try:
        decoded = body.decode("utf-8")
        payload = json.loads(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return 400, {"error": "Invalid JSON payload"}

    if not isinstance(payload, dict):
        return 400, {"error": "JSON payload must be an object"}

    if event_type == "ping":
        return 200, {
            "status": "ok",
            "event": "ping",
            "zen": str(payload.get("zen", "")),
        }

    if event_type == "installation":
        return _handle_installation_event(payload, registry)

    if event_type == "installation_repositories":
        return _handle_installation_repositories_event(payload, registry)

    return 200, {"status": "ignored", "event": event_type}


def _handle_installation_event(
    payload: dict[str, Any],
    registry: InstallationRegistry,
) -> tuple[int, dict[str, Any]]:
    action = payload.get("action")
    installation = payload.get("installation")
    if not isinstance(installation, dict):
        return 400, {"error": "Missing installation object"}

    installation_id = installation.get("id")
    if not _is_valid_int(installation_id):
        return 400, {"error": "Missing or invalid installation.id"}
    assert isinstance(installation_id, int)

    if action == "created":
        account = installation.get("account")
        account_login = ""
        if isinstance(account, dict) and isinstance(account.get("login"), str):
            account_login = account["login"]
        org_id = account_login or f"installation-{installation_id}"
        repos = _extract_repo_names(payload.get("repositories"))
        suspended = installation.get("suspended_at") is not None
        record = InstallationRecord(
            installation_id=installation_id,
            org_id=org_id,
            account_login=account_login,
            repositories=repos,
            suspended=suspended,
        )
        registry.upsert(record)
        return 200, {
            "status": "ok",
            "event": "installation",
            "action": "created",
            "installation_id": installation_id,
            "org_id": org_id,
        }

    if action == "deleted":
        removed = registry.remove(installation_id)
        return 200, {
            "status": "ok",
            "event": "installation",
            "action": "deleted",
            "installation_id": installation_id,
            "removed": removed is not None,
        }

    if action == "suspend":
        updated = registry.set_suspended(installation_id, True)
        return 200, {
            "status": "ok",
            "event": "installation",
            "action": "suspend",
            "installation_id": installation_id,
            "updated": updated is not None,
        }

    if action == "unsuspend":
        updated = registry.set_suspended(installation_id, False)
        return 200, {
            "status": "ok",
            "event": "installation",
            "action": "unsuspend",
            "installation_id": installation_id,
            "updated": updated is not None,
        }

    return 200, {"status": "ignored", "event": "installation", "action": action}


def _handle_installation_repositories_event(
    payload: dict[str, Any],
    registry: InstallationRegistry,
) -> tuple[int, dict[str, Any]]:
    action = payload.get("action")
    installation = payload.get("installation")
    if not isinstance(installation, dict):
        return 400, {"error": "Missing installation object"}

    installation_id = installation.get("id")
    if not _is_valid_int(installation_id):
        return 400, {"error": "Missing or invalid installation.id"}
    assert isinstance(installation_id, int)

    if action == "added":
        repos = _extract_repo_names(payload.get("repositories_added"))
        updated = registry.add_repositories(installation_id, repos)
        return 200, {
            "status": "ok",
            "event": "installation_repositories",
            "action": "added",
            "installation_id": installation_id,
            "repositories": list(updated.repositories) if updated is not None else [],
        }

    if action == "removed":
        repos = _extract_repo_names(payload.get("repositories_removed"))
        updated = registry.remove_repositories(installation_id, repos)
        return 200, {
            "status": "ok",
            "event": "installation_repositories",
            "action": "removed",
            "installation_id": installation_id,
            "repositories": list(updated.repositories) if updated is not None else [],
        }

    return 200, {
        "status": "ignored",
        "event": "installation_repositories",
        "action": action,
    }


@runtime_checkable
class GitHubAppClient(Protocol):
    """Protocol for opening pull requests as a GitHub App installation."""

    def open_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        head: str,
        base: str,
        body: str = "",
        draft: bool = False,
    ) -> dict[str, Any]:
        """Open a pull request and return the GitHub PR payload."""
        ...


class MockGitHubAppClient:
    """In-memory GitHub App client recording opened PRs for deterministic tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.opened_prs: list[dict[str, Any]] = []

    def open_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        head: str,
        base: str,
        body: str = "",
        draft: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            number = len(self.opened_prs) + 1
            pr: dict[str, Any] = {
                "number": number,
                "html_url": f"https://github.com/{owner}/{repo}/pull/{number}",
                "owner": owner,
                "repo": repo,
                "title": title,
                "head": head,
                "base": base,
                "body": body,
                "draft": draft,
                "state": "open",
            }
            self.opened_prs.append(pr)
            return dict(pr)


_SLUG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _validate_slug(value: str, field_name: str) -> None:
    if not _SLUG_RE.match(value) or ".." in value:
        raise ValueError(f"Invalid {field_name}: {value!r}")


class UrllibGitHubAppClient:
    """Stdlib urllib.request client using an installation access token."""

    def __init__(
        self,
        token: str,
        api_base_url: str = "https://api.github.com",
        timeout_seconds: float = 10.0,
        allow_insecure_http: bool = False,
    ) -> None:
        if not token:
            raise ValueError("token must be non-empty")
        parsed = urllib.parse.urlparse(api_base_url)
        if not allow_insecure_http:
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError(
                    "api_base_url must use https:// (or set allow_insecure_http=True)"
                )
        elif parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("api_base_url must use http:// or https://")
        self._token = token
        self._api_base_url = api_base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds

    def open_pull_request(
        self,
        owner: str,
        repo: str,
        title: str,
        head: str,
        base: str,
        body: str = "",
        draft: bool = False,
    ) -> dict[str, Any]:
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        url = f"{self._api_base_url}/repos/{owner}/{repo}/pulls"
        payload = json.dumps(
            {
                "title": title,
                "head": head,
                "base": base,
                "body": body,
                "draft": draft,
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": _GITHUB_API_VERSION,
                "User-Agent": "selfheal-api",
            },
        )
        with urllib.request.urlopen(request, timeout=self._timeout_seconds) as response:
            raw = response.read().decode("utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("GitHub API response was not a JSON object")
        return parsed


class GitHubAPIError(Exception):
    """GitHub API failure. ``status_code`` is None for transport-level errors."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


class InstallationToken(BaseModel):
    """Short-lived installation access token minted by GitHub."""

    model_config = ConfigDict(frozen=True)

    token: str
    expires_at: float


_TOKEN_EXPIRY_MARGIN_SECONDS = 120.0
_JWT_CACHE_SECONDS = 540.0


class GitHubAppAuth:
    """GitHub App authentication: RS256 JWTs, installation tokens, git-data API.

    Zero-runtime-dependency client built on urllib. Mints app JWTs via
    ``github_jwt.mint_app_jwt`` and exchanges them for installation access
    tokens, which are cached until shortly before expiry.
    """

    def __init__(
        self,
        app_id: str | int,
        private_key_pem: str,
        api_base_url: str = "https://api.github.com",
        timeout_seconds: float = 10.0,
        allow_insecure_http: bool = False,
    ) -> None:
        if not private_key_pem.strip():
            raise ValueError("private_key_pem must be non-empty")
        parsed = urllib.parse.urlparse(api_base_url)
        if not allow_insecure_http:
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError(
                    "api_base_url must use https:// (or set allow_insecure_http=True)"
                )
        elif parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("api_base_url must use http:// or https://")
        self._app_id = str(app_id)
        self._private_key_pem = private_key_pem
        self._api_base_url = api_base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._lock = threading.Lock()
        self._jwt_cache: tuple[str, float] | None = None
        self._token_cache: dict[int, InstallationToken] = {}

    def app_jwt(self) -> str:
        """Return a cached app JWT, reminting when older than ~9 minutes."""
        now = time.time()
        with self._lock:
            if self._jwt_cache is not None and self._jwt_cache[1] > now:
                return self._jwt_cache[0]
            try:
                jwt = mint_app_jwt(self._app_id, self._private_key_pem)
            except JwtError as exc:
                raise GitHubAPIError(f"JWT mint failed: {exc}") from exc
            self._jwt_cache = (jwt, now + _JWT_CACHE_SECONDS)
            return jwt

    def _request(
        self,
        method: str,
        path: str,
        *,
        bearer: str,
        body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        url = f"{self._api_base_url}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {bearer}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": _GITHUB_API_VERSION,
                "User-Agent": "selfheal-api",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout_seconds) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise GitHubAPIError(
                f"GitHub API {method} {path} failed: HTTP {exc.code}: {detail}",
                status_code=exc.code,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitHubAPIError(
                f"GitHub API {method} {path} transport error: {exc}"
            ) from exc
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GitHubAPIError(f"GitHub API {method} {path} returned invalid JSON") from exc

    def installation_token(
        self, installation_id: int, permissions: dict[str, str] | None = None
    ) -> InstallationToken:
        """Exchange the app JWT for an installation access token (cached)."""
        now = time.time()
        with self._lock:
            cached = self._token_cache.get(installation_id)
            if cached is not None and cached.expires_at - _TOKEN_EXPIRY_MARGIN_SECONDS > now:
                return cached
        body: dict[str, Any] = {}
        if permissions:
            body["permissions"] = permissions
        payload = self._request(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            bearer=self.app_jwt(),
            body=body,
        )
        if not isinstance(payload, dict):
            raise GitHubAPIError("installation token response was not a JSON object")
        token = payload.get("token")
        expires_raw = payload.get("expires_at")
        if not isinstance(token, str) or not token or not isinstance(expires_raw, str):
            raise GitHubAPIError("installation token response missing token/expires_at")
        try:
            expires_at = datetime.fromisoformat(
                expires_raw.replace("Z", "+00:00")
            ).timestamp()
        except ValueError as exc:
            raise GitHubAPIError(f"invalid expires_at: {expires_raw!r}") from exc
        record = InstallationToken(token=token, expires_at=expires_at)
        with self._lock:
            self._token_cache[installation_id] = record
        return record

    def client_for_installation(self, installation_id: int) -> UrllibGitHubAppClient:
        """Return a PR-capable client bound to a fresh installation token."""
        token = self.installation_token(installation_id)
        return UrllibGitHubAppClient(
            token=token.token,
            api_base_url=self._api_base_url,
            timeout_seconds=self._timeout_seconds,
            allow_insecure_http=self._api_base_url.startswith("http://"),
        )

    def _repo_request(
        self,
        installation_id: int,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        token = self.installation_token(installation_id)
        return self._request(
            method, path, bearer=token.token, body=body, params=params
        )

    def get_installation_account_login(self, installation_id: int) -> str:
        """Return the canonical GitHub login (user or org) for an installation.

        Uses the app JWT against ``GET /app/installations/{id}`` — the
        authoritative binding between an installation and the GitHub
        account that owns it. Used during onboarding to prove the claimed
        ``org_id`` matches the account that actually installed the app.
        """
        payload = self._request(
            "GET",
            f"/app/installations/{installation_id}",
            bearer=self.app_jwt(),
        )
        if not isinstance(payload, dict):
            raise GitHubAPIError("installation response was not a JSON object")
        account = payload.get("account")
        login = account.get("login") if isinstance(account, dict) else None
        if not isinstance(login, str) or not login.strip():
            raise GitHubAPIError("installation response missing account.login")
        return login.strip()

    # --- git-data / contents helpers ---

    def get_branch_sha(
        self, installation_id: int, owner: str, repo: str, branch: str
    ) -> str:
        """Resolve ``refs/heads/<branch>`` to its commit SHA."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        if not branch or ".." in branch:
            raise ValueError(f"Invalid branch: {branch!r}")
        payload = self._repo_request(
            installation_id,
            "GET",
            f"/repos/{owner}/{repo}/git/ref/heads/{urllib.parse.quote(branch, safe='/')}",
        )
        if not isinstance(payload, dict):
            raise GitHubAPIError("git ref response was not a JSON object")
        obj = payload.get("object")
        sha = obj.get("sha") if isinstance(obj, dict) else None
        if not isinstance(sha, str) or not sha:
            raise GitHubAPIError("git ref response missing object.sha")
        return sha

    def get_commit(
        self, installation_id: int, owner: str, repo: str, commit_sha: str
    ) -> dict[str, Any]:
        """Fetch a commit object (tree SHA, parents) via the git-data API."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        if not commit_sha or ".." in commit_sha:
            raise ValueError(f"Invalid commit sha: {commit_sha!r}")
        payload = self._repo_request(
            installation_id,
            "GET",
            f"/repos/{owner}/{repo}/git/commits/{urllib.parse.quote(commit_sha, safe='')}",
        )
        if not isinstance(payload, dict):
            raise GitHubAPIError("git commit response was not a JSON object")
        return payload

    def get_file(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        path: str,
        ref: str,
    ) -> tuple[bytes, str] | None:
        """Read a file's contents and blob SHA via the contents API.

        Returns ``None`` when the path does not exist at ``ref``.
        """
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        if ".." in path.split("/"):
            raise ValueError(f"Invalid path: {path!r}")
        try:
            payload = self._repo_request(
                installation_id,
                "GET",
                f"/repos/{owner}/{repo}/contents/{urllib.parse.quote(path, safe='/')}",
                params={"ref": ref},
            )
        except GitHubAPIError as exc:
            if exc.status_code == 404:
                return None
            raise
        if not isinstance(payload, dict):
            raise GitHubAPIError("contents response was not a JSON object")
        content_b64 = payload.get("content")
        sha = payload.get("sha")
        if (
            payload.get("encoding") != "base64"
            or not isinstance(content_b64, str)
            or not isinstance(sha, str)
        ):
            raise GitHubAPIError("contents response missing base64 content/sha")
        content = base64.b64decode("".join(content_b64.split()))
        return content, sha

    def create_blob(
        self, installation_id: int, owner: str, repo: str, content: bytes
    ) -> str:
        """Create a blob and return its SHA."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        payload = self._repo_request(
            installation_id,
            "POST",
            f"/repos/{owner}/{repo}/git/blobs",
            body={
                "content": base64.b64encode(content).decode("ascii"),
                "encoding": "base64",
            },
        )
        sha = payload.get("sha") if isinstance(payload, dict) else None
        if not isinstance(sha, str) or not sha:
            raise GitHubAPIError("create blob response missing sha")
        return sha

    def create_tree(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        base_tree_sha: str,
        entries: list[dict[str, Any]],
    ) -> str:
        """Create a tree on top of ``base_tree_sha``; returns tree SHA."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        payload = self._repo_request(
            installation_id,
            "POST",
            f"/repos/{owner}/{repo}/git/trees",
            body={"base_tree": base_tree_sha, "tree": entries},
        )
        sha = payload.get("sha") if isinstance(payload, dict) else None
        if not isinstance(sha, str) or not sha:
            raise GitHubAPIError("create tree response missing sha")
        return sha

    def create_commit(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        message: str,
        tree_sha: str,
        parent_shas: list[str],
    ) -> str:
        """Create a commit; returns commit SHA."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        payload = self._repo_request(
            installation_id,
            "POST",
            f"/repos/{owner}/{repo}/git/commits",
            body={
                "message": message,
                "tree": tree_sha,
                "parents": parent_shas,
            },
        )
        sha = payload.get("sha") if isinstance(payload, dict) else None
        if not isinstance(sha, str) or not sha:
            raise GitHubAPIError("create commit response missing sha")
        return sha

    def create_ref(
        self, installation_id: int, owner: str, repo: str, ref: str, sha: str
    ) -> None:
        """Create ``refs/heads/<ref>`` pointing at ``sha``."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        if not ref.startswith("refs/"):
            ref = f"refs/heads/{ref}"
        if ".." in ref:
            raise ValueError(f"Invalid ref: {ref!r}")
        self._repo_request(
            installation_id,
            "POST",
            f"/repos/{owner}/{repo}/git/refs",
            body={"ref": ref, "sha": sha},
        )

    def update_ref(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        ref: str,
        sha: str,
        force: bool = False,
    ) -> None:
        """Update an existing ref (e.g. ``heads/<branch>``) to ``sha``."""
        _validate_slug(owner, "owner")
        _validate_slug(repo, "repo")
        if not ref.startswith("refs/"):
            ref = f"refs/heads/{ref}"
        if ".." in ref:
            raise ValueError(f"Invalid ref: {ref!r}")
        self._repo_request(
            installation_id,
            "PATCH",
            f"/repos/{owner}/{repo}/git/{urllib.parse.quote(ref, safe='/')}",
            body={"sha": sha, "force": force},
        )
