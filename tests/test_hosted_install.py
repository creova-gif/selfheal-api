from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from selfheal_api.github_app import GitHubAPIError, GitHubAppAuth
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


def test_install_link_is_public_self_serve() -> None:
    """Install links are minted without auth — GitHub verification at
    callback is the real gate (org_id must match the installing account)."""
    config = ServerConfig(api_secret="topsecret")
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, payload = _get_json(f"{base}/install/link?org_id=acme")
        assert status == 200
        assert payload["install_url"].startswith(
            "https://github.com/apps/selfheal-test/installations/new?state="
        )


def test_install_link_browser_redirects_to_github() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, headers, _ = _get(
            f"{base}/install/link?org_id=acme",
            headers={"Accept": "text/html,application/xhtml+xml"},
        )
        assert status == 302
        assert headers["Location"].startswith(
            "https://github.com/apps/selfheal-test/installations/new?state="
        )


def test_start_page_renders_onboarding_form() -> None:
    config = ServerConfig()
    with _running_server(config) as (_, base):
        status, _, body = _get(f"{base}/start")
        assert status == 200
        text = body.decode("utf-8")
        assert 'action="/install/link"' in text
        assert 'name="org_id"' in text
        assert "GitHub" in text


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
        assert "expired or was already used" in payload["error"]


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


class _FakeGitHubAuth:
    """Stub for GitHubAppAuth.get_installation_account_login."""

    def __init__(self, login: str | None = None, error: Exception | None = None) -> None:
        self._login = login
        self._error = error
        self.calls: list[int] = []

    def get_installation_account_login(self, installation_id: int) -> str:
        self.calls.append(installation_id)
        if self._error is not None:
            raise self._error
        assert self._login is not None
        return self._login


def _callback_url(base: str, org_id: str, installation_id: int = 555) -> str:
    _, link = _get_json(f"{base}/install/link?org_id={org_id}")
    state = urllib.parse.parse_qs(
        urllib.parse.urlparse(link["install_url"]).query
    )["state"][0]
    return (
        f"{base}/install/callback?installation_id={installation_id}"
        f"&setup_action=install&state={urllib.parse.quote(state, safe='')}"
    )


def test_install_callback_verifies_org_matches_github_account() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        auth = _FakeGitHubAuth("acme")
        server.github_app_auth = cast(GitHubAppAuth, auth)

        status, headers, _ = _get(_callback_url(base, "acme"))
        assert status == 302
        assert auth.calls == [555]
        location = headers["Location"]
        token = urllib.parse.unquote(location.split("#token=", 1)[1])
        # canonical org_id comes from GitHub's account.login
        assert server.hosted_store.consume_install_token(token) == ("acme", 555)


def test_install_callback_rejects_org_spoofing() -> None:
    """Claiming someone else's org_id fails: the installing GitHub account
    must match the claimed org."""
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        server.github_app_auth = cast(GitHubAppAuth, _FakeGitHubAuth("eviluser"))

        status, _, body = _get(_callback_url(base, "acme-corp"))
        assert status == 403
        assert b"does not match the GitHub account" in body
        # no install token was minted for the victim org
        assert server.hosted_store.list_repo_bindings("acme-corp") == []


def test_install_callback_org_match_is_case_insensitive() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        # GitHub returns canonical casing; typed org_id may differ
        server.github_app_auth = cast(GitHubAppAuth, _FakeGitHubAuth("Acme-Corp"))

        status, headers, _ = _get(_callback_url(base, "acme-corp"))
        assert status == 302
        token = urllib.parse.unquote(headers["Location"].split("#token=", 1)[1])
        # canonical login casing is used downstream
        assert server.hosted_store.consume_install_token(token) == ("Acme-Corp", 555)


def test_install_callback_github_api_failure_is_retryable() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        server.github_app_auth = cast(
            GitHubAppAuth,
            _FakeGitHubAuth(error=GitHubAPIError("boom", status_code=500)),
        )
        status, _, _ = _get(_callback_url(base, "acme"))
        assert status == 502


def test_root_redirects_to_start() -> None:
    config = ServerConfig()
    with _running_server(config) as (_, base):
        status, headers, _ = _get(f"{base}/")
        assert status == 302
        assert headers["Location"] == "/start"


