"""EXP-24 — runtime incident ingestion (`POST /webhooks/incidents`)."""

from __future__ import annotations

import hashlib
import hmac
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from selfheal_api.autoheal import (
    AutoHealGitHubAuth,
    AutoHealWorker,
    HostedAutoHealRunner,
)
from selfheal_api.github_app import InstallationRecord
from selfheal_api.incidents import (
    IncidentWebhookRequest,
    classify_incident,
    incident_fingerprint,
)
from selfheal_api.knowledge import FailureDomain, SignatureOutcome
from selfheal_api.server import (
    SelfHealHTTPServer,
    ServerConfig,
    TenantConfig,
    create_server,
)


def _sign_body(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@contextmanager
def _running_server(config: ServerConfig) -> Iterator[tuple[SelfHealHTTPServer, str]]:
    server = create_server(host="127.0.0.1", port=0, config=config, model_registry={})
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _post(url: str, body: bytes, headers: dict[str, str]) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def _incident_body(**overrides: Any) -> bytes:
    payload: dict[str, Any] = {
        "title": "Checkout API timing out",
        "error_type": "ReadTimeout",
        "service": "checkout",
        "source": "sentry",
        "level": "critical",
        "count": 3,
    }
    payload.update(overrides)
    return json.dumps(payload).encode("utf-8")


# --- classification -------------------------------------------------------


def test_classify_timeout_is_latency() -> None:
    req = IncidentWebhookRequest(title="upstream read timed out")
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.LATENCY
    assert cls.kind == "timeout"


def test_classify_connection_refused_is_dependency() -> None:
    req = IncidentWebhookRequest(
        title="boom", message="ConnectionRefusedError: econnrefused 10.0.0.1:443"
    )
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.DEPENDENCY
    assert cls.kind == "connection_error"


def test_classify_5xx_is_dependency_upstream() -> None:
    req = IncidentWebhookRequest(title="GET /v1/orders returned 503")
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.DEPENDENCY
    assert cls.kind == "upstream_error"


def test_classify_schema_language_is_contract_error() -> None:
    req = IncidentWebhookRequest(title="payload failed schema validation")
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.SCHEMA_DRIFT
    assert cls.kind == "contract_error"


def test_classify_404_is_runtime_client_error() -> None:
    req = IncidentWebhookRequest(title="resource not found (404)")
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.RUNTIME_ERROR
    assert cls.kind == "client_error"


def test_classify_config_error() -> None:
    req = IncidentWebhookRequest(title="missing env var STRIPE_SECRET_KEY")
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.CONFIG
    assert cls.kind == "config_error"


def test_classify_default_is_runtime_exception() -> None:
    req = IncidentWebhookRequest(title="NullPointerException in worker")
    cls = classify_incident(req)
    assert cls.domain == FailureDomain.RUNTIME_ERROR
    assert cls.kind == "exception"


def test_classify_surface_prefers_model() -> None:
    req = IncidentWebhookRequest(title="boom", model="OrderEvent", service="api")
    assert classify_incident(req).surface == "orderevent"


def test_fingerprint_client_supplied_wins() -> None:
    req = IncidentWebhookRequest(title="x", fingerprint="abc123")
    assert incident_fingerprint(req) == "cli:abc123"


def test_fingerprint_deterministic_and_normalized() -> None:
    a = IncidentWebhookRequest(title="ReadTimeout: GET /x", error_type="ReadTimeout")
    b = IncidentWebhookRequest(title="readtimeout:   get /x", error_type="readtimeout")
    assert incident_fingerprint(a) == incident_fingerprint(b)
    assert incident_fingerprint(a).startswith("sha256:")


# --- webhook ---------------------------------------------------------------


def _config() -> ServerConfig:
    return ServerConfig(
        tenants={"org-a": TenantConfig(webhook_secret="sec-a", max_requests_per_minute=60)},
        allow_unregistered_tenants=False,
    )


def _signed_headers(secret: str, body: bytes) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-SelfHeal-Org": "org-a",
        "X-Hub-Signature-256": _sign_body(secret, body),
    }


