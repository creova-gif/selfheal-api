from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from selfheal_api.autoheal import (
    AutoHealJob,
    AutoHealWorker,
    HostedAutoHealRunner,
)
from selfheal_api.billing import BillingStore
from selfheal_api.github_app import (
    GitHubAPIError,
    InstallationRecord,
    InstallationRegistry,
    MockGitHubAppClient,
)
from selfheal_api.knowledge import FailureDomain, SignatureLibrary
from selfheal_api.ledger import DriftLedger
from selfheal_api.notifier import MockAlertNotifier
from selfheal_api.sandbox import SandboxError, run_isolated, scrubbed_env
from selfheal_api.server import SelfHealHTTPServer, ServerConfig, create_server
from selfheal_api.server_hosted import HostedStateStore

MODEL_SOURCE = '''
from pydantic import BaseModel
from typing import Optional

class OrderEvent(BaseModel):
    order_id: str
    amount: float
    currency: str = "USD"
    note: Optional[str] = None
'''

DRIFTED_PAYLOAD = {
    "order_id": "o-1",
    "amount": "9.99",
    "currency": "USD",
    "note": "hello",
}
CLEAN_PAYLOAD = {
    "order_id": "o-0",
    "amount": 1.5,
    "currency": "EUR",
}


class _FakeGitHubAuth:
    """In-memory stand-in for GitHubAppAuth (contents + PR client)."""

    def __init__(self, files: dict[tuple[str, str, str, str], bytes]) -> None:
        self.files = files
        self.clients: list[MockGitHubAppClient] = []
        self.blobs: list[bytes] = []
        self.refs: list[tuple[str, str]] = []
        self.updated_refs: list[tuple[str, str, bool]] = []

    def get_file(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        path: str,
        ref: str,
    ) -> tuple[bytes, str] | None:
        found = self.files.get((owner, repo, path, ref))
        return (found, "deadbeef") if found is not None else None

    def client_for_installation(self, installation_id: int) -> MockGitHubAppClient:
        client = MockGitHubAppClient()
        self.clients.append(client)
        return client

    # --- git-data surface used by /jobs/revert ---

    def get_branch_sha(
        self, installation_id: int, owner: str, repo: str, branch: str
    ) -> str:
        return "basecommitsha"

    def get_commit(
        self, installation_id: int, owner: str, repo: str, commit_sha: str
    ) -> dict[str, Any]:
        return {"sha": commit_sha, "tree": {"sha": "basetreesha"}}

    def create_blob(
        self, installation_id: int, owner: str, repo: str, content: bytes
    ) -> str:
        self.blobs.append(content)
        return "blobsha"

    def create_tree(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        base_tree_sha: str,
        entries: list[dict[str, Any]],
    ) -> str:
        return "treesha"

    def create_commit(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        message: str,
        tree_sha: str,
        parent_shas: list[str],
    ) -> str:
        return "newcommitsha"

    def create_ref(self, installation_id: int, owner: str, repo: str, ref: str, sha: str) -> None:
        self.refs.append((ref, sha))
        return None

    def update_ref(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        ref: str,
        sha: str,
        force: bool = False,
    ) -> None:
        self.updated_refs.append((ref, sha, force))
        return None


def _stores() -> dict[str, Any]:
    billing = BillingStore(db_path=":memory:")
    installations = InstallationRegistry(db_path=":memory:")
    hosted = HostedStateStore(db_path=":memory:")
    ledger = DriftLedger(db_path=":memory:")
    installations.upsert(
        InstallationRecord(
            installation_id=4242,
            org_id="acme",
            account_login="acme",
            repositories=("acme/widgets",),
        )
    )
    installations.update_org_settings(
        "acme", auto_heal_enabled=True, auto_heal_allowed_kinds=["type_mismatch"]
    )
    hosted.upsert_repo_binding(
        org_id="acme",
        installation_id=4242,
        repo="acme/widgets",
        base_branch="main",
        models_map={"OrderEvent": "models/order.py"},
    )
    return {
        "billing": billing,
        "installations": installations,
        "hosted": hosted,
        "ledger": ledger,
    }


