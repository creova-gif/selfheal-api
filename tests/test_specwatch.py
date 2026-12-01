from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server
from selfheal_api.server_hosted import HostedStateStore
from selfheal_api.specwatch import (
    SpecFetchResult,
    poll_watched_spec,
    run_spec_watch_cycle,
    spec_signature,
)

SPEC_V1 = json.dumps(
    {"openapi": "3.0.0", "info": {"title": "Acme API", "version": "1.0.0"}}
).encode()
SPEC_V2 = json.dumps(
    {"openapi": "3.0.0", "info": {"title": "Acme API", "version": "1.1.0"}}
).encode()


def _fetcher_for(
    bodies: list[bytes],
) -> Callable[..., SpecFetchResult]:
    """Fetcher returning queued bodies; records If-None-Match etags seen."""
    seen_etags: list[str | None] = []
    queue = list(bodies)

    def _fetch(
        url: str, etag: str | None = None, timeout: float = 30.0
    ) -> SpecFetchResult:
        seen_etags.append(etag)
        body = queue.pop(0) if queue else bodies[-1]
        return SpecFetchResult(
            status=200,
            etag=f'"etag-{len(seen_etags)}"',
            body=body,
        )

    _fetch.seen_etags = seen_etags  # type: ignore[attr-defined]
    return _fetch


def test_spec_signature_json_version() -> None:
    digest, version = spec_signature(SPEC_V1)
    assert digest == hashlib.sha256(SPEC_V1).hexdigest()
    assert version == "1.0.0"


def test_spec_signature_yaml_fallback() -> None:
    body = b"openapi: 3.0.0\ninfo:\n  title: Acme\n  version: 2.3.4\n"
    _, version = spec_signature(body)
    assert version == "2.3.4"


def test_poll_first_fetch_baselines() -> None:
    row = {
        "org_id": "acme",
        "repo": "acme/api",
        "spec_url": "https://example.com/openapi.json",
        "etag": None,
        "last_seen_version": None,
        "last_seen_hash": None,
    }
    outcome = poll_watched_spec(row, fetcher=_fetcher_for([SPEC_V1]))
    assert outcome is not None
    assert outcome["baseline"] is True
    assert outcome["new_version"] == "1.0.0"


def test_poll_detects_version_change() -> None:
    old_hash, _ = spec_signature(SPEC_V1)
    row = {
        "org_id": "acme",
        "repo": "acme/api",
        "spec_url": "https://example.com/openapi.json",
        "etag": '"old"',
        "last_seen_version": "1.0.0",
        "last_seen_hash": old_hash,
    }
    outcome = poll_watched_spec(row, fetcher=_fetcher_for([SPEC_V2]))
    assert outcome is not None
    assert outcome["baseline"] is False
    assert outcome["old_version"] == "1.0.0"
    assert outcome["new_version"] == "1.1.0"


def test_poll_unchanged_content() -> None:
    digest, _ = spec_signature(SPEC_V1)
    row = {
        "org_id": "acme",
        "repo": "acme/api",
        "spec_url": "https://example.com/openapi.json",
        "etag": '"old"',
        "last_seen_version": "1.0.0",
        "last_seen_hash": digest,
    }
    outcome = poll_watched_spec(row, fetcher=_fetcher_for([SPEC_V1]))
    assert outcome is not None
    assert outcome.get("unchanged") is True


def test_run_spec_watch_cycle_records_event() -> None:
    store = HostedStateStore()
    store.upsert_repo_binding(
        "acme", 1, "acme/api", "main", {"Order": "models/order.py"}
    )
    store.upsert_watched_spec("acme", "acme/api", "https://ex.com/spec.json")

    # Cycle 1: baseline
    summary = run_spec_watch_cycle(store, fetcher=_fetcher_for([SPEC_V1]))
    assert summary == {"checked": 1, "changed": 0, "baselined": 1, "errors": 0}
    assert store.list_spec_events("acme") == []

    # Cycle 2: upstream releases v1.1.0
    summary = run_spec_watch_cycle(store, fetcher=_fetcher_for([SPEC_V2]))
    assert summary["changed"] == 1
    events = store.list_spec_events("acme")
    assert len(events) == 1
    assert events[0]["old_version"] == "1.0.0"
    assert events[0]["new_version"] == "1.1.0"
    assert events[0]["repo"] == "acme/api"

    spec = store.list_watched_specs("acme")[0]
    assert spec["last_seen_version"] == "1.1.0"
    store.close()


@contextmanager
def _running_server() -> Iterator[tuple[SelfHealHTTPServer, str]]:
    server = create_server(
        host="127.0.0.1", port=0, config=ServerConfig(), model_registry={}
    )
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _req(
    method: str, url: str, body: dict[str, Any] | None = None, token: str | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            return exc.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return exc.code, {"error": raw[:200]}


def _seed(server: SelfHealHTTPServer, org: str = "acme") -> str:
    _, api_key = server.hosted_store.issue_api_key(org)
    server.hosted_store.upsert_repo_binding(
        org, 1, "acme/api", "main", {"Order": "models/order.py"}
    )
    return api_key


def test_connect_specs_register_and_list() -> None:
    with _running_server() as (server, base):
        key = _seed(server)
        status, payload = _req(
            "POST",
            f"{base}/connect/specs",
            {"repo": "acme/api", "spec_url": "https://ex.com/openapi.json"},
            token=key,
        )
        assert status == 200
        status, payload = _req("GET", f"{base}/connect/specs", token=key)
        assert status == 200
        assert payload["specs"][0]["spec_url"] == "https://ex.com/openapi.json"


def test_connect_specs_requires_binding() -> None:
    with _running_server() as (server, base):
        key = _seed(server)
        status, _ = _req(
            "POST",
            f"{base}/connect/specs",
            {"repo": "acme/other", "spec_url": "https://ex.com/s.json"},
            token=key,
        )
        assert status == 404


def test_jobs_spec_watch_requires_token() -> None:
    with _running_server() as (server, base):
        server.jobs_token = "jt-secret"
        status, _ = _req("POST", f"{base}/jobs/spec-watch", {})
        assert status == 401
        status, payload = _req(
            "POST", f"{base}/jobs/spec-watch", {}, token="jt-secret"
        )
        assert status == 200
        assert payload["checked"] == 0


def test_console_shows_spec_events() -> None:
    with _running_server() as (server, base):
        key = _seed(server)
        store = server.hosted_store
        store.upsert_watched_spec("acme", "acme/api", "https://ex.com/spec.json")
        run_spec_watch_cycle(store, fetcher=_fetcher_for([SPEC_V1]))
        run_spec_watch_cycle(store, fetcher=_fetcher_for([SPEC_V2]))

        req = urllib.request.Request(
            f"{base}/console",
            headers={"Authorization": f"Bearer {key}"},
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            body = resp.read().decode()
        assert "Watched Upstream Specs" in body
        assert "Contract Version Events" in body
        assert "1.0.0" in body and "1.1.0" in body
