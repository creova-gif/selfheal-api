from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server
from selfheal_api.server_hosted import HostedStateStore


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


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _get(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with _OPENER.open(req, timeout=5.0) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def _get_json(url: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    status, _, body = _get(url, headers)
    return status, json.loads(body.decode("utf-8"))


def _configure_hosted(server: SelfHealHTTPServer) -> None:
    server.github_app_slug = "selfheal-test"
    server.state_secret = "test-state-secret"


def test_install_link_not_configured() -> None:
    config = ServerConfig()
    with _running_server(config) as (_, base):
        status, payload = _get_json(f"{base}/install/link?org_id=acme")
    assert status == 503
    assert payload["error"] == "not_configured"


def test_install_link_requires_valid_org() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        for bad in ["", "bad org!", "x" * 200]:
            status, payload = _get_json(f"{base}/install/link?org_id={urllib.parse.quote(bad)}")
            assert status == 400, bad


def test_install_link_requires_auth_when_secret_set() -> None:
    config = ServerConfig(api_secret="topsecret")
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _ = _get_json(f"{base}/install/link?org_id=acme")
        assert status == 401
        status, payload = _get_json(
            f"{base}/install/link?org_id=acme",
            headers={"Authorization": "Bearer topsecret"},
        )
        assert status == 200
        assert payload["install_url"].startswith(
            "https://github.com/apps/selfheal-test/installations/new?state="
        )


def test_install_link_returns_signed_state_url() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, payload = _get_json(f"{base}/install/link?org_id=acme")
        assert status == 200
        url = payload["install_url"]
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        state = qs["state"][0]
        assert "." in state
        # nonce persisted server-side
        nonce = state.rsplit(".", 1)[0]
        assert server.hosted_store.consume_state_nonce(nonce) == "acme"


def test_install_callback_full_flow() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        _, link = _get_json(f"{base}/install/link?org_id=acme")
        state = urllib.parse.parse_qs(
            urllib.parse.urlparse(link["install_url"]).query
        )["state"][0]

        cb = (
            f"{base}/install/callback?installation_id=424242"
            f"&setup_action=install&state={urllib.parse.quote(state, safe='')}"
        )
        status, headers, _ = _get(cb)
        assert status == 302
        location = headers["Location"]
        assert location.startswith("/install/done#token=sit_")
        token = urllib.parse.unquote(location.split("#token=", 1)[1])

        # token binds org + installation, single-use
        assert server.hosted_store.consume_install_token(token) == ("acme", 424242)
        assert server.hosted_store.consume_install_token(token) is None
        assert server.hosted_store.org_owns_installation("acme", 424242)
        assert not server.hosted_store.org_owns_installation("other", 424242)


def test_install_callback_rejects_bad_state() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        cases = [
            "state=garbage&installation_id=1&setup_action=install",
            "state=nope.sig&installation_id=1&setup_action=install",
            "installation_id=1&setup_action=install",  # missing state
            "state=x.y&installation_id=abc&setup_action=install",
        ]
        for qs in cases:
            status, payload = _get_json(f"{base}/install/callback?{qs}")
            assert status == 400, qs
            assert "error" in payload


def test_install_callback_state_is_single_use() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        _, link = _get_json(f"{base}/install/link?org_id=acme")
        state = urllib.parse.parse_qs(
            urllib.parse.urlparse(link["install_url"]).query
        )["state"][0]
        cb = (
            f"{base}/install/callback?installation_id=7"
            f"&setup_action=install&state={urllib.parse.quote(state, safe='')}"
        )
        status, _, _ = _get(cb)
        assert status == 302
        # replay -> nonce already consumed
        status, payload = _get_json(cb)
        assert status == 400
        assert payload["error"] == "invalid or expired state"


def test_install_callback_tampered_signature() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        _, link = _get_json(f"{base}/install/link?org_id=acme")
        state = urllib.parse.parse_qs(
            urllib.parse.urlparse(link["install_url"]).query
        )["state"][0]
        nonce, _ = state.rsplit(".", 1)
        tampered = f"{nonce}.{'0' * 32}"
        status, payload = _get_json(
            f"{base}/install/callback?installation_id=7"
            f"&setup_action=install&state={urllib.parse.quote(tampered, safe='')}"
        )
        # nonce is consumed before sig check -> invalid or expired state
        assert status == 400


def test_install_callback_rejects_unsupported_action() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        _, link = _get_json(f"{base}/install/link?org_id=acme")
        state = urllib.parse.parse_qs(
            urllib.parse.urlparse(link["install_url"]).query
        )["state"][0]
        status, payload = _get_json(
            f"{base}/install/callback?installation_id=7"
            f"&setup_action=request_oauth&state={urllib.parse.quote(state, safe='')}"
        )
        assert status == 400
        assert "setup_action" in payload["error"]


def test_install_done_page() -> None:
    config = ServerConfig()
    with _running_server(config) as (_, base):
        status, headers, body = _get(f"{base}/install/done")
    assert status == 200
    assert "text/html" in headers.get("Content-Type", "")
    assert b"selfheal connect" in body
    assert b"script-src 'unsafe-inline'" in headers.get("Content-Security-Policy", "").encode()


def test_hosted_store_expiry_and_persistence(tmp_path: Any) -> None:
    db = tmp_path / "state.db"
    store = HostedStateStore(db_path=db)
    nonce = store.issue_state_nonce("acme", ttl=-1)  # already expired
    assert store.consume_state_nonce(nonce) is None

    token = store.issue_install_token("acme", 99, ttl=-1)
    assert store.consume_install_token(token) is None

    store2 = HostedStateStore(db_path=db)
    tok2 = store2.issue_install_token("acme", 100)
    assert store2.consume_install_token(tok2) == ("acme", 100)
    store2.close()
