"""T12/EXP-11: `selfheal doctor --deploy-url` deploy-config checks."""

from __future__ import annotations

import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from typing import Any

import pytest

from selfheal_api.cli import main

HOSTED_ENV = (
    "SELFHEAL_STATE_SECRET",
    "SELFHEAL_JOBS_TOKEN",
    "SELFHEAL_DB_PATH",
    "SELFHEAL_PUBLIC_BASE_URL",
    "SELFHEAL_GITHUB_APP_ID",
    "SELFHEAL_GITHUB_APP_PRIVATE_KEY",
    "SELFHEAL_GITHUB_APP_SLUG",
    "SELFHEAL_WEBHOOK_SECRET",
    "STRIPE_SECRET_KEY",
    "STRIPE_WEBHOOK_SECRET",
)


class _HealthzHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/healthz":
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def healthz_url() -> Iterator[str]:
    server = HTTPServer(("127.0.0.1", 0), _HealthzHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_doctor_json_includes_deploy_env(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in HOSTED_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SELFHEAL_STATE_SECRET", "s3cr3t-value")

    rc = main(["doctor", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert rc == 0
    env = report["deploy"]["env"]
    assert env["SELFHEAL_STATE_SECRET"] == {"configured": True}
    assert env["STRIPE_SECRET_KEY"] == {"configured": False}
    # Secrets must never leak values.
    assert "s3cr3t-value" not in json.dumps(report)


def test_doctor_deploy_url_healthz_ok(
    capsys: pytest.CaptureFixture[str],
    healthz_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SELFHEAL_JOBS_TOKEN", "tok")
    rc = main(["doctor", "--json", "--deploy-url", healthz_url])
    report = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert report["deploy"]["healthz"] == {"url": healthz_url, "ok": True}


def test_doctor_deploy_url_unreachable_is_not_fatal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SELFHEAL_JOBS_TOKEN", raising=False)
    rc = main(["doctor", "--json", "--deploy-url", "http://127.0.0.1:1"])
    report = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert report["deploy"]["healthz"]["ok"] is False


def test_doctor_human_output_lists_missing_env(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in HOSTED_ENV:
        monkeypatch.delenv(name, raising=False)
    rc = main(["doctor"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "[deploy] hosted env:" in out
    assert "SELFHEAL_STATE_SECRET" in out