def _runner(
    stores: dict[str, Any],
    auth: _FakeGitHubAuth,
    notifier: MockAlertNotifier | None = None,
    signature_library: Any | None = None,
) -> HostedAutoHealRunner:
    return HostedAutoHealRunner(
        billing_store=stores["billing"],
        installation_registry=stores["installations"],
        hosted_store=stores["hosted"],
        drift_ledger=stores["ledger"],
        github_auth=auth,
        notifier=notifier,
        signature_library=signature_library,
    )


def _job(**overrides: Any) -> AutoHealJob:
    data: dict[str, Any] = {
        "org_id": "acme",
        "repo": "acme/widgets",
        "model_name": "OrderEvent",
        "drifted_payload": dict(DRIFTED_PAYLOAD),
    }
    data.update(overrides)
    return AutoHealJob(**data)


def _auth_with_model() -> _FakeGitHubAuth:
    return _FakeGitHubAuth(
        {("acme", "widgets", "models/order.py", "main"): MODEL_SOURCE.encode()}
    )


# --- sandbox unit tests -------------------------------------------------


def test_sandbox_drift_roundtrip() -> None:
    result = run_isolated(
        {
            "model_name": "OrderEvent",
            "model_source": MODEL_SOURCE,
            "drifted_payload": dict(DRIFTED_PAYLOAD),
            "canonical_payload": dict(CLEAN_PAYLOAD),
        },
        timeout_seconds=60,
    )
    assert result["ok"] is True
    assert result["has_drift"] is True
    assert result["verify_passed"] is True
    assert result["fingerprint"]
    assert "_selfheal_normalize_drift" in result["patched_source"]
    assert result["zod_adapter"]


def test_sandbox_no_drift() -> None:
    result = run_isolated(
        {
            "model_name": "OrderEvent",
            "model_source": MODEL_SOURCE,
            "drifted_payload": dict(CLEAN_PAYLOAD),
        },
        timeout_seconds=60,
    )
    assert result["ok"] is True
    assert result["has_drift"] is False


def test_sandbox_bad_source_fails_closed() -> None:
    result = run_isolated(
        {
            "model_name": "OrderEvent",
            "model_source": "this is not python !!!",
            "drifted_payload": dict(DRIFTED_PAYLOAD),
        },
        timeout_seconds=60,
    )
    assert result["ok"] is False
    assert result["error"]


def test_sandbox_timeout() -> None:
    with pytest.raises(SandboxError):
        run_isolated(
            {
                "model_name": "OrderEvent",
                "model_source": "import time\ntime.sleep(60)\n"
                "from pydantic import BaseModel\n"
                "class OrderEvent(BaseModel):\n    order_id: str\n",
                "drifted_payload": dict(DRIFTED_PAYLOAD),
            },
            timeout_seconds=2,
        )


def test_scrubbed_env_excludes_control_plane_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SELFHEAL_STATE_SECRET", "super-secret")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_x")
    monkeypatch.setenv("SELFHEAL_GITHUB_APP_PRIVATE_KEY", "pem")
    env = scrubbed_env()
    assert "SELFHEAL_STATE_SECRET" not in env
    assert "STRIPE_SECRET_KEY" not in env
    assert "SELFHEAL_GITHUB_APP_PRIVATE_KEY" not in env
    assert env.get("PATH")
    assert "selfheal_api" not in env.get("PYTHONPATH", "") or "src" in env[
        "PYTHONPATH"
    ]


# --- runner tests --------------------------------------------------------


