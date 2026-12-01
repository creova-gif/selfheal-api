from __future__ import annotations

import json
import smtplib
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from selfheal_api.github_app import InstallationRecord, InstallationRegistry
from selfheal_api.notifier import (
    DriftAlert,
    EmailAlertNotifier,
    PagerDutyNotifier,
    _alert_severity,
)
from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server


def _alert(**over: Any) -> DriftAlert:
    base: dict[str, Any] = {
        "org_id": "acme",
        "model_name": "Order",
        "fingerprint": "fp123",
        "issue_count": 2,
        "issue_kinds": ("type_mismatch", "extra_field"),
    }
    base.update(over)
    return DriftAlert(**base)


class _FakeSMTP:
    """Captures sent messages instead of talking to a server."""

    sent: list[tuple[str, str, str]] = []

    def __init__(self, host: str, port: int, timeout: float | None = None) -> None:
        self.host = host
        self.port = port

    def __enter__(self) -> _FakeSMTP:
        return self

    def __exit__(self, *a: Any) -> None:
        return None

    def starttls(self) -> None:
        return None

    def login(self, user: str, password: str) -> None:
        return None

    def send_message(self, msg: Any) -> None:
        _FakeSMTP.sent.append((msg["To"], msg["Subject"], msg.get_content()))


def test_email_notifier_sends_alert() -> None:
    _FakeSMTP.sent = []
    notifier = EmailAlertNotifier(
        smtp_host="smtp.test",
        smtp_port=587,
        smtp_user="u",
        smtp_password="p",
        from_addr="selfheal@test",
        recipient="ops@acme.test",
        use_starttls=False,
    )
    with patch("smtplib.SMTP", _FakeSMTP):
        assert notifier.notify(_alert()) is True
    assert len(_FakeSMTP.sent) == 1
    to, subject, body = _FakeSMTP.sent[0]
    assert to == "ops@acme.test"
    assert "Order" in subject
    assert "fp123" in body
    assert "type_mismatch" in body


def test_email_notifier_resolves_per_org_and_skips() -> None:
    _FakeSMTP.sent = []
    calls: list[str] = []

    def resolver(org_id: str) -> str | None:
        calls.append(org_id)
        return "org@acme.test" if org_id == "acme" else None

    notifier = EmailAlertNotifier(
        smtp_host="smtp.test",
        from_addr="selfheal@test",
        recipient=resolver,
        use_starttls=False,
    )
    with patch("smtplib.SMTP", _FakeSMTP):
        assert notifier.notify(_alert(org_id="acme")) is True
        assert notifier.notify(_alert(org_id="other")) is False
    assert calls == ["acme", "other"]
    assert len(_FakeSMTP.sent) == 1


def test_email_notifier_smtp_failure_returns_false() -> None:
    class _BoomSMTP(_FakeSMTP):
        def send_message(self, msg: Any) -> None:
            raise smtplib.SMTPException("nope")

    notifier = EmailAlertNotifier(
        smtp_host="smtp.test",
        from_addr="selfheal@test",
        recipient="ops@acme.test",
        use_starttls=False,
    )
    with patch("smtplib.SMTP", _BoomSMTP):
        assert notifier.notify(_alert()) is False


def test_pagerduty_payload_and_severity() -> None:
    assert _alert_severity(_alert(issue_kinds=("type_mismatch",))) == "critical"
    assert _alert_severity(_alert(issue_kinds=("missing_field",))) == "error"
    assert _alert_severity(_alert(issue_kinds=("extra_field",))) == "warning"

    captured: list[dict[str, Any]] = []

    class _Resp:
        status = 202

        def __enter__(self) -> _Resp:
            return self

        def __exit__(self, *a: Any) -> None:
            return None

        def read(self) -> bytes:
            return b"{}"

    def fake_urlopen(req: Any, timeout: float | None = None) -> _Resp:
        captured.append(json.loads(req.data.decode("utf-8")))
        return _Resp()

    notifier = PagerDutyNotifier(
        routing_key="pd-key",
        events_url="https://events.test/enqueue",
        allow_private_urls=True,
    )
    with patch("urllib.request.urlopen", fake_urlopen):
        assert notifier.notify(_alert()) is True
    payload = captured[0]
    assert payload["routing_key"] == "pd-key"
    assert payload["dedup_key"] == "fp123"
    assert payload["event_action"] == "trigger"
    assert payload["payload"]["severity"] == "critical"
    assert payload["payload"]["component"] == "Order"