def test_console_signin_page_for_browsers() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _, body = _get(
            f"{base}/console", headers={"Accept": "text/html"}
        )
        assert status == 401
        text = body.decode("utf-8")
        assert 'action="/console/session"' in text
        assert 'name="key"' in text
        assert "shk_" in text


def test_console_signin_page_links_to_start() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _, body = _get(
            f"{base}/console", headers={"Accept": "text/html"}
        )
        assert status == 401
        assert 'href="/start"' in body.decode("utf-8")


def test_console_signout_clears_cookie() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        _key_id, api_key = server.hosted_store.issue_api_key("acme")
        status, headers, _ = _get(f"{base}/console?key={api_key}")
        assert status == 302
        status, headers, _ = _get(f"{base}/console/signout")
        assert status == 302
        assert headers["Location"] == "/console"
        assert "Max-Age=0" in headers["Set-Cookie"]


def _post_form(
    url: str, fields: dict[str, str], headers: dict[str, str] | None = None
) -> tuple[int, dict[str, str], bytes]:
    body = urllib.parse.urlencode(fields).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            **(headers or {}),
        },
        method="POST",
    )
    try:
        with _OPENER.open(req, timeout=5.0) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def test_console_session_post_exchanges_key() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        _key_id, api_key = server.hosted_store.issue_api_key("acme")
        status, headers, _ = _post_form(
            f"{base}/console/session",
            {"key": api_key},
            headers={"Accept": "text/html"},
        )
        assert status == 302
        assert headers["Location"] == "/console"
        assert "selfheal_console=" in headers["Set-Cookie"]
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        status, _, body = _get(f"{base}/console", headers={"Cookie": cookie})
        assert status == 200
        assert "acme" in body.decode("utf-8")


def test_console_session_post_rejects_bad_key() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _, body = _post_form(
            f"{base}/console/session",
            {"key": "shk_bogus"},
            headers={"Accept": "text/html"},
        )
        assert status == 401
        text = body.decode("utf-8")
        assert "Invalid or revoked API key" in text
        assert 'action="/console/session"' in text


def test_console_session_post_json_error_without_html() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _, body = _post_form(f"{base}/console/session", {"key": "shk_bogus"})
        assert status == 401
        assert json.loads(body.decode("utf-8"))["error"] == "invalid or revoked api key"


def _console_cookie_for(server: SelfHealHTTPServer, base: str, org: str) -> str:
    _key_id, api_key = server.hosted_store.issue_api_key(org)
    status, headers, _ = _get(f"{base}/console?key={api_key}")
    assert status == 302
    return headers["Set-Cookie"].split(";", 1)[0]


def test_hosted_dashboard_requires_console_auth() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _, _ = _get(f"{base}/dashboard?org_id=acme")
        assert status == 401
        cookie = _console_cookie_for(server, base, "acme")
        status, _, body = _get(
            f"{base}/dashboard?org_id=acme",
            headers={"Cookie": cookie},
        )
        assert status == 200
        assert b"acme" in body


def test_hosted_dashboard_rejects_wrong_org() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        cookie = _console_cookie_for(server, base, "acme")
        status, _, _ = _get(
            f"{base}/dashboard?org_id=other-org",
            headers={"Cookie": cookie},
        )
        # 401, not 403 — a credential for a different org must not learn
        # whether the requested org exists.
        assert status == 401


def test_hosted_events_api_requires_console_auth() -> None:
    config = ServerConfig()
    with _running_server(config) as (server, base):
        _configure_hosted(server)
        status, _, _ = _get(f"{base}/api/v1/events?org_id=acme")
        assert status == 401
        cookie = _console_cookie_for(server, base, "acme")
        status, _, _ = _get(
            f"{base}/api/v1/events?org_id=acme",
            headers={"Cookie": cookie},
        )
        assert status == 200


def test_self_hosted_dashboard_stays_open() -> None:
    """Without hosted config, single-tenant mode keeps open reads."""
    config = ServerConfig()
    with _running_server(config) as (_, base):
        status, _, _ = _get(f"{base}/dashboard?org_id=org-dash")
        assert status == 200
