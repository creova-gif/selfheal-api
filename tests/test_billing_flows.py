from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import Message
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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _raw_get(
    url: str, cookie: str | None = None
) -> tuple[int, Message, bytes]:
    headers = {"Cookie": cookie} if cookie else {}
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _OPENER.open(req, timeout=5.0) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def _console_cookie(base: str, key: str) -> str:
    status, headers, _ = _raw_get(f"{base}/console?key={key}")
    assert status == 302
    assert headers["Location"] == "/console"
    set_cookie = headers["Set-Cookie"]
    assert "selfheal_console=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "SameSite=Strict" in set_cookie
    return set_cookie.split(";", 1)[0]


def test_console_key_signin_sets_session_cookie() -> None:
    with _running_server() as (server, base):
        server.state_secret = "s3cret"
        key = _api_key(server, base)
        cookie = _console_cookie(base, key)
        status, _, body = _raw_get(f"{base}/console", cookie=cookie)
        assert status == 200
        assert b"Datapi SelfHeal Integration Console" in body
        # billing panel hidden when Stripe is not configured
        assert b"/billing/upgrade" not in body


def test_console_rejects_invalid_key_and_tampered_cookie() -> None:
    with _running_server() as (server, base):
        server.state_secret = "s3cret"
        key = _api_key(server, base)
        status, _, _ = _raw_get(f"{base}/console?key=shk_bogus")
        assert status == 401
        cookie = _console_cookie(base, key)
        name, _, value = cookie.partition("=")
        tampered = f"{name}={value[:-4]}dead"
        status, _, _ = _raw_get(f"{base}/console", cookie=tampered)
        assert status == 401
        status, _, _ = _raw_get(f"{base}/console")
        assert status == 401


def test_console_renders_billing_notice_and_upgrade_panel() -> None:
    with _running_server() as (server, base):
        server.state_secret = "s3cret"
        server.stripe_api = _FakeStripe()
        server.stripe_price_ids = {"pro": "price_pro_49", "team": "price_team_199"}
        key = _api_key(server, base)
        cookie = _console_cookie(base, key)
        status, _, body = _raw_get(f"{base}/console?billing=success", cookie=cookie)
        assert status == 200
        assert b"Subscription activated" in body
        assert b"/billing/upgrade?plan=pro" in body
        assert b"/billing/upgrade?plan=team" in body
        status, _, body = _raw_get(f"{base}/console?billing=cancel", cookie=cookie)
        assert b"Checkout canceled" in body


def test_billing_upgrade_redirects_to_stripe_checkout() -> None:
    with _running_server() as (server, base):
        server.state_secret = "s3cret"
        fake = _FakeStripe()
        server.stripe_api = fake
        server.stripe_price_ids = {"pro": "price_pro_49", "team": "price_team_199"}
        server.public_base_url = "https://selfheal.example.com"
        key = _api_key(server, base)
        cookie = _console_cookie(base, key)
        status, headers, _ = _raw_get(
            f"{base}/billing/upgrade?plan=pro", cookie=cookie
        )
        assert status == 302
        assert headers["Location"].startswith("https://stripe.test/")
        path, params = fake.calls[-1]
        assert path == "/v1/checkout/sessions"
        assert params["metadata[plan]"] == "pro"
        assert "/console?billing=success" in params["success_url"]
        assert "/console?billing=cancel" in params["cancel_url"]


def test_billing_upgrade_subscribed_redirects_to_portal() -> None:
    with _running_server() as (server, base):
        server.state_secret = "s3cret"
        fake = _FakeStripe()
        server.stripe_api = fake
        server.stripe_price_ids = {"pro": "price_pro_49", "team": "price_team_199"}
        server.billing_store.upsert_subscription(
            SubscriptionState(
                org_id="acme",
                plan=PlanTier.PRO,
                status="active",
                stripe_customer_id="cus_1",
            )
        )
        key = _api_key(server, base)
        cookie = _console_cookie(base, key)
        status, headers, _ = _raw_get(
            f"{base}/billing/upgrade?plan=team", cookie=cookie
        )
        assert status == 302
        assert headers["Location"].startswith("https://stripe.test/")
        # portal session created, NOT a second checkout session
        assert fake.calls[-1][0] == "/v1/billing_portal/sessions"
        assert all(c[0] != "/v1/checkout/sessions" for c in fake.calls)


def test_billing_manage_redirects_and_no_subscription_fallback() -> None:
    with _running_server() as (server, base):
        server.state_secret = "s3cret"
        server.stripe_api = _FakeStripe()
        key = _api_key(server, base)
        cookie = _console_cookie(base, key)
        status, headers, _ = _raw_get(f"{base}/billing/manage", cookie=cookie)
        assert status == 302
        assert headers["Location"] == "/console?billing=no_subscription"
        server.billing_store.upsert_subscription(
            SubscriptionState(
                org_id="acme",
                plan=PlanTier.PRO,
                status="active",
                stripe_customer_id="cus_9",
            )
        )
        status, headers, _ = _raw_get(f"{base}/billing/manage", cookie=cookie)
        assert status == 302
        assert headers["Location"].startswith("https://stripe.test/")


def test_checkout_session_rejects_when_already_subscribed() -> None:
    with _running_server() as (server, base):
        fake = _FakeStripe()
        server.stripe_api = fake
        server.stripe_price_ids = {"pro": "price_pro_49", "team": "price_team_199"}
        key = _api_key(server, base)
        server.billing_store.upsert_subscription(
            SubscriptionState(
                org_id="acme",
                plan=PlanTier.PRO,
                status="active",
                stripe_customer_id="cus_1",
            )
        )
        status, payload = _request(
            "POST", f"{base}/billing/checkout-session", {"plan": "team"}, token=key
        )
        assert status == 409
        assert payload["error"] == "already_subscribed"
        assert payload["portal_url"].startswith("https://stripe.test/")
        # no checkout session was created
        assert all(c[0] != "/v1/checkout/sessions" for c in fake.calls)


def test_paid_limits_require_active_subscription_status() -> None:
    with _running_server() as (server, _base):
        store = server.billing_store
        for status_value, expected_rpm in (
            ("active", 120),
            ("trialing", 120),
            ("past_due", 120),
            ("incomplete", 30),
            ("incomplete_expired", 30),
            ("canceled", 30),
            ("unpaid", 30),
        ):
            store.upsert_subscription(
                SubscriptionState(
                    org_id="acme", plan=PlanTier.PRO, status=status_value
                )
            )
            limits = store.get_limits("acme")
            assert limits.max_requests_per_minute == expected_rpm, status_value
