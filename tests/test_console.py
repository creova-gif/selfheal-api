from __future__ import annotations

import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server
from selfheal_api.server_hosted import HostedStateStore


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


def _get(url: str, token: str | None = None) -> tuple[int, str, dict[str, str]]:
    headers = {"Accept": "text/html"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, resp.read().decode("utf-8"), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8"), dict(exc.headers)


def _seed(server: SelfHealHTTPServer, org: str = "acme") -> tuple[str, str]:
    """Issue an API key and seed bindings/events/runs; returns (key, key_id)."""
    store: HostedStateStore = server.hosted_store
    key_id, api_key = store.issue_api_key(org)
    store.upsert_repo_binding(
        org_id=org,
        installation_id=777,
        repo="acme/orders",
        base_branch="main",
        models_map={"OrderEvent": "models/order.py"},
    )
    server.drift_ledger.record_event(
        org_id=org,
        model_name="OrderEvent",
        fingerprint="fp123",
        has_drift=True,
        issue_count=2,
        issue_kinds=["missing_field", "type_mismatch"],
        pr_url="https://github.com/acme/orders/pull/42",
    )
    store.record_repair_run(
        org_id=org,
        repo="acme/orders",
        model_name="OrderEvent",
        model_path="models/order.py",
        fingerprint="fp123",
        original_source="class OrderEvent(BaseModel):\n    pass\n",
        status="pr_opened",
        pr_url="https://github.com/acme/orders/pull/42",
    )
    store.record_repair_run(
        org_id=org,
        repo="acme/orders",
        model_name="OrderEvent",
        model_path="models/order.py",
        fingerprint="fp999",
        original_source="class OrderEvent(BaseModel):\n    pass\n",
        status="escalated",
    )
    return api_key, key_id


def test_console_requires_api_key() -> None:
    with _running_server() as (_, base):
        status, _, _ = _get(f"{base}/console")
        assert status == 401
        status, _, _ = _get(f"{base}/console", token="shk_bogus")
        assert status == 401


def test_console_renders_per_org_data() -> None:
    with _running_server() as (server, base):
        api_key, _ = _seed(server)
        status, body, headers = _get(f"{base}/console", token=api_key)
        assert status == 200
        assert headers["Content-Type"].startswith("text/html")
        assert "Datapi SelfHeal Integration Console" in body
        assert "acme" in body
        assert "acme/orders" in body
        assert "OrderEvent" in body
        assert "fp123"[:8] in body or "fp123" in body
        assert "pr opened" in body
        assert "escalated" in body
        assert "https://github.com/acme/orders/pull/42" in body


def test_console_org_mismatch_forbidden() -> None:
    with _running_server() as (server, base):
        api_key, _ = _seed(server, org="acme")
        status, body, _ = _get(f"{base}/console?org_id=other-org", token=api_key)
        assert status == 403
        assert "org_mismatch" in body


def test_console_matching_org_param_ok() -> None:
    with _running_server() as (server, base):
        api_key, _ = _seed(server, org="acme")
        status, body, _ = _get(f"{base}/console?org_id=acme", token=api_key)
        assert status == 200
        assert "acme" in body


def test_console_shows_failure_intelligence_panel() -> None:
    from selfheal_api.knowledge import FailureDomain, SignatureOutcome

    with _running_server() as (server, base):
        api_key, _ = _seed(server)
        server.signature_library.record_outcome(
            domain=FailureDomain.SCHEMA_DRIFT,
            kind="",
            surface="OrderEvent",
            org_id="acme",
            outcome=SignatureOutcome.PR_OPENED,
            issue_kinds=("extra_field",),
        )
        server.signature_library.record_outcome(
            domain=FailureDomain.SCHEMA_DRIFT,
            kind="",
            surface="OtherModel",
            org_id="globex",
            outcome=SignatureOutcome.ESCALATED,
        )
        status, body, _ = _get(f"{base}/console", token=api_key)
        assert status == 200
        assert "Failure Intelligence" in body
        assert "schema_drift" in body
        assert "extra_field" in body
        assert "pr opened" in body
        # other org's signature event must not leak
        assert "OtherModel" not in body


def test_console_does_not_leak_other_orgs() -> None:
    with _running_server() as (server, base):
        api_key, _ = _seed(server, org="acme")
        # seed a second org with a distinctive repo
        store = server.hosted_store
        store.upsert_repo_binding(
            org_id="globex",
            installation_id=888,
            repo="globex/widgets",
            base_branch="main",
            models_map={"Widget": "models/widget.py"},
        )
        status, body, _ = _get(f"{base}/console", token=api_key)
        assert status == 200
        assert "acme/orders" in body
        assert "globex/widgets" not in body
        assert "globex" not in body
