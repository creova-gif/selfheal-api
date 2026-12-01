from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from selfheal_api.cli import main as cli_main
from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server


@contextmanager
def _running_server(config: ServerConfig | None = None) -> Iterator[tuple[SelfHealHTTPServer, str]]:
    server = create_server(
        host="127.0.0.1", port=0, config=config or ServerConfig(), model_registry={}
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
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    token: str | None = None,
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


def _install_token(server: SelfHealHTTPServer, base: str, org: str = "acme") -> str:
    """Drive the install flow and return the raw install token."""
    server.github_app_slug = "selfheal-test"
    server.state_secret = "s3cret"
    status, link = _request("GET", f"{base}/install/link?org_id={org}")
    assert status == 200
    state = urllib.parse.parse_qs(urllib.parse.urlparse(link["install_url"]).query)[
        "state"
    ][0]
    cb = (
        f"{base}/install/callback?installation_id=777"
        f"&setup_action=install&state={urllib.parse.quote(state, safe='')}"
    )
    req = urllib.request.Request(cb, method="GET")
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a: Any, **k: Any) -> None:
            return None
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(req, timeout=5.0)
    except urllib.error.HTTPError as exc:
        assert exc.code == 302
        location = exc.headers["Location"]
    else:  # pragma: no cover - redirect expected
        raise AssertionError("expected 302")
    return urllib.parse.unquote(location.split("#token=", 1)[1])


def _exchange(base: str, token: str) -> tuple[int, dict[str, Any]]:
    return _request("POST", f"{base}/connect/exchange", {"install_token": token})


def test_exchange_happy_path() -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)
        status, payload = _exchange(base, itok)
        assert status == 200
        assert payload["org_id"] == "acme"
        assert payload["api_key"].startswith("shk_")
        assert payload["installation_id"] == 777

        # verify with the new key
        vstatus, vpayload = _request("GET", f"{base}/connect/verify", token=payload["api_key"])
        assert vstatus == 200
        assert vpayload["org_id"] == "acme"


def test_exchange_rejects_invalid_and_reused_token() -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)
        status, _ = _exchange(base, "sit_bogus")
        assert status == 401
        status, payload = _exchange(base, itok)
        assert status == 200
        # single-use: replay fails
        status, payload = _exchange(base, itok)
        assert status == 401
        assert "already used" in payload["error"] or "invalid" in payload["error"]


def test_exchange_requires_body() -> None:
    with _running_server() as (_, base):
        status, _ = _request("POST", f"{base}/connect/exchange", {})
        assert status == 400


def test_verify_rejects_bad_key() -> None:
    with _running_server() as (_, base):
        status, _ = _request("GET", f"{base}/connect/verify", token="shk_deadbeef")
        assert status == 401
        status, _ = _request("GET", f"{base}/connect/verify")
        assert status == 401


def test_rotate_invalidates_old_key() -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)
        _, payload = _exchange(base, itok)
        old_key = payload["api_key"]

        status, rotated = _request("POST", f"{base}/connect/rotate", token=old_key)
        assert status == 200
        assert rotated["api_key"].startswith("shk_")
        assert rotated["api_key"] != old_key

        # old key is dead, new key works
        status, _ = _request("GET", f"{base}/connect/verify", token=old_key)
        assert status == 401
        status, v = _request("GET", f"{base}/connect/verify", token=rotated["api_key"])
        assert status == 200 and v["org_id"] == "acme"


def test_delete_key_revokes() -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)
        _, payload = _exchange(base, itok)
        key_id = payload["key_id"]
        key = payload["api_key"]

        # mint a second key to delete the first (can't delete the key you're using)
        _, second = _exchange(base, _install_token(server, base, org="acme2"))
        # second key belongs to acme2 — cannot revoke acme's key
        status, _ = _request("DELETE", f"{base}/connect/keys/{key_id}", token=second["api_key"])
        assert status == 404

        # acme's own key deletes its first key; verify then fails.
        status, resp = _request("DELETE", f"{base}/connect/keys/{key_id}", token=key)
        assert status == 200 and resp["revoked"] is True
        status, _ = _request("GET", f"{base}/connect/verify", token=key)
        assert status == 401
        # idempotent-ish: second delete -> 404
        status, _ = _request("DELETE", f"{base}/connect/keys/{key_id}", token=second["api_key"])
        assert status == 404


def test_bind_requires_ownership() -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)  # org=acme owns installation 777
        _, payload = _exchange(base, itok)
        key = payload["api_key"]

        # org acme can bind repo to installation 777
        status, resp = _request(
            "POST",
            f"{base}/connect/bind",
            {
                "installation_id": 777,
                "repo": "acme/widgets",
                "base_branch": "main",
                "models_map": {"Order": "src/models.py"},
            },
            token=key,
        )
        assert status == 200 and resp["bound"] is True

        # foreign installation -> 403
        status, _ = _request(
            "POST",
            f"{base}/connect/bind",
            {"installation_id": 999999, "repo": "acme/other"},
            token=key,
        )
        assert status == 403

        # binding persisted
        binding = server.hosted_store.get_repo_binding("acme", "acme/widgets")
        assert binding is not None
        assert binding["installation_id"] == 777
        assert binding["models_map"] == {"Order": "src/models.py"}
        assert server.hosted_store.list_repo_bindings("acme")[0]["repo"] == "acme/widgets"

        # upsert updates in place
        _request(
            "POST",
            f"{base}/connect/bind",
            {"installation_id": 777, "repo": "acme/widgets", "models_map": {}},
            token=key,
        )
        assert len(server.hosted_store.list_repo_bindings("acme")) == 1


def test_bind_validates_body() -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)
        _, payload = _exchange(base, itok)
        key = payload["api_key"]
        bad_cases: list[dict[str, Any]] = [
            {},
            {"installation_id": "x", "repo": "a/b"},
            {"installation_id": 777},
            {"installation_id": 777, "repo": "a/b", "models_map": {"k": 1}},
        ]
        for bad in bad_cases:
            status, _ = _request("POST", f"{base}/connect/bind", bad, token=key)
            assert status == 400, bad


def test_cli_connect_end_to_end(tmp_path: Path, capsys: Any) -> None:
    with _running_server() as (server, base):
        itok = _install_token(server, base)
        cfg = tmp_path / "selfheal.config.json"
        rc = cli_main(
            ["connect", "--token", itok, "--server", base, "--config", str(cfg)]
        )
        assert rc == 0
        out = capsys.readouterr().out
        assert "shk_" in out
        data = json.loads(cfg.read_text())
        assert data["org"]["org_id"] == "acme"
        assert data["org"]["api_base_url"] == base
        # API key must NOT be persisted to the config file
        assert "shk_" not in cfg.read_text()


def test_cli_connect_bad_token(tmp_path: Path, capsys: Any) -> None:
    with _running_server() as (_, base):
        rc = cli_main(
            [
                "connect",
                "--token",
                "sit_nope",
                "--server",
                base,
                "--config",
                str(tmp_path / "c.json"),
            ]
        )
        assert rc == 1
        assert "error" in capsys.readouterr().err
