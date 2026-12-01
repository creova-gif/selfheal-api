"""EXP-19/T19 — upstream API contract version tracking.

Polls ``watched_specs`` rows: fetches each spec URL (honoring ``ETag`` /
``If-None-Match``), computes a structural signature (content hash + declared
``info.version``), and records a ``spec_events`` row when the signature
changes. First successful fetch establishes a baseline silently.

Zero-dependency: specs are treated as opaque bytes; "structural diff" means
content-hash + declared-version change detection, which is sufficient to
correlate upstream contract releases with SelfHeal drift events.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from selfheal_api.server_hosted import HostedStateStore

logger = logging.getLogger(__name__)

SPEC_FETCH_TIMEOUT_SECONDS = 30.0
MAX_WATCHED_SPECS_PER_ORG = 100

_UA = "selfheal-specwatch/0.1"
_VERSION_RE = re.compile(r'"version"\s*:\s*"([^"]+)"|^\s*version\s*:\s*([^\s#]+)', re.MULTILINE)


@dataclass(frozen=True)
class SpecFetchResult:
    """Outcome of one spec fetch."""

    status: int
    etag: str | None
    body: bytes | None
    error: str | None = None


def fetch_spec(
    url: str, etag: str | None = None, timeout: float = SPEC_FETCH_TIMEOUT_SECONDS
) -> SpecFetchResult:
    """GET ``url`` with an optional ``If-None-Match`` etag."""
    headers = {"User-Agent": _UA, "Accept": "application/json, */*"}
    if etag:
        headers["If-None-Match"] = etag
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return SpecFetchResult(
                status=resp.status,
                etag=resp.headers.get("ETag"),
                body=resp.read(),
            )
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return SpecFetchResult(status=304, etag=etag, body=None)
        return SpecFetchResult(
            status=exc.code, etag=None, body=None, error=f"http_{exc.code}"
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return SpecFetchResult(status=0, etag=None, body=None, error=str(exc)[:200])


def spec_signature(body: bytes) -> tuple[str, str | None]:
    """Return ``(content_sha256, declared_version_or_None)``."""
    digest = hashlib.sha256(body).hexdigest()
    version: str | None = None
    try:
        doc = json.loads(body)
        if isinstance(doc, dict):
            info = doc.get("info")
            if isinstance(info, dict) and isinstance(info.get("version"), str):
                version = info["version"]
    except (ValueError, UnicodeDecodeError):
        text = body.decode("utf-8", errors="replace")
        match = _VERSION_RE.search(text)
        if match:
            version = (match.group(1) or match.group(2) or "").strip() or None
    return digest, version


def poll_watched_spec(
    row: dict[str, Any],
    fetcher: Callable[..., SpecFetchResult] = fetch_spec,
) -> dict[str, Any] | None:
    """Poll one watched spec; returns an event dict when it changed.

    Returns ``None`` for unchanged (304 / same signature) or first-seen
    baseline establishment. On change, returns the ``spec_events`` payload
    (caller persists it and updates the watched_specs row).
    """
    result = fetcher(str(row["spec_url"]), etag=row.get("etag"))
    if result.error is not None or result.body is None:
        return None
    new_hash, new_version = spec_signature(result.body)
    old_hash = row.get("last_seen_hash")
    if old_hash is None:
        # Baseline: record signature without emitting a version event.
        return {
            "baseline": True,
            "new_hash": new_hash,
            "new_version": new_version,
            "etag": result.etag,
        }
    if new_hash == old_hash:
        # Same content; refresh etag only.
        return {
            "unchanged": True,
            "etag": result.etag,
        }
    return {
        "baseline": False,
        "old_version": row.get("last_seen_version"),
        "new_version": new_version,
        "old_hash": old_hash,
        "new_hash": new_hash,
        "etag": result.etag,
    }


def run_spec_watch_cycle(
    store: HostedStateStore,
    *,
    org_id: str | None = None,
    fetcher: Callable[..., SpecFetchResult] = fetch_spec,
) -> dict[str, Any]:
    """Poll all watched specs (optionally one org); persist changes.

    Returns ``{"checked": n, "changed": n, "baselined": n, "errors": n}``.
    """
    rows = store.list_watched_specs(org_id)
    summary = {"checked": 0, "changed": 0, "baselined": 0, "errors": 0}
    for row in rows:
        summary["checked"] += 1
        try:
            outcome = poll_watched_spec(row, fetcher=fetcher)
        except Exception as exc:  # noqa: BLE001 - one bad spec must not stop the cycle
            logger.warning(
                "spec-watch poll failed org=%s repo=%s url=%s: %s",
                row.get("org_id"),
                row.get("repo"),
                row.get("spec_url"),
                exc,
            )
            summary["errors"] += 1
            continue
        if outcome is None:
            continue
        if outcome.get("baseline"):
            store.update_watched_spec_signature(
                str(row["org_id"]),
                str(row["repo"]),
                str(row["spec_url"]),
                etag=outcome.get("etag"),
                version=outcome.get("new_version"),
                content_hash=str(outcome["new_hash"]),
            )
            summary["baselined"] += 1
            continue
        if outcome.get("unchanged"):
            if outcome.get("etag"):
                store.update_watched_spec_etag(
                    str(row["org_id"]),
                    str(row["repo"]),
                    str(row["spec_url"]),
                    str(outcome["etag"]),
                )
            continue
        store.record_spec_event(
            org_id=str(row["org_id"]),
            repo=str(row["repo"]),
            spec_url=str(row["spec_url"]),
            old_version=outcome.get("old_version"),
            new_version=outcome.get("new_version"),
            old_hash=outcome.get("old_hash"),
            new_hash=str(outcome["new_hash"]),
        )
        store.update_watched_spec_signature(
            str(row["org_id"]),
            str(row["repo"]),
            str(row["spec_url"]),
            etag=outcome.get("etag"),
            version=outcome.get("new_version"),
            content_hash=str(outcome["new_hash"]),
        )
        summary["changed"] += 1
        logger.info(
            "spec-watch change org=%s repo=%s url=%s %s -> %s",
            row.get("org_id"),
            row.get("repo"),
            row.get("spec_url"),
            outcome.get("old_version"),
            outcome.get("new_version"),
        )
    return summary