def test_runner_opens_pr_and_notifies() -> None:
    stores = _stores()
    notifier = MockAlertNotifier()
    auth = _auth_with_model()
    runner = _runner(stores, auth, notifier)

    outcome = runner.run(_job())

    assert outcome.status == "pr_opened"
    assert outcome.pr_url
    assert len(auth.clients) == 1
    prs = auth.clients[0].opened_prs
    assert len(prs) == 1
    assert prs[0]["base"] == "main"
    assert prs[0]["draft"] is True
    assert "OrderEvent" in prs[0]["title"]
    assert "type_mismatch" in prs[0]["body"]
    summary = stores["ledger"].get_org_summary("acme")
    assert summary.prs_opened >= 1
    assert len(notifier.alerts) == 1
    assert notifier.alerts[0].pr_url == outcome.pr_url


def test_runner_pushes_remediation_branch_before_pr() -> None:
    stores = _stores()
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    outcome = runner.run(_job())

    assert outcome.status == "pr_opened"
    assert len(auth.refs) == 1
    ref, sha = auth.refs[0]
    assert sha == "newcommitsha"
    assert len(auth.blobs) == 1
    patched = auth.blobs[0].decode("utf-8")
    assert patched != MODEL_SOURCE
    prs = auth.clients[0].opened_prs
    assert prs[0]["head"] == ref
    assert prs[0]["draft"] is True


def test_runner_github_error_returns_outcome_without_pr() -> None:
    class _FailingAuth(_FakeGitHubAuth):
        def create_blob(
            self, installation_id: int, owner: str, repo: str, content: bytes
        ) -> str:
            raise GitHubAPIError("boom", status_code=500)

    stores = _stores()
    auth = _FailingAuth(
        {("acme", "widgets", "models/order.py", "main"): MODEL_SOURCE.encode()}
    )
    runner = _runner(stores, auth)

    outcome = runner.run(_job())

    assert outcome.status == "github_error"
    assert "boom" in outcome.detail
    assert auth.clients == []


def _seed_signature_history(
    library: SignatureLibrary, outcome: str, count: int, issue_kinds: list[str]
) -> None:
    for _ in range(count):
        library.record_outcome(
            domain=FailureDomain.SCHEMA_DRIFT,
            kind="",
            surface="OrderEvent",
            org_id="acme",
            outcome=outcome,
            issue_kinds=issue_kinds,
        )


def test_runner_records_signature_outcome() -> None:
    stores = _stores()
    library = SignatureLibrary(":memory:")
    try:
        runner = _runner(stores, _auth_with_model(), signature_library=library)
        outcome = runner.run(_job())
        assert outcome.status == "pr_opened"
        sig = library.find(
            str(FailureDomain.SCHEMA_DRIFT),
            SignatureLibrary.kind_key(list(outcome.issue_kinds)),
            "OrderEvent",
        )
        assert sig is not None
        assert sig.occurrences == 1
        assert sig.pr_opened == 1
        assert sig.org_count == 1
        assert sig.remediation_rate == 1.0
    finally:
        library.close()


def test_runner_escalates_when_signature_history_is_bad() -> None:
    # Discover the exact kind set the sandbox will diagnose.
    probe = run_isolated(
        {
            "model_name": "OrderEvent",
            "model_source": MODEL_SOURCE,
            "drifted_payload": dict(DRIFTED_PAYLOAD),
        },
        timeout_seconds=60,
    )
    kinds = [str(k) for k in probe["issue_kinds"]]

    stores = _stores()
    library = SignatureLibrary(":memory:")
    try:
        _seed_signature_history(library, "escalated", 3, kinds)
        auth = _auth_with_model()
        runner = _runner(stores, auth, signature_library=library)
        outcome = runner.run(_job())
        assert outcome.status == "escalated"
        assert "historically unreliable" in outcome.detail
        # brake fires before any GitHub push/PR
        assert auth.clients == []
        sig = library.find(
            str(FailureDomain.SCHEMA_DRIFT),
            SignatureLibrary.kind_key(kinds),
            "OrderEvent",
        )
        assert sig is not None
        assert sig.occurrences == 4  # 3 seeded + this run
        assert sig.escalated == 4
    finally:
        library.close()


