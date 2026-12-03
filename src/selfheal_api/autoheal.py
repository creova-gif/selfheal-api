"""Hosted auto-heal: drift webhook -> queued job -> sandboxed pipeline -> PR.

EXP-12/T13. ``AutoHealJob`` carries a *reference* (org/repo/model/payload),
never a live model class — classes cannot cross the sandbox process
boundary. ``HostedAutoHealRunner`` resolves the repo binding, fetches
``model_source`` via the contents API, runs the tenant-code portion in
:mod:`selfheal_api.sandbox`, then keeps quota checks, the
installation-token PR write, ledger and notify in the parent process.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections import OrderedDict
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from selfheal_api.billing import BillingStore
from selfheal_api.github_app import (
    GitHubAPIError,
    GitHubAppClient,
    InstallationRecord,
    InstallationRegistry,
)
from selfheal_api.knowledge import (
    FailureDomain,
    FailureSignature,
    SignatureLibrary,
)
from selfheal_api.ledger import DriftLedger
from selfheal_api.notifier import AlertNotifier, DriftAlert
from selfheal_api.sandbox import SandboxError, run_isolated
from selfheal_api.server_hosted import HostedStateStore

logger = logging.getLogger(__name__)

# EXP-18: breaking-change drift kinds require explicit per-org authorization
# (``auto_heal_allowed_kinds``) before an auto-heal PR may be opened.
HIGH_IMPACT_KINDS = frozenset(
    {"type_mismatch", "invalid_json", "missing_field", "nullability_drift"}
)


class AutoHealJob(BaseModel):
    """Queued auto-heal work item. References repo+model, not live classes."""

    model_config = ConfigDict(frozen=True)

    org_id: str
    repo: str
    model_name: str
    drifted_payload: dict[str, Any]
    canonical_payload: dict[str, Any] | None = None


class AutoHealOutcome(BaseModel):
    """Structured result of one auto-heal job."""

    model_config = ConfigDict(frozen=True)

    status: str
    fingerprint: str = ""
    pr_url: str | None = None
    detail: str = ""
    issue_kinds: tuple[str, ...] = ()


class AutoHealGitHubAuth(Protocol):
    """Subset of :class:`GitHubAppAuth` the runner needs."""

    def get_file(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        path: str,
        ref: str,
    ) -> tuple[bytes, str] | None: ...

    def client_for_installation(self, installation_id: int) -> GitHubAppClient: ...

    def get_branch_sha(
        self, installation_id: int, owner: str, repo: str, branch: str
    ) -> str: ...

    def get_commit(
        self, installation_id: int, owner: str, repo: str, commit_sha: str
    ) -> dict[str, Any]: ...

    def create_blob(
        self, installation_id: int, owner: str, repo: str, content: bytes
    ) -> str: ...

    def create_tree(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        base_tree_sha: str,
        entries: list[dict[str, Any]],
    ) -> str: ...

    def create_commit(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        message: str,
        tree_sha: str,
        parent_shas: list[str],
    ) -> str: ...

    def create_ref(
        self, installation_id: int, owner: str, repo: str, ref: str, sha: str
    ) -> None: ...

    def update_ref(
        self,
        installation_id: int,
        owner: str,
        repo: str,
        ref: str,
        sha: str,
        force: bool = False,
    ) -> None: ...


def _split_owner_repo(repo: str, record: InstallationRecord) -> tuple[str, str]:
    if "/" in repo:
        owner, repo_name = repo.split("/", 1)
        return owner, repo_name
    owner = record.account_login or record.org_id
    return owner, repo


def _signature_context(sig: FailureSignature) -> str:
    """Human-readable history line for a recurring failure signature."""
    decided = sig.pr_opened + sig.escalated
    rate = (
        f"{sig.remediation_rate * 100:.0f}%"
        if sig.remediation_rate is not None
        else "n/a"
    )
    return (
        f"Prior signature `{sig.signature_id[:12]}`: {sig.occurrences} "
        f"occurrence(s) across {sig.org_count} org(s); "
        f"{decided} decided outcome(s), remediation rate {rate}"
    )


def _format_pr_body(
    job: AutoHealJob,
    fingerprint: str,
    issue_kinds: list[str],
    result: dict[str, Any],
    signature_context: str = "",
) -> str:
    kinds = ", ".join(issue_kinds) or "none"
    return (
        "## Automated Schema Drift Remediation\n\n"
        f"- **Org:** `{job.org_id}`\n"
        f"- **Repo:** `{job.repo}`\n"
        f"- **Model:** `{job.model_name}`\n"
        f"- **Fingerprint:** `{fingerprint}`\n"
        f"- **Issues ({len(issue_kinds)}):** `{kinds}`\n\n"
        "### Patched Pydantic Model\n\n"
        f"```python\n{str(result.get('patched_source') or '').rstrip()}\n```\n\n"
        "### Zod Preprocessor\n\n"
        f"```typescript\n{str(result.get('zod_adapter') or '').rstrip()}\n```\n\n"
        "### OpenAPI 3.1.0 Patch\n\n"
        f"```yaml\n{str(result.get('openapi_yaml') or '').rstrip()}\n```\n"
        + (
            f"\n### Failure Intelligence\n\n{signature_context}\n"
            if signature_context
            else ""
        )
    )


class HostedAutoHealRunner:
    """Parent-process orchestrator for hosted auto-heal jobs."""

    def __init__(
        self,
        *,
        billing_store: BillingStore,
        installation_registry: InstallationRegistry,
        hosted_store: HostedStateStore,
        drift_ledger: DriftLedger,
        github_auth: AutoHealGitHubAuth,
        notifier: AlertNotifier | None = None,
        sandbox_timeout_seconds: float | None = None,
        signature_library: SignatureLibrary | None = None,
    ) -> None:
        self.billing_store = billing_store
        self.installation_registry = installation_registry
        self.hosted_store = hosted_store
        self.drift_ledger = drift_ledger
        self.github_auth = github_auth
        self.notifier = notifier
        self.sandbox_timeout_seconds = sandbox_timeout_seconds
        self.signature_library = signature_library
        self._lock = threading.Lock()
        self._in_flight: set[tuple[str, str, str]] = set()
        self._completed_prs: dict[tuple[str, str, str], str] = {}

    def _escalate(
        self,
        job: AutoHealJob,
        fingerprint: str,
        issue_kinds: list[str],
        model_source: str,
        model_path: str,
        detail: str,
    ) -> None:
        """EXP-18: record + notify a held remediation; never opens a PR."""
        issue_count = len(issue_kinds)
        self.drift_ledger.record_event(
            org_id=job.org_id,
            model_name=job.model_name,
            fingerprint=fingerprint,
            has_drift=True,
            issue_count=issue_count,
            issue_kinds=tuple(issue_kinds),
        )
        self.hosted_store.record_repair_run(
            org_id=job.org_id,
            repo=job.repo,
            model_name=job.model_name,
            model_path=model_path,
            fingerprint=fingerprint,
            original_source=model_source,
            status="escalated",
        )
        if self.notifier is not None:
            self.notifier.notify(
                DriftAlert(
                    org_id=job.org_id,
                    model_name=job.model_name,
                    fingerprint=fingerprint,
                    issue_count=issue_count,
                    issue_kinds=tuple(issue_kinds),
                )
            )
        logger.info(
            "autoheal escalated org=%s model=%s fingerprint=%s: %s",
            job.org_id,
            job.model_name,
            fingerprint[:12],
            detail,
        )

    def _quota_reject(
        self, org_id: str, model_name: str, in_flight_count: int = 0
    ) -> AutoHealOutcome | None:
        limits = self.billing_store.get_limits(org_id)
        summary = self.drift_ledger.get_org_summary(org_id)
        distinct_models = set(summary.top_models.keys())
        if (
            model_name not in distinct_models
            and len(distinct_models) >= limits.max_models
        ) or (summary.prs_opened + in_flight_count) >= limits.max_models:
            return AutoHealOutcome(
                status="rejected_quota",
                detail=(
                    f"Quota exceeded for org {org_id!r}: "
                    f"{len(distinct_models)}/{limits.max_models} models"
                ),
            )
        return None

    def _push_remediation_branch(
        self,
        binding: dict[str, Any],
        owner: str,
        repo_name: str,
        model_path: str,
        patched_source: str,
        branch: str,
        commit_message: str,
    ) -> None:
        """Push ``patched_source`` to ``refs/heads/<branch>`` via git-data API."""
        installation_id = int(binding["installation_id"])
        base_branch = str(binding["base_branch"])
        base_sha = self.github_auth.get_branch_sha(
            installation_id, owner, repo_name, base_branch
        )
        commit = self.github_auth.get_commit(
            installation_id, owner, repo_name, base_sha
        )
        tree_obj = commit.get("tree") if isinstance(commit, dict) else None
        base_tree_sha = (
            str(tree_obj.get("sha"))
            if isinstance(tree_obj, dict) and tree_obj.get("sha")
            else ""
        )
        if not base_tree_sha:
            raise GitHubAPIError("base commit missing tree.sha")
        blob_sha = self.github_auth.create_blob(
            installation_id, owner, repo_name, patched_source.encode("utf-8")
        )
        tree_sha = self.github_auth.create_tree(
            installation_id,
            owner,
            repo_name,
            base_tree_sha,
            [
                {
                    "path": model_path,
                    "mode": "100644",
                    "type": "blob",
                    "sha": blob_sha,
                }
            ],
        )
        commit_sha = self.github_auth.create_commit(
            installation_id,
            owner,
            repo_name,
            commit_message,
            tree_sha,
            [base_sha],
        )
        try:
            self.github_auth.create_ref(
                installation_id, owner, repo_name, branch, commit_sha
            )
        except GitHubAPIError as exc:
            if exc.status_code != 422:
                raise
            # Branch already exists (retry of the same fingerprint) —
            # force-update it to the freshly built commit.
            self.github_auth.update_ref(
                installation_id, owner, repo_name, branch, commit_sha, force=True
            )

    def run(self, job: AutoHealJob) -> AutoHealOutcome:
        """Execute one auto-heal job and record its signature outcome."""
        outcome = self._execute(job)
        self._record_signature(job, outcome)
        return outcome

    def _record_signature(
        self, job: AutoHealJob, outcome: AutoHealOutcome
    ) -> None:
        """Feed the failure-signature library; never breaks the job path."""
        library = self.signature_library
        if library is None or not outcome.fingerprint:
            return
        try:
            library.record_outcome(
                domain=FailureDomain.SCHEMA_DRIFT,
                kind="",
                surface=job.model_name,
                org_id=job.org_id,
                outcome=outcome.status,
                repo=job.repo,
                model_name=job.model_name,
                fingerprint=outcome.fingerprint,
                detail=outcome.detail,
                issue_kinds=outcome.issue_kinds,
            )
        except Exception:
            logger.exception(
                "signature record failed org=%s model=%s",
                job.org_id,
                job.model_name,
            )

    def _execute(self, job: AutoHealJob) -> AutoHealOutcome:
        """Execute one auto-heal job end to end."""
        record = self.installation_registry.get_by_org(job.org_id)
        if record is None:
            return AutoHealOutcome(
                status="rejected_installation",
                detail=f"No GitHub App installation for org {job.org_id!r}",
            )
        if record.suspended:
            return AutoHealOutcome(
                status="rejected_installation",
                detail=f"Installation suspended for org {job.org_id!r}",
            )
        # Kill switch: clearing auto_heal_enabled blocks new runs; jobs
        # already inside the sandbox run to completion.
        if not record.auto_heal_enabled:
            return AutoHealOutcome(
                status="disabled",
                detail=f"Auto-heal disabled for org {job.org_id!r}",
            )
        if job.repo not in record.repositories:
            return AutoHealOutcome(
                status="rejected_installation",
                detail=f"Repository {job.repo!r} not enabled for org {job.org_id!r}",
            )

        binding = self.hosted_store.get_repo_binding(job.org_id, job.repo)
        if binding is None:
            return AutoHealOutcome(
                status="no_binding",
                detail=f"No repo binding for {job.org_id!r}/{job.repo!r}",
            )
        model_path = binding["models_map"].get(job.model_name)
        if not isinstance(model_path, str) or not model_path:
            return AutoHealOutcome(
                status="unbound_model",
                detail=(
                    f"Model {job.model_name!r} has no path mapping in the "
                    f"{job.repo!r} binding"
                ),
            )

        quota = self._quota_reject(job.org_id, job.model_name)
        if quota is not None:
            return quota

        owner, repo_name = _split_owner_repo(job.repo, record)
        try:
            fetched = self.github_auth.get_file(
                binding["installation_id"],
                owner,
                repo_name,
                model_path,
                binding["base_branch"],
            )
        except Exception as exc:  # noqa: BLE001 - surface as job failure
            logger.warning(
                "autoheal source fetch failed org=%s repo=%s path=%s: %s",
                job.org_id,
                job.repo,
                model_path,
                exc,
            )
            return AutoHealOutcome(
                status="source_fetch_failed",
                detail=str(exc)[:300],
            )
        if fetched is None:
            return AutoHealOutcome(
                status="source_missing",
                detail=f"{model_path} not found at {binding['base_branch']}",
            )
        try:
            model_source = fetched[0].decode("utf-8")
        except UnicodeDecodeError:
            return AutoHealOutcome(
                status="source_invalid",
                detail=f"{model_path} is not valid UTF-8",
            )

        try:
            result = run_isolated(
                {
                    "model_name": job.model_name,
                    "model_source": model_source,
                    "drifted_payload": job.drifted_payload,
                    "canonical_payload": job.canonical_payload,
                },
                timeout_seconds=self.sandbox_timeout_seconds,
            )
        except SandboxError as exc:
            logger.warning(
                "autoheal sandbox failed org=%s model=%s: %s",
                job.org_id,
                job.model_name,
                exc,
            )
            return AutoHealOutcome(status="sandbox_error", detail=str(exc)[:300])

        if not result.get("ok"):
            return AutoHealOutcome(
                status="sandbox_error",
                detail=str(result.get("error") or "sandbox returned ok=false")[:300],
            )

        fingerprint = str(result.get("fingerprint") or "")
        issue_kinds = [str(k) for k in result.get("issue_kinds") or []]
        has_drift = bool(result.get("has_drift"))

        # Failure-intelligence lookup: prior outcomes for this exact
        # (domain, kind-set, surface) signature shape recurring failures
        # and feeds the repeat-failure brake + PR/escalation context.
        prior_signature: FailureSignature | None = None
        signature_context = ""
        if has_drift and self.signature_library is not None:
            try:
                prior_signature = self.signature_library.find(
                    str(FailureDomain.SCHEMA_DRIFT),
                    SignatureLibrary.kind_key(issue_kinds),
                    job.model_name,
                )
            except Exception:  # noqa: BLE001 - history must never break runs
                logger.exception(
                    "signature history lookup failed org=%s model=%s",
                    job.org_id,
                    job.model_name,
                )
            if prior_signature is not None:
                signature_context = _signature_context(prior_signature)

        if not has_drift:
            self.drift_ledger.record_event(
                org_id=job.org_id,
                model_name=job.model_name,
                fingerprint=fingerprint,
                has_drift=False,
                issue_count=0,
                issue_kinds=(),
            )
            return AutoHealOutcome(
                status="no_drift",
                fingerprint=fingerprint,
                detail=f"No schema drift for {job.model_name}",
                issue_kinds=tuple(issue_kinds),
            )

        # EXP-18 gate 1: high-impact drift kinds need explicit org authorization.
        unauthorized = (set(issue_kinds) & HIGH_IMPACT_KINDS) - set(
            record.auto_heal_allowed_kinds
        )
        if unauthorized:
            detail = (
                "high-impact drift kinds require authorization: "
                + ", ".join(sorted(unauthorized))
            )
            if signature_context:
                detail += f" ({signature_context})"
            self._escalate(
                job, fingerprint, issue_kinds, model_source, model_path, detail
            )
            return AutoHealOutcome(
                status="escalated",
                fingerprint=fingerprint,
                detail=detail,
                issue_kinds=tuple(issue_kinds),
            )

        dedup_key = (job.org_id, job.model_name, fingerprint)
        with self._lock:
            if dedup_key in self._completed_prs:
                return AutoHealOutcome(
                    status="deduplicated",
                    fingerprint=fingerprint,
                    pr_url=self._completed_prs[dedup_key] or None,
                    detail="Remediation PR already opened",
                    issue_kinds=tuple(issue_kinds),
                )
            if dedup_key in self._in_flight:
                return AutoHealOutcome(
                    status="deduplicated",
                    fingerprint=fingerprint,
                    detail="Remediation already in flight",
                    issue_kinds=tuple(issue_kinds),
                )
            in_flight_for_org = sum(
                1 for key in self._in_flight if key[0] == job.org_id
            )
            quota = self._quota_reject(job.org_id, job.model_name, in_flight_for_org)
            if quota is not None:
                return quota
            self._in_flight.add(dedup_key)

        try:
            # EXP-18 gate 2: below confidence (unverified or no-op patch)
            # escalates to a human — notify + hold, no PR.
            patched_source = str(result.get("patched_source") or "")
            if (
                not result.get("verify_passed")
                or not result.get("patch_applied")
                or not patched_source
            ):
                detail = str(
                    result.get("verify_error")
                    or (
                        "patch produced no source"
                        if not patched_source
                        else "patch did not modify the model"
                    )
                )[:300]
                if signature_context:
                    detail += f" ({signature_context})"
                self._escalate(
                    job,
                    fingerprint,
                    issue_kinds,
                    model_source,
                    model_path,
                    detail,
                )
                return AutoHealOutcome(
                    status="escalated",
                    fingerprint=fingerprint,
                    detail=detail,
                    issue_kinds=tuple(issue_kinds),
                )

            # Repeat-failure brake: signatures with enough decided
            # outcomes and a poor remediation rate escalate to a human
            # instead of burning another auto-patch cycle.
            if (
                prior_signature is not None
                and prior_signature.pr_opened + prior_signature.escalated >= 3
                and prior_signature.remediation_rate is not None
                and prior_signature.remediation_rate < 0.5
            ):
                detail = (
                    "signature historically unreliable — "
                    + signature_context
                )[:300]
                self._escalate(
                    job,
                    fingerprint,
                    issue_kinds,
                    model_source,
                    model_path,
                    detail,
                )
                return AutoHealOutcome(
                    status="escalated",
                    fingerprint=fingerprint,
                    detail=detail,
                    issue_kinds=tuple(issue_kinds),
                )

            pr_title = (
                f"fix(selfheal): remediate schema drift for {job.model_name}"
            )
            pr_head = f"selfheal/{job.model_name.lower()}-{fingerprint[:12]}"
            pr_body = _format_pr_body(
                job, fingerprint, issue_kinds, result, signature_context
            )
            try:
                self._push_remediation_branch(
                    binding, owner, repo_name, model_path, patched_source,
                    pr_head, pr_title,
                )
                client = self.github_auth.client_for_installation(
                    binding["installation_id"]
                )
                pr_payload = client.open_pull_request(
                    owner=owner,
                    repo=repo_name,
                    title=pr_title,
                    head=pr_head,
                    base=binding["base_branch"],
                    body=pr_body,
                    draft=True,
                )
            except Exception as exc:  # noqa: BLE001 - report provider failure
                logger.warning(
                    "autoheal github push/pr failed org=%s repo=%s model=%s: %s",
                    job.org_id,
                    job.repo,
                    job.model_name,
                    exc,
                )
                return AutoHealOutcome(
                    status="github_error",
                    fingerprint=fingerprint,
                    detail=str(exc)[:300],
                    issue_kinds=tuple(issue_kinds),
                )
            raw_url = pr_payload.get("html_url")
            pr_url = (
                str(raw_url) if isinstance(raw_url, str) and raw_url else None
            )

            self.drift_ledger.record_event(
                org_id=job.org_id,
                model_name=job.model_name,
                fingerprint=fingerprint,
                has_drift=True,
                issue_count=int(result.get("issue_count") or len(issue_kinds)),
                issue_kinds=tuple(issue_kinds),
                pr_url=pr_url,
            )
            with self._lock:
                self._completed_prs[dedup_key] = pr_url or ""
            self.hosted_store.record_repair_run(
                org_id=job.org_id,
                repo=job.repo,
                model_name=job.model_name,
                model_path=model_path,
                fingerprint=fingerprint,
                original_source=model_source,
                status="pr_opened",
                pr_url=pr_url,
            )

            if self.notifier is not None:
                self.notifier.notify(
                    DriftAlert(
                        org_id=job.org_id,
                        model_name=job.model_name,
                        fingerprint=fingerprint,
                        issue_count=int(result.get("issue_count") or len(issue_kinds)),
                        issue_kinds=tuple(issue_kinds),
                        pr_url=pr_url,
                    )
                )

            return AutoHealOutcome(
                status="pr_opened",
                fingerprint=fingerprint,
                pr_url=pr_url,
                detail=f"Opened remediation PR for {job.model_name}",
                issue_kinds=tuple(issue_kinds),
            )
        finally:
            with self._lock:
                self._in_flight.discard(dedup_key)


class _StopSentinel:
    pass


_STOP_SENTINEL = _StopSentinel()


class AutoHealWorker:
    """Bounded, deduplicating background worker for auto-heal jobs."""

    _HANDLED_STATUSES = {
        "pr_opened",
        "no_drift",
        "deduplicated",
        "disabled",
        "no_binding",
        "unbound_model",
        "source_missing",
        "source_invalid",
        "source_fetch_failed",
        "sandbox_error",
        "escalated",
        "failed_verification",
        "rejected_installation",
        "rejected_quota",
        "github_error",
    }

    def __init__(
        self,
        runner: HostedAutoHealRunner,
        *,
        max_queue_size: int = 64,
        max_seen_jobs: int = 1024,
    ) -> None:
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be at least 1")
        self._runner = runner
        self._max_seen = max_seen_jobs
        self._queue: queue.Queue[AutoHealJob | _StopSentinel] = queue.Queue(
            maxsize=max_queue_size
        )
        self._seen: OrderedDict[tuple[str, str, str], None] = OrderedDict()
        self._in_flight: set[tuple[str, str, str]] = set()
        self._lock = threading.Lock()
        self._drained_cond = threading.Condition(self._lock)
        self._thread: threading.Thread | None = None
        self._stop_requested = False
        self._pending = 0
        self._enqueued = 0
        self._processed = 0
        self._succeeded = 0
        self._failed = 0
        self._dropped_full = 0
        self._deduplicated = 0

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_requested = False
            self._thread = threading.Thread(
                target=self._run_loop,
                name="selfheal-autoheal-worker",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._stop_requested = True
            thread = self._thread
        if thread is None or not thread.is_alive():
            with self._lock:
                self._thread = None
            return
        try:
            self._queue.put_nowait(_STOP_SENTINEL)
        except queue.Full:
            logger.debug("autoheal stop sentinel dropped; queue full")
        thread.join(timeout=timeout)
        with self._lock:
            if not thread.is_alive():
                self._thread = None

    def enqueue(self, job: AutoHealJob) -> bool:
        """Enqueue non-blockingly; dedup on (org, repo, model)."""
        dedup_id = (job.org_id, job.repo, job.model_name)
        with self._lock:
            if dedup_id in self._in_flight or dedup_id in self._seen:
                self._deduplicated += 1
                if dedup_id in self._seen:
                    self._seen.move_to_end(dedup_id)
                return False
            try:
                self._queue.put_nowait(job)
            except queue.Full:
                self._dropped_full += 1
                return False
            self._in_flight.add(dedup_id)
            self._enqueued += 1
            self._pending += 1
            return True

    def maybe_enqueue(
        self,
        org_id: str,
        model_name: str,
        drifted_payload: dict[str, Any],
        canonical_payload: dict[str, Any] | None = None,
    ) -> bool:
        """Enqueue auto-heal for every bound repo covering ``model_name``.

        Returns True when at least one job was accepted. Kill-switch and
        binding checks happen here so disabled orgs never queue work.
        """
        record = self._runner.installation_registry.get_by_org(org_id)
        if (
            record is None
            or record.suspended
            or not record.auto_heal_enabled
        ):
            return False
        accepted = False
        for binding in self._runner.hosted_store.list_repo_bindings(org_id):
            models_map = binding.get("models_map") or {}
            if model_name not in models_map:
                continue
            job = AutoHealJob(
                org_id=org_id,
                repo=str(binding["repo"]),
                model_name=model_name,
                drifted_payload=drifted_payload,
                canonical_payload=canonical_payload,
            )
            accepted = self.enqueue(job) or accepted
        return accepted

    def wait_until_drained(self, timeout: float = 10.0) -> bool:
        with self._drained_cond:
            return self._drained_cond.wait_for(
                lambda: self._pending == 0, timeout=timeout
            )

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "enqueued": self._enqueued,
                "processed": self._processed,
                "succeeded": self._succeeded,
                "failed": self._failed,
                "dropped_full": self._dropped_full,
                "deduplicated": self._deduplicated,
                "pending": self._pending,
            }

    def _run_loop(self) -> None:
        while True:
            with self._lock:
                if self._stop_requested:
                    break
            try:
                item = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if isinstance(item, _StopSentinel):
                self._queue.task_done()
                break

            dedup_id = (item.org_id, item.repo, item.model_name)
            handled = False
            try:
                outcome = self._runner.run(item)
                handled = outcome.status in self._HANDLED_STATUSES
                if outcome.status not in self._HANDLED_STATUSES:
                    logger.warning(
                        "autoheal unexpected status %s org=%s model=%s: %s",
                        outcome.status,
                        item.org_id,
                        item.model_name,
                        outcome.detail,
                    )
            except Exception:
                logger.exception(
                    "autoheal job crashed org=%s repo=%s model=%s",
                    item.org_id,
                    item.repo,
                    item.model_name,
                )
            finally:
                with self._drained_cond:
                    self._in_flight.discard(dedup_id)
                    if handled and self._max_seen > 0:
                        self._seen[dedup_id] = None
                        self._seen.move_to_end(dedup_id)
                        while len(self._seen) > self._max_seen:
                            self._seen.popitem(last=False)
                    self._processed += 1
                    if handled:
                        self._succeeded += 1
                    else:
                        self._failed += 1
                    self._pending -= 1
                    if self._pending == 0:
                        self._drained_cond.notify_all()
                self._queue.task_done()
