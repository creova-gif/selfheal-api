from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from selfheal_api.billing import PlanTier, SubscriptionState
from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server
from selfheal_api.server_hosted import HostedStateStore


class _FakeStripe:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []

    def post_form(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        self.calls.append((path, params))
        return {"url": f"https://stripe.test/{path.split('/')[-1]}?x=1", "id": "cs_test_1"}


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


def _request(
    method: str, url: str, body: dict[str, Any] | None = None, token: str | None = None
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"error": raw[:200]}
        return exc.code, payload


def _api_key(server: SelfHealHTTPServer, base: str, org: str = "acme") -> str:
    store: HostedStateStore = server.hosted_store
    _, raw = store.issue_api_key(org)
    return raw


def test_checkout_session_happy_path() -> None:
    with _running_server() as (server, base):
        fake = _FakeStripe()
        server.stripe_api = fake
        server.stripe_price_ids = {"pro": "price_pro_49", "team": "price_team_199"}
        server.public_base_url = "https://selfheal.example.com"
        key = _api_key(server, base)

        status, payload = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "pro"}, token=key
        )
        assert status == 200
        assert payload["checkout_url"].startswith("https://stripe.test/")
        assert payload["session_id"] == "cs_test_1"

        path, params = fake.calls[0]
        assert path == "/v1/checkout/sessions"
        assert params["mode"] == "subscription"
        assert params["client_reference_id"] == "acme"
        assert params["metadata[org_id]"] == "acme"
        assert params["metadata[plan]"] == "pro"
        assert params["subscription_data[metadata][org_id]"] == "acme"
        assert params["line_items[0][price]"] == "price_pro_49"
        assert params["line_items[0][quantity]"] == "1"
        assert "billing=success" in params["success_url"]


def test_checkout_rejects_free_and_unknown_plan() -> None:
    with _running_server() as (server, base):
        server.stripe_api = _FakeStripe()
        server.stripe_price_ids = {"pro": "price_pro"}
        key = _api_key(server, base)
        status, _ = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "free"}, token=key
        )
        assert status == 400
        status, payload = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "enterprise"}, token=key
        )
        assert status == 400
        status, payload = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "team"}, token=key
        )
        assert status == 400  # team price not configured


def test_checkout_not_configured_and_auth() -> None:
    with _running_server() as (server, base):
        key = _api_key(server, base)
        status, _ = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "pro"}, token=key
        )
        assert status == 503
        status, _ = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "pro"}
        )
        assert status == 401


def test_portal_requires_customer() -> None:
    with _running_server() as (server, base):
        server.stripe_api = _FakeStripe()
        key = _api_key(server, base)
        status, payload = _request(
            "POST", f"{base}/billing/portal-session", token=key
        )
        assert status == 409
        assert "checkout" in payload["error"]


def test_portal_happy_path() -> None:
    with _running_server() as (server, base):
        fake = _FakeStripe()
        server.stripe_api = fake
        key = _api_key(server, base, org="acme")
        server.billing_store.upsert_subscription(
            SubscriptionState(
                org_id="acme",
                plan=PlanTier.PRO,
                status="active",
                stripe_customer_id="cus_123",
            )
        )
        status, payload = _request(
            "POST", f"{base}/billing/portal-session", token=key
        )
        assert status == 200
        assert "portal_url" in payload
        path, params = fake.calls[0]
        assert path == "/v1/billing_portal/sessions"
        assert params["customer"] == "cus_123"


def test_portal_not_configured() -> None:
    with _running_server() as (server, base):
        key = _api_key(server, base)
        server.billing_store.upsert_subscription(
            SubscriptionState(org_id="acme", stripe_customer_id="cus_1")
        )
        status, _ = _request("POST", f"{base}/billing/portal-session", token=key)
        assert status == 503