def test_incident_webhook_requires_org_header() -> None:
    with _running_server(_config()) as (_, base):
        body = _incident_body()
        status, _ = _post(
            f"{base}/webhooks/incidents",
            body,
            {"Content-Type": "application/json", "X-Hub-Signature-256": _sign_body("sec-a", body)},
        )
        assert status == 400


def test_incident_webhook_rejects_bad_signature() -> None:
    with _running_server(_config()) as (_, base):
        body = _incident_body()
        status, data = _post(
            f"{base}/webhooks/incidents",
            body,
            {
                "Content-Type": "application/json",
                "X-SelfHeal-Org": "org-a",
                "X-Hub-Signature-256": "sha256=deadbeef",
            },
        )
        assert status == 401
        assert data["error"] == "invalid or missing webhook signature"


def test_incident_webhook_ingests_and_records_signature() -> None:
    with _running_server(_config()) as (server, base):
        body = _incident_body()
        status, data = _post(
            f"{base}/webhooks/incidents", body, _signed_headers("sec-a", body)
        )
        assert status == 202
        assert data["status"] == "ingested"
        assert data["domain"] == "latency"
        assert data["kind"] == "timeout"
        assert data["surface"] == "checkout"
        assert data["auto_heal"] is False

        sig = server.signature_library.get_signature(data["signature_id"])
        assert sig is not None
        assert sig.domain == "latency"
        # count=3 weighted the occurrence counter
        assert sig.occurrences == 3
        events = server.signature_library.list_org_events("org-a")
        assert len(events) == 1
        assert events[0]["outcome"] == str(SignatureOutcome.INGESTED)
        assert "sentry" in (events[0]["detail"] or "")


def test_incident_webhook_rejects_unknown_org() -> None:
    with _running_server(_config()) as (_, base):
        body = _incident_body()
        headers = _signed_headers("sec-a", body)
        headers["X-SelfHeal-Org"] = "org-b"
        status, _ = _post(f"{base}/webhooks/incidents", body, headers)
        assert status == 403


def test_incident_webhook_validates_schema() -> None:
    with _running_server(_config()) as (_, base):
        body = json.dumps({"unexpected": "field"}).encode("utf-8")
        status, data = _post(
            f"{base}/webhooks/incidents", body, _signed_headers("sec-a", body)
        )
        assert status == 400
        assert "invalid incident schema" in data["error"]


def test_incident_with_payload_and_binding_enqueues_auto_heal() -> None:
    with _running_server(_config()) as (server, base):
        server.installation_registry.upsert(
            InstallationRecord(
                installation_id=777,
                org_id="org-a",
                account_login="orga",
                repositories=("orga/widgets",),
            )
        )
        server.installation_registry.update_org_settings(
            "org-a", auto_heal_enabled=True
        )
        server.hosted_store.upsert_repo_binding(
            org_id="org-a",
            installation_id=777,
            repo="orga/widgets",
            base_branch="main",
            models_map={"OrderPayload": "models/order.py"},
        )
        # The worker is only auto-created when GitHub App auth is
        # configured; wire one against the server's own stores.
        runner = HostedAutoHealRunner(
            billing_store=server.billing_store,
            installation_registry=server.installation_registry,
            hosted_store=server.hosted_store,
            drift_ledger=server.drift_ledger,
            github_auth=cast(AutoHealGitHubAuth, object()),
            signature_library=server.signature_library,
        )
        worker = AutoHealWorker(runner)
        worker.start()
        server.auto_heal_worker = worker
        body = _incident_body(
            title="OrderPayload rejected upstream payload",
            model="OrderPayload",
            payload={"order_id": "o1", "customer_email": "a@b.c", "amount_cents": 1},
        )
        status, data = _post(
            f"{base}/webhooks/incidents", body, _signed_headers("sec-a", body)
        )
        assert status == 202
        assert data["auto_heal"] is True
        # signature still recorded for the incident itself
        assert server.signature_library.get_signature(data["signature_id"])
        worker.stop()