def test_pagerduty_skips_without_routing_key() -> None:
    notifier = PagerDutyNotifier(
        routing_key=lambda org: None,
        events_url="https://events.test/enqueue",
        allow_private_urls=True,
    )
    assert notifier.notify(_alert()) is False


def test_installation_registry_settings_migration(tmp_path: Any) -> None:
    db = tmp_path / "inst.db"
    reg = InstallationRegistry(db_path=db)
    rec = InstallationRecord(
        installation_id=1, org_id="acme", account_login="acme"
    )
    reg.upsert(rec)
    updated = reg.update_org_settings(
        "acme",
        alert_email="ops@acme.test",
        pagerduty_routing_key="pd-abc",
        auto_heal_enabled=True,
        installed_by="justin",
    )
    assert updated is not None
    assert updated.alert_email == "ops@acme.test"
    assert updated.pagerduty_routing_key == "pd-abc"
    assert updated.auto_heal_enabled is True
    assert updated.installed_by == "justin"
    # partial update preserves others
    again = reg.update_org_settings("acme", alert_email="new@acme.test")
    assert again is not None
    assert again.alert_email == "new@acme.test"
    assert again.pagerduty_routing_key == "pd-abc"
    reg.close()
    # reopen — migrated columns persist
    reg2 = InstallationRegistry(db_path=db)
    rec2 = reg2.get_by_org("acme")
    assert rec2 is not None and rec2.auto_heal_enabled is True
    reg2.close()


class _FakeEmailNotifier:
    def __init__(self) -> None:
        self.digests: list[tuple[str, str, str]] = []

    def send_digest(self, org_id: str, subject: str, body: str) -> bool:
        self.digests.append((org_id, subject, body))
        return True


@contextmanager
def _running_server(jobs_token: str = "jt-secret") -> Iterator[tuple[SelfHealHTTPServer, str]]:
    server = create_server(
        host="127.0.0.1", port=0, config=ServerConfig(), model_registry={}
    )
    server.jobs_token = jobs_token
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)


def _post(
    url: str,
    body: dict[str, Any] | None,
    token: str | None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Content-Type": "application/json", **(headers or {})}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode()
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"error": raw[:200]}
        return exc.code, payload


def _seed_events(server: SelfHealHTTPServer, org: str = "acme") -> None:
    server.installation_registry.upsert(
        InstallationRecord(installation_id=9, org_id=org, account_login=org)
    )
    server.drift_ledger.record_event(
        org_id=org,
        model_name="Order",
        fingerprint="fp1",
        has_drift=True,
        issue_count=1,
        issue_kinds=("type_mismatch",),
        pr_url="https://github.com/x/y/pull/1",
    )


def test_digest_route_auth_and_summary() -> None:
    with _running_server() as (server, base):
        _seed_events(server)
        fake_email = _FakeEmailNotifier()
        server.email_notifier = fake_email
        status, payload = _post(f"{base}/jobs/digest", {}, "wrong")
        assert status == 401
        status, payload = _post(f"{base}/jobs/digest", {}, "jt-secret")
        assert status == 200
        org = payload["orgs"]["acme"]
        assert org["drift_events"] == 1
        assert org["prs_opened"] == 1
        assert org["top_models"] == {"Order": 1}
        assert payload["emailed"] == ["acme"]
        assert len(fake_email.digests) == 1
        assert "Order" in fake_email.digests[0][2]


def test_digest_idempotency_key() -> None:
    with _running_server() as (server, base):
        _seed_events(server)
        headers = {"Idempotency-Key": "digest-abc"}
        status, p1 = _post(f"{base}/jobs/digest", {"days": 7}, "jt-secret", headers)
        assert status == 200
        status, p2 = _post(f"{base}/jobs/digest", {"days": 7}, "jt-secret", headers)
        assert status == 200
        assert p2.get("deduplicated") is True


def test_digest_not_configured() -> None:
    with _running_server(jobs_token="") as (_, base):
        status, _ = _post(f"{base}/jobs/digest", {}, "x")
        assert status == 503