def test_runner_pr_body_includes_signature_history() -> None:
    probe = run_isolated(
        {
            "model_name": "OrderEvent",
            "model_source": MODEL_SOURCE,
            "drifted_payload": dict(DRIFTED_PAYLOAD),
        },
        timeout_seconds=60,
    )
    kinds = [str(k) for k in probe["issue_kinds"]]

    stores = _stores()
    library = SignatureLibrary(":memory:")
    try:
        _seed_signature_history(library, "pr_opened", 2, kinds)
        auth = _auth_with_model()
        runner = _runner(stores, auth, signature_library=library)
        outcome = runner.run(_job())
        assert outcome.status == "pr_opened"
        body = auth.clients[0].opened_prs[0]["body"]
        assert "Failure Intelligence" in body
        assert "remediation rate 100%" in body
        assert "occurrence(s) across 1 org(s)" in body
    finally:
        library.close()


def test_runner_history_lookup_failure_never_breaks_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ExplodingLibrary(SignatureLibrary):
        def find(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("db exploded")

    stores = _stores()
    library = _ExplodingLibrary(":memory:")
    try:
        runner = _runner(stores, _auth_with_model(), signature_library=library)
        outcome = runner.run(_job())
        assert outcome.status == "pr_opened"
    finally:
        library.close()


def test_runner_deduplicates_same_fingerprint() -> None:
    stores = _stores()
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    first = runner.run(_job())
    second = runner.run(_job())

    assert first.status == "pr_opened"
    assert second.status == "deduplicated"
    assert len(auth.clients[0].opened_prs) == 1


def test_runner_kill_switch_blocks_new_runs() -> None:
    stores = _stores()
    stores["installations"].update_org_settings("acme", auto_heal_enabled=False)
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    outcome = runner.run(_job())

    assert outcome.status == "disabled"
    assert auth.clients == []


def test_runner_unbound_model() -> None:
    stores = _stores()
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    outcome = runner.run(_job(model_name="UnknownModel"))

    assert outcome.status == "unbound_model"
    assert auth.clients == []


def test_runner_missing_binding() -> None:
    stores = _stores()
    # Simulate missing binding by using an unbound repo.
    stores["installations"].upsert(
        InstallationRecord(
            installation_id=4242,
            org_id="acme",
            account_login="acme",
            repositories=("acme/widgets", "acme/other"),
        )
    )
    stores["installations"].update_org_settings("acme", auto_heal_enabled=True)
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    outcome = runner.run(_job(repo="acme/other"))

    assert outcome.status == "no_binding"


def test_runner_source_missing() -> None:
    stores = _stores()
    auth = _FakeGitHubAuth({})
    runner = _runner(stores, auth)

    outcome = runner.run(_job())

    assert outcome.status == "source_missing"


def test_runner_no_drift_records_event() -> None:
    stores = _stores()
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    outcome = runner.run(_job(drifted_payload=dict(CLEAN_PAYLOAD)))

    assert outcome.status == "no_drift"
    assert auth.clients == []


def test_runner_escalates_high_impact_without_authorization() -> None:
    """EXP-18: type_mismatch is high-impact; no allowed_kinds -> escalate."""
    stores = _stores()
    stores["installations"].update_org_settings(
        "acme", auto_heal_allowed_kinds=[]
    )
    notifier = MockAlertNotifier()
    auth = _auth_with_model()
    runner = _runner(stores, auth, notifier)

    outcome = runner.run(_job())

    assert outcome.status == "escalated"
    assert "type_mismatch" in outcome.detail
    assert auth.clients == []
    assert len(notifier.alerts) == 1
    assert notifier.alerts[0].pr_url is None
    # Provenance row recorded for audit/revert lookups.
    run = stores["hosted"].latest_pr_opened_run("acme", "acme/widgets", "OrderEvent")
    assert run is None  # escalated runs are not pr_opened


def test_runner_escalates_when_patch_is_noop() -> None:
    """EXP-18: drift that produces no model change escalates, no PR."""
    stores = _stores()
    auth = _auth_with_model()
    runner = _runner(stores, auth)

    outcome = runner.run(
        _job(
            drifted_payload={
                "order_id": "o-1",
                "amount": 9.99,
                "currency": "USD",
                "note": "hi",
                "surprise": 1,
            }
        )
    )

    assert outcome.status == "escalated"
    assert auth.clients == []


# --- worker tests ---------------------------------------------------------


def test_worker_maybe_enqueue_and_process() -> None:
    stores = _stores()
    auth = _auth_with_model()
    runner = _runner(stores, auth)
    worker = AutoHealWorker(runner)
    worker.start()
    try:
        assert worker.maybe_enqueue("acme", "OrderEvent", dict(DRIFTED_PAYLOAD))
        assert worker.wait_until_drained(timeout=30)
        stats = worker.stats()
        assert stats["processed"] == 1
        assert stats["succeeded"] == 1
        assert len(auth.clients[0].opened_prs) == 1
    finally:
        worker.stop()


def test_worker_maybe_enqueue_respects_kill_switch() -> None:
    stores = _stores()
    stores["installations"].update_org_settings("acme", auto_heal_enabled=False)
    runner = _runner(stores, _auth_with_model())
    worker = AutoHealWorker(runner)

    assert not worker.maybe_enqueue("acme", "OrderEvent", dict(DRIFTED_PAYLOAD))


def test_worker_maybe_enqueue_ignores_unbound_model() -> None:
    stores = _stores()
    runner = _runner(stores, _auth_with_model())
    worker = AutoHealWorker(runner)

    assert not worker.maybe_enqueue("acme", "Nope", dict(DRIFTED_PAYLOAD))


# --- HTTP surface tests ---------------------------------------------------


@contextmanager
def _running_server(
    config: ServerConfig | None = None,
) -> Iterator[tuple[SelfHealHTTPServer, str]]:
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
        worker = getattr(server, "auto_heal_worker", None)
        if worker is not None:
            worker.stop()


def _request(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    token: str | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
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


def test_org_settings_patch_toggles_auto_heal() -> None:
    with _running_server() as (server, base):
        server.installation_registry.upsert(
            InstallationRecord(
                installation_id=9,
                org_id="acme",
                account_login="acme",
                repositories=("acme/widgets",),
            )
        )
        _key_id, raw_key = server.hosted_store.issue_api_key("acme")

        status, body = _request(
            "PATCH",
            f"{base}/orgs/acme/settings",
            {"auto_heal_enabled": True, "alert_email": "ops@acme.test"},
            token=raw_key,
        )
        assert status == 200
        assert body["auto_heal_enabled"] is True
        assert body["alert_email"] == "ops@acme.test"

        record = server.installation_registry.get_by_org("acme")
        assert record is not None and record.auto_heal_enabled is True

        status, body = _request(
            "PATCH",
            f"{base}/orgs/acme/settings",
            {"auto_heal_enabled": False},
            token=raw_key,
        )
        assert status == 200
        assert body["auto_heal_enabled"] is False


def test_org_settings_patch_rejects_bad_input() -> None:
    with _running_server() as (server, base):
        server.installation_registry.upsert(
            InstallationRecord(
                installation_id=9,
                org_id="acme",
                account_login="acme",
                repositories=("acme/widgets",),
            )
        )
        _key_id, raw_key = server.hosted_store.issue_api_key("acme")

        status, _ = _request(
            "PATCH",
            f"{base}/orgs/acme/settings",
            {"bogus_field": 1},
            token=raw_key,
        )
        assert status == 400

        status, _ = _request(
            "PATCH",
            f"{base}/orgs/acme/settings",
            {"auto_heal_enabled": "yes"},
            token=raw_key,
        )
        assert status == 400

        # API key for a different org cannot touch acme's settings.
        _key_id2, other_key = server.hosted_store.issue_api_key("other")
        status, _ = _request(
            "PATCH",
            f"{base}/orgs/acme/settings",
            {"auto_heal_enabled": True},
            token=other_key,
        )
        assert status == 403


def test_drift_webhook_enqueues_auto_heal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown-registry model + bound auto-heal org -> 202 queued."""
    monkeypatch.setenv("SELFHEAL_GITHUB_APP_ID", "12345")
    monkeypatch.setenv(
        "SELFHEAL_GITHUB_APP_PRIVATE_KEY",
        _PKCS8_PEM,
    )
    monkeypatch.setenv("SELFHEAL_GITHUB_API_BASE_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("SELFHEAL_GITHUB_API_INSECURE", "1")

    with _running_server() as (server, base):
        assert server.auto_heal_worker is not None
        server.installation_registry.upsert(
            InstallationRecord(
                installation_id=77,
                org_id="acme",
                account_login="acme",
                repositories=("acme/widgets",),
            )
        )
        server.installation_registry.update_org_settings(
            "acme", auto_heal_enabled=True
        )
        server.hosted_store.upsert_repo_binding(
            org_id="acme",
            installation_id=77,
            repo="acme/widgets",
            base_branch="main",
            models_map={"OrderEvent": "models/order.py"},
        )

        status, body = _request(
            "POST",
            f"{base}/webhooks/drift",
            {"model": "OrderEvent", "payload": dict(DRIFTED_PAYLOAD)},
            headers={"X-SelfHeal-Org": "acme"},
        )
        assert status == 202
        assert body["status"] == "queued"
        assert body["auto_heal"] is True

        worker = server.auto_heal_worker
        assert worker is not None
        assert worker.wait_until_drained(timeout=15)
        stats = worker.stats()
        assert stats["processed"] == 1


def test_drift_webhook_unknown_model_without_auto_heal_still_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SELFHEAL_GITHUB_APP_ID", "12345")
    monkeypatch.setenv("SELFHEAL_GITHUB_APP_PRIVATE_KEY", _PKCS8_PEM)
    with _running_server() as (server, base):
        status, _body = _request(
            "POST",
            f"{base}/webhooks/drift",
            {"model": "GhostModel", "payload": {"x": 1}},
            headers={"X-SelfHeal-Org": "acme"},
        )
        assert status == 404


def test_jobs_revert_opens_draft_revert_pr() -> None:
    with _running_server() as (server, base):
        server.jobs_token = "jobs-secret"
        auth = _auth_with_model()
        server.github_app_auth = auth
        server.hosted_store.upsert_repo_binding(
            org_id="acme",
            installation_id=77,
            repo="acme/widgets",
            base_branch="main",
            models_map={"OrderEvent": "models/order.py"},
        )
        server.hosted_store.record_repair_run(
            org_id="acme",
            repo="acme/widgets",
            model_name="OrderEvent",
            model_path="models/order.py",
            fingerprint="abc123",
            original_source=MODEL_SOURCE,
            status="pr_opened",
            pr_url="https://github.com/acme/widgets/pull/1",
        )

        status, body = _request(
            "POST",
            f"{base}/jobs/revert",
            {"org_id": "acme", "repo": "acme/widgets", "model_name": "OrderEvent"},
            token="jobs-secret",
        )
        assert status == 200
        assert body["reverted"] is True
        assert body["pr_url"]
        prs = auth.clients[0].opened_prs
        assert len(prs) == 1
        assert prs[0]["draft"] is True
        assert prs[0]["head"].startswith("selfheal-revert/orderevent-")
        assert "revert" in prs[0]["title"]


def test_jobs_revert_requires_token_and_run() -> None:
    with _running_server() as (server, base):
        server.jobs_token = "jobs-secret"
        status, _ = _request(
            "POST",
            f"{base}/jobs/revert",
            {"org_id": "acme", "repo": "acme/widgets", "model_name": "OrderEvent"},
        )
        assert status == 401

        status, body = _request(
            "POST",
            f"{base}/jobs/revert",
            {"org_id": "acme", "repo": "acme/widgets", "model_name": "OrderEvent"},
            token="jobs-secret",
        )
        assert status == 404
        assert body["reverted"] is False


_PKCS8_PEM = """-----BEGIN PRIVATE KEY-----
MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQCppB2bdpKXWPo1
GAF6qN79o4sZ+/CtS8oCU8Ljuoq3UU4E/1Ax0aH5z77Ei2vWgrvoD00RvKkCmjwq
02PVUmK+2fGKPLnqbwELbJuk1UgFlFNMNNYaHCVQER5dJ5/WglCPf3X6ChXGZQoF
k/hWMcF++ktoOXIB2/TLH6cvxygevMjoBdLQTmVD4g1uQggF8PekaxJuQB7eZ2pv
dOjhSyNmepylbbfL13uZt27QZMPVi+uABAysi++ZpEdo287HYzpjbQ0SsgBtkOT/
qzxT0fO7J1jNN4XkqNh8qHAzLAJrk926S0d+0tFOvSvXry8uiVl1gxeaqCDWkDPc
V1R0iTTPAgMBAAECggEAL6oLH5lLSvcXJj/eeoZkUUPYW66sSyTWV50NT0skmqlf
kIvkDntmVXiHk1XRMO5+uY9DCk7F9hM8AJRwoomJcTJvaXXyjuotkvYrLT84A0lP
tkPKPH/YBA0rSOVPRchLtmYL0ftvbtUI4dRXnHBSe8j70wcA/4C74S69nPEKVsgj
HCPanXguR0nQ3mfEJxx9bQK2Cfbvf7yww+DXVNQ/+CeIzQeSsmTPCeI1BgSut2Z5
CKHaVDIrtdfFtobkXRseBhgp0GcyxSTbbbH0i8NlXdmPjgkLz0Kia1n1MEjgay5K
2Ma0KH5m7wPdd4teY4LrBV+5sTMOq4gaGLJvcuae8QKBgQDd7qumeXJHfhbrxCVN
UITeBSpV2r4GKSkleIb1omTGzt6ghtTsnWiSx1r/h5UofYRcXegY3NafsqCu1bH1
DWqIvWougDc9UQXSmnN1yOacsBVA4/3RExjF4BdnTEpHMP0qwhdUoP+36nw9s32M
kWxKAJAYaFGBTyDNlPDIkRwT5QKBgQDDrosnrW7uCfhI1qy5Ks5Flq/i2qzeMnI6
1e42HwNvPmPjlnVt+s5tYtFz+vYUIJkHSnEbBACb8t27Wstif7ozV3WtYJx5JUd4
WS/ZCW66/BIoRBVlLld3YHmPVdmvmwi6C4F70SNEzZ+LMRyPXEg0y3fAJmZOlKjZ
hOzs9vHCowKBgEDU/S3nonvCGN4M8byxPe9B4Qktmn9gPNXmbL6LDxeIzT5lxQPO
RANE2490Qx2N9UGqaSgCM2x5mTkZ0h+9KJcDhmZJLFnsNmA8oGgTJVM2mS7Yq4gN
JRqBCTUy8yvy4rI/+uLNGYbXqC26Jn4O6WyA15dZuh2lSPblgKWGxoYFAoGAYCV9
2CP+MlWRufBI875VlZmhmDxL3e05dTEyF0OLw3gLSoLd9gjarqJ0OaFgkakmp49r
HZQM3JMrYWgOMLqDecCKYILsvxWTFU31FZXt41ABd+lj/dAUR+KON+A90mvBkPAg
Uf8DbkX+Ez0xRDtaex5SG4aClC+0+xO1+gSn6zMCgYEAhJtXGps2s970QB7+CIws
ljRUz7ixzJdyxqugQeWugJlAkGaO3KNS9HuorVNXtg0yvnSrpdvh5Rbbub07dxUF
p8S5whdRqcP5+892SdjWR0/EbzUdcMRFuQW/ySp5rJKDh31N1YkPMX3jURoo4Tu0
MWGn5aN94ZeD6Znxe16BiHc=
-----END PRIVATE KEY-----
"""
