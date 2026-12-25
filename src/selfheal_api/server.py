from __future__ import annotations

import argparse
import csv
import hmac
import importlib
import importlib.metadata
import io
import json
import logging
import os
import re
import signal
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from selfheal_api import server_hosted
from selfheal_api.autoheal import AutoHealWorker, HostedAutoHealRunner
from selfheal_api.billing import (
    BillingStore,
    StripeAPI,
    handle_stripe_webhook,
)
from selfheal_api.dashboard import DashboardSnapshot, render_dashboard_html
from selfheal_api.github_app import (
    GitHubAppAuth,
    InstallationRegistry,
    handle_github_webhook,
)
from selfheal_api.github_app import (
    verify_webhook_signature as verify_webhook_signature,
)
from selfheal_api.incidents import (
    IncidentWebhookRequest,
    classify_incident,
    incident_fingerprint,
)
from selfheal_api.knowledge import SignatureLibrary, SignatureOutcome
from selfheal_api.ledger import DriftLedger
from selfheal_api.metrics import compute_remediation_metrics
from selfheal_api.notifier import (
    AlertNotifier,
    CompositeAlertNotifier,
    DriftAlert,
    EmailAlertNotifier,
    PagerDutyNotifier,
    SignedWebhookNotifier,
    UrllibSlackNotifier,
)
from selfheal_api.server_hosted import HostedStateStore
from sentinel.detector import detect_drift
from sentinel.guard import DriftDeduplicator, compute_drift_fingerprint
from sentinel.llm_fallback import AnthropicSchemaMappingProvider
from synthesizer.patcher import PatchPlan, build_patch_plan
from synthesizer.zod_emitter import synthesize_zod_preprocessor

_logger = logging.getLogger("selfheal_api.server")

def _resolve_version() -> str:
    for dist_name in ("datapi-selfheal", "selfheal-api"):
        try:
            return importlib.metadata.version(dist_name)
        except importlib.metadata.PackageNotFoundError:
            continue
    try:
        mod = importlib.import_module("selfheal_api")
        version = getattr(mod, "__version__", None)
        if isinstance(version, str):
            return version
    except ImportError:
        pass
    return "unknown"


SERVER_VERSION = _resolve_version()
_ORG_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")


def _sanitize_csv_cell(value: str) -> str:
    """Neutralize CSV formula injection for spreadsheet consumers."""
    if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def _parse_model_specs(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, list):
        specs: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                raise ValueError("model_specs entries must be strings")
            specs.extend(part.strip() for part in item.split(",") if part.strip())
        return specs
    raise ValueError("model_specs must be a list of strings or comma-separated string")


class TenantConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    webhook_secret: str = ""
    api_secret: str = ""
    stripe_webhook_secret: str = ""
    github_webhook_secret: str = ""
    max_requests_per_minute: int = Field(default=60, ge=1)
    max_llm_calls_per_tenant: int = Field(default=20, ge=0)
    max_fingerprints: int = Field(default=1024, ge=1)
    enable_llm_fallback: bool = False


class ServerConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    host: str = "0.0.0.0"
    port: int = Field(default=8080, ge=0, le=65535)
    webhook_secret: str = ""
    api_secret: str = ""
    stripe_webhook_secret: str = ""
    github_webhook_secret: str = ""
    max_requests_per_minute: int = Field(default=60, ge=1)
    max_llm_calls_per_tenant: int = Field(default=20, ge=0)
    tenants: dict[str, TenantConfig] = Field(default_factory=dict)
    allow_unregistered_tenants: bool = True
    allow_admin_read_bypass: bool = False
    include_zod_adapter: bool = True
    max_body_bytes: int = Field(default=1_048_576, ge=1024)
    db_path: str = ":memory:"
    database_url: str = ""
    retention_days: int = Field(default=0, ge=0)
    model_specs: list[str] = Field(default_factory=list)
    slack_webhook_url: str = ""
    alert_webhook_url: str = ""
    alert_webhook_secret: str = ""

    @field_validator("model_specs", mode="before")
    @classmethod
    def _validate_model_specs(cls, value: Any) -> list[str]:
        return _parse_model_specs(value)

    def default_tenant_config(self) -> TenantConfig:
        opts: dict[str, Any] = {
            "webhook_secret": self.webhook_secret,
            "max_requests_per_minute": self.max_requests_per_minute,
            "max_llm_calls_per_tenant": self.max_llm_calls_per_tenant,
        }
        return TenantConfig(**opts)


class DriftWebhookRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = Field(min_length=1, max_length=128)
    payload: dict[str, Any] | str
    include_zod_adapter: bool | None = None


class TokenBucketRateLimiter:
    """Thread-safe per-tenant token-bucket rate limiter."""

    def __init__(
        self,
        max_requests_per_minute: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_requests_per_minute < 1:
            raise ValueError("max_requests_per_minute must be >= 1")
        self._capacity = float(max_requests_per_minute)
        self._tokens = float(max_requests_per_minute)
        self._refill_rate = max_requests_per_minute / 60.0
        self._clock = clock
        self._last_refill = self._clock()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            now = self._clock()
            elapsed = max(0.0, now - self._last_refill)
            self._tokens = min(
                self._capacity, self._tokens + elapsed * self._refill_rate
            )
            self._last_refill = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return True
            return False

    def update_limit(self, max_requests_per_minute: int) -> None:
        if max_requests_per_minute < 1:
            raise ValueError("max_requests_per_minute must be >= 1")
        with self._lock:
            old_capacity = self._capacity
            new_capacity = float(max_requests_per_minute)
            if new_capacity != old_capacity:
                self._capacity = new_capacity
                self._refill_rate = max_requests_per_minute / 60.0
                if new_capacity > old_capacity:
                    self._tokens = min(
                        self._capacity,
                        self._tokens + (new_capacity - old_capacity),
                    )
                else:
                    self._tokens = min(self._tokens, self._capacity)


class TenantState:
    """Isolated per-tenant runtime state (deduplicator, rate limiter, LLM cap)."""

    def __init__(
        self,
        org_id: str,
        config: TenantConfig,
        *,
        pinned: bool = False,
    ) -> None:
        self.org_id = org_id
        self.config = config
        self.pinned = pinned
        self.deduplicator = DriftDeduplicator(max_fingerprints=config.max_fingerprints)
        self.rate_limiter = TokenBucketRateLimiter(
            max_requests_per_minute=config.max_requests_per_minute
        )
        self.mapping_provider: AnthropicSchemaMappingProvider | None = (
            AnthropicSchemaMappingProvider(max_calls=config.max_llm_calls_per_tenant)
            if config.enable_llm_fallback
            else None
        )

    def apply_limits(self, max_requests_per_minute: int, max_llm_calls: int) -> None:
        """Apply updated plan limits immediately to this tenant's runtime state."""
        self.rate_limiter.update_limit(max_requests_per_minute)
        if self.mapping_provider is not None:
            self.mapping_provider.set_max_calls(max_llm_calls)


class TenantRegistry:
    """Thread-safe registry maintaining strict per-org_id isolation."""

    def __init__(self, config: ServerConfig, max_tenants: int = 4096) -> None:
        if max_tenants < 1:
            raise ValueError("max_tenants must be >= 1")
        self._config = config
        self._max_tenants = max_tenants
        self._lock = threading.Lock()
        self._pinned: dict[str, TenantState] = {
            org_id: TenantState(org_id=org_id, config=tenant_cfg, pinned=True)
            for org_id, tenant_cfg in config.tenants.items()
        }
        self._dynamic: OrderedDict[str, TenantState] = OrderedDict()

    def get_or_create(self, org_id: str) -> TenantState | None:
        with self._lock:
            pinned = self._pinned.get(org_id)
            if pinned is not None:
                return pinned
            existing = self._dynamic.get(org_id)
            if existing is not None:
                self._dynamic.move_to_end(org_id)
                return existing
            if not self._config.allow_unregistered_tenants:
                return None
            dynamic_cap = self._max_tenants - len(self._pinned)
            if dynamic_cap <= 0:
                return None
            while len(self._dynamic) >= dynamic_cap:
                self._dynamic.popitem(last=False)
            state = TenantState(
                org_id=org_id,
                config=self._config.default_tenant_config(),
                pinned=False,
            )
            self._dynamic[org_id] = state
            return state

    def get_tenant(self, org_id: str) -> TenantState | None:
        with self._lock:
            pinned = self._pinned.get(org_id)
            if pinned is not None:
                return pinned
            return self._dynamic.get(org_id)

    def list_org_ids(self) -> list[str]:
        with self._lock:
            return sorted(set(self._pinned.keys()) | set(self._dynamic.keys()))


class SelfHealHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        config: ServerConfig,
        registry: TenantRegistry,
        model_registry: Mapping[str, type[BaseModel]],
        billing_store: BillingStore | None = None,
        installation_registry: InstallationRegistry | None = None,
        drift_ledger: DriftLedger | None = None,
        notifier: AlertNotifier | None = None,
        hosted_store: HostedStateStore | None = None,
        github_app_slug: str | None = None,
        state_secret: str = "",
        github_app_auth: Any | None = None,
        stripe_api: Any | None = None,
        stripe_price_ids: dict[str, str] | None = None,
        public_base_url: str = "http://127.0.0.1:8080",
        jobs_token: str = "",
        email_notifier: Any | None = None,
        auto_heal_worker: AutoHealWorker | None = None,
        signature_library: SignatureLibrary | None = None,
    ) -> None:
        self.config = config
        self.registry = registry
        self.model_registry: dict[str, type[BaseModel]] = dict(model_registry)
        self.billing_store = billing_store or BillingStore()
        self.installation_registry = installation_registry or InstallationRegistry()
        self.drift_ledger = drift_ledger or DriftLedger()
        self.notifier = notifier
        self.hosted_store = hosted_store or HostedStateStore()
        self.github_app_slug = github_app_slug
        self.state_secret = state_secret
        self.github_app_auth = github_app_auth
        self.stripe_api = stripe_api
        self.stripe_price_ids = stripe_price_ids or {}
        self.public_base_url = public_base_url.rstrip("/")
        self.jobs_token = jobs_token
        self.email_notifier = email_notifier
        self.auto_heal_worker = auto_heal_worker
        self.signature_library = signature_library or SignatureLibrary()
        super().__init__(server_address, RequestHandlerClass)


class SelfHealRequestHandler(BaseHTTPRequestHandler):
    server: SelfHealHTTPServer
    timeout = 10.0

    def _verify_read_secret(self, secret: str, org_id: str) -> bool:
        auth_hdr = self.headers.get("Authorization", "").strip()
        if auth_hdr.startswith("Bearer ") and hmac.compare_digest(
            auth_hdr[7:].strip(), secret
        ):
            return True
        sig_hdr = (
            self.headers.get("X-Hub-Signature-256")
            or self.headers.get("X-SelfHeal-Signature")
            or ""
        )
        return verify_webhook_signature(secret, org_id.encode("utf-8"), sig_hdr)

    def _authorize_tenant_read(self, org_id: str) -> bool:
        hosted_mode = bool(
            getattr(self.server, "github_app_slug", None)
            and getattr(self.server, "state_secret", "")
        )
        if hosted_mode:
            # Hosted multi-tenant mode: org telemetry is never anonymous.
            # Accept a console credential (shk_* bearer or session cookie)
            # for this org, or the server read secret for operators.
            caller = server_hosted.resolve_console_org(self)
            if caller is not None and caller.lower() == org_id.lower():
                return True
            server_secret = (
                self.server.config.api_secret or self.server.config.webhook_secret
            )
            return bool(
                server_secret
                and self._verify_read_secret(server_secret, org_id)
            )
        is_multi_tenant = (
            len(self.server.config.tenants) > 0
            or not self.server.config.allow_unregistered_tenants
        )
        server_secret = (
            self.server.config.api_secret or self.server.config.webhook_secret
        )
        tenant = self.server.registry.get_tenant(org_id)

        if tenant is not None:
            tenant_secret = (
                tenant.config.api_secret or tenant.config.webhook_secret
            )
            if tenant.pinned or tenant.config.api_secret:
                if tenant_secret:
                    return self._verify_read_secret(tenant_secret, org_id)
                if is_multi_tenant:
                    if self.server.config.allow_admin_read_bypass and server_secret:
                        return self._verify_read_secret(server_secret, org_id)
                    return False
                return not server_secret or self._verify_read_secret(
                    server_secret, org_id
                )

            # Unpinned dynamic tenant without its own api_secret
            if is_multi_tenant:
                if self.server.config.allow_admin_read_bypass and server_secret:
                    return self._verify_read_secret(server_secret, org_id)
                return False
            if not server_secret:
                return True
            return self._verify_read_secret(server_secret, org_id)

        # Unknown / unconfigured tenant
        if is_multi_tenant:
            if self.server.config.allow_admin_read_bypass and server_secret:
                return self._verify_read_secret(server_secret, org_id)
            return False
        if not server_secret:
            return True
        return self._verify_read_secret(server_secret, org_id)

    def log_message(self, format: str, *args: Any) -> None:
        _logger.info("%s - %s", self.address_string(), format % args)

    def _get_request_id(self) -> str:
        cached: str | None = getattr(self, "_request_id", None)
        if cached is not None:
            return cached
        raw_hdr = self.headers.get("X-Request-Id", "").strip()
        if raw_hdr and _REQUEST_ID_RE.match(raw_hdr):
            request_id = raw_hdr
        else:
            request_id = uuid.uuid4().hex[:16]
        self._request_id = request_id
        return request_id

    def _send_json(
        self,
        status: HTTPStatus,
        payload: dict[str, Any],
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-Id", self._get_request_id())
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, status: HTTPStatus, html_body: str) -> None:
        body = html_body.encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-Id", self._get_request_id())
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com;"
            " font-src https://fonts.gstatic.com",
        )
        self.end_headers()
        self.wfile.write(body)

    def _send_text(
        self,
        status: HTTPStatus,
        text_body: str,
        content_type: str = "text/plain; charset=utf-8",
        extra_headers: Mapping[str, str] | None = None,
    ) -> None:
        body = text_body.encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Request-Id", self._get_request_id())
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _format_prometheus_metrics(self) -> str:
        tenants_active = len(self.server.registry.list_org_ids())
        installations_active = len(self.server.installation_registry.list_org_ids())
        subscriptions_active = len(self.server.billing_store.list_org_ids())
        totals = self.server.drift_ledger.global_totals()
        lines = [
            "# HELP selfheal_tenants_active Number of active tenant states",
            "# TYPE selfheal_tenants_active gauge",
            f"selfheal_tenants_active {tenants_active}",
            "# HELP selfheal_installations_active Number of active GitHub installations",
            "# TYPE selfheal_installations_active gauge",
            f"selfheal_installations_active {installations_active}",
            "# HELP selfheal_subscriptions_active Number of active billing subscriptions",
            "# TYPE selfheal_subscriptions_active gauge",
            f"selfheal_subscriptions_active {subscriptions_active}",
            "# HELP selfheal_drift_events_total Total drift webhook events recorded",
            "# TYPE selfheal_drift_events_total counter",
            f"selfheal_drift_events_total {totals['total_events']}",
            "# HELP selfheal_drifted_events_total Total drift events with detected drift",
            "# TYPE selfheal_drifted_events_total counter",
            f"selfheal_drifted_events_total {totals['drifted_events']}",
            "# HELP selfheal_prs_opened_total Total remediation PRs opened",
            "# TYPE selfheal_prs_opened_total counter",
            f"selfheal_prs_opened_total {totals['prs_opened']}",
        ]
        try:
            runs = self.server.hosted_store.list_all_repair_runs(limit=1000)
            events = self.server.drift_ledger.list_events(limit=1000)
            rm = compute_remediation_metrics(runs, events)
        except Exception:  # noqa: BLE001 - metrics must never 500
            _logger.exception("remediation metrics rollup failed")
            rm = None
        if rm is not None:
            lines.extend(
                [
                    "# HELP selfheal_repair_runs_total Auto-heal runs by status",
                    "# TYPE selfheal_repair_runs_total counter",
                    f"selfheal_repair_runs_total{{status=\"pr_opened\"}} {rm.pr_opened}",
                    f"selfheal_repair_runs_total{{status=\"escalated\"}} {rm.escalated}",
                    f"selfheal_repair_runs_total{{status=\"failed\"}} {rm.failed}",
                    f"selfheal_repair_runs_total{{status=\"reverted\"}} {rm.reverted}",
                    "# HELP selfheal_patch_correctness_ratio Verified patches / decided runs",
                    "# TYPE selfheal_patch_correctness_ratio gauge",
                    "selfheal_patch_correctness_ratio "
                    f"{rm.patch_correctness if rm.patch_correctness is not None else 'NaN'}",
                    "# HELP selfheal_regression_rate_ratio Reverted PRs / opened PRs",
                    "# TYPE selfheal_regression_rate_ratio gauge",
                    "selfheal_regression_rate_ratio "
                    f"{rm.regression_rate if rm.regression_rate is not None else 'NaN'}",
                    "# HELP selfheal_ttr_seconds_mean Mean drift-event to PR-open seconds",
                    "# TYPE selfheal_ttr_seconds_mean gauge",
                    "selfheal_ttr_seconds_mean "
                    f"{rm.ttr_seconds_mean if rm.ttr_seconds_mean is not None else 'NaN'}",
                ]
            )
        try:
            kstats = self.server.signature_library.stats()
            lines.extend(
                [
                    "# HELP selfheal_failure_signatures Distinct failure signatures recorded",
                    "# TYPE selfheal_failure_signatures gauge",
                    f"selfheal_failure_signatures {kstats['signatures']}",
                    "# HELP selfheal_signature_events_total Signature outcome events recorded",
                    "# TYPE selfheal_signature_events_total counter",
                    f"selfheal_signature_events_total {kstats['events']}",
                    "# HELP selfheal_signature_remediation_rate "
                    "PR-opened / decided signature outcomes",
                    "# TYPE selfheal_signature_remediation_rate gauge",
                    "selfheal_signature_remediation_rate "
                    + (
                        str(kstats["remediation_rate"])
                        if kstats["remediation_rate"] is not None
                        else "NaN"
                    ),
                ]
            )
            occ_lines: list[str] = []
            rate_lines: list[str] = []

            def _lbl(v: str) -> str:
                return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

            for sig in self.server.signature_library.top_signatures(limit=20):
                labels = (
                    f'domain="{_lbl(sig.domain)}",kind="{_lbl(sig.kind)}",'
                    f'surface="{_lbl(sig.surface)}"'
                )
                occ_lines.append(
                    f"selfheal_signature_occurrences{{{labels}}} {sig.occurrences}"
                )
                rate = sig.remediation_rate
                rate_lines.append(
                    f"selfheal_signature_remediation_ratio{{{labels}}} "
                    f"{rate if rate is not None else 'NaN'}"
                )
            if occ_lines:
                lines.extend(
                    [
                        "# HELP selfheal_signature_occurrences Failure-signature occurrence count",
                        "# TYPE selfheal_signature_occurrences gauge",
                        *occ_lines,
                        "# HELP selfheal_signature_remediation_ratio "
                        "Per-signature PR-opened / decided",
                        "# TYPE selfheal_signature_remediation_ratio gauge",
                        *rate_lines,
                    ]
                )
        except Exception:  # noqa: BLE001 - metrics must never 500
            _logger.exception("signature metrics rollup failed")
        lines.append("")
        return "\n".join(lines)

    def _query_org_id(self, query: dict[str, list[str]]) -> str:
        org_vals = query.get("org_id")
        if org_vals and org_vals[0].strip():
            return org_vals[0].strip()
        hdr = self.headers.get("X-SelfHeal-Org", "").strip()
        return hdr or "default"

    def do_HEAD(self) -> None:
        path = urlparse(self.path).path
        if path == "/healthz":
            self.send_response(HTTPStatus.OK.value)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Request-Id", self._get_request_id())
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        if path == "/livez":
            self.send_response(HTTPStatus.OK.value)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Request-Id", self._get_request_id())
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        if path == "/readyz":
            healthy = (
                self.server.drift_ledger.ping()
                and self.server.billing_store.ping()
                and self.server.installation_registry.ping()
                and self.server.signature_library.ping()
            )
            status = HTTPStatus.OK if healthy else HTTPStatus.SERVICE_UNAVAILABLE
            self.send_response(status.value)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("X-Request-Id", self._get_request_id())
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            return
        self.send_response(HTTPStatus.NOT_FOUND.value)
        self.send_header("X-Request-Id", self._get_request_id())
        self.end_headers()

    def do_GET(self) -> None:
        if server_hosted.dispatch(self):
            return
        parsed_url = urlparse(self.path)
        path = parsed_url.path
        query = parse_qs(parsed_url.query)
        if path == "/healthz":
            self._send_json(
                HTTPStatus.OK,
                {"status": "ok", "version": SERVER_VERSION},
            )
            return
        if path == "/livez":
            self._send_json(HTTPStatus.OK, {"status": "alive"})
            return
        if path == "/readyz":
            stores = {
                "ledger": self.server.drift_ledger.ping(),
                "billing": self.server.billing_store.ping(),
                "installations": self.server.installation_registry.ping(),
                "knowledge": self.server.signature_library.ping(),
            }
            if all(stores.values()):
                self._send_json(HTTPStatus.OK, {"status": "ready", "stores": stores})
            else:
                self._send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"status": "unavailable", "stores": stores},
                )
            return
        if path == "/openapi.json":
            schemas: dict[str, Any] = {
                name: cls.model_json_schema()
                for name, cls in sorted(self.server.model_registry.items())
            }
            openapi_doc: dict[str, Any] = {
                "openapi": "3.1.0",
                "info": {
                    "title": "Datapi SelfHeal Control Plane",
                    "version": SERVER_VERSION,
                },
                "paths": {
                    "/healthz": {"get": {"summary": "Liveness probe"}},
                    "/livez": {"get": {"summary": "Process liveness (container probe)"}},
                    "/readyz": {"get": {"summary": "Readiness probe across SQLite stores"}},
                    "/metrics": {"get": {"summary": "JSON or Prometheus metrics"}},
                    "/openapi.json": {"get": {"summary": "OpenAPI 3.1.0 specification"}},
                    "/api/v1/events": {"get": {"summary": "Paginated zero-PII drift events"}},
                    "/api/v1/events/export": {
                        "get": {"summary": "Export zero-PII drift events (CSV/JSONL)"}
                    },
                    "/api/v1/summary": {"get": {"summary": "Tenant drift summary"}},
                    "/dashboard": {"get": {"summary": "Self-contained HTML Drift Console"}},
                    "/webhooks/drift": {"post": {"summary": "Ingest drift payload"}},
                    "/webhooks/incidents": {
                        "post": {"summary": "Ingest runtime incident report"}
                    },
                    "/webhooks/stripe": {"post": {"summary": "Stripe billing webhook"}},
                    "/webhooks/github": {"post": {"summary": "GitHub App webhook"}},
                },
                "components": {"schemas": schemas},
            }
            self._send_json(HTTPStatus.OK, openapi_doc)
            return
        if path == "/metrics":
            fmt_vals = query.get("format")
            if fmt_vals and fmt_vals[0].strip().lower() == "prometheus":
                self._send_text(
                    HTTPStatus.OK,
                    self._format_prometheus_metrics(),
                    content_type="text/plain; version=0.0.4; charset=utf-8",
                )
                return
            payload: dict[str, Any] = {
                "version": SERVER_VERSION,
                "tenants_active": len(self.server.registry.list_org_ids()),
                "installations_active": len(
                    self.server.installation_registry.list_org_ids()
                ),
                "subscriptions_active": len(
                    self.server.billing_store.list_org_ids()
                ),
            }
            try:
                runs = self.server.hosted_store.list_all_repair_runs(limit=1000)
                events = self.server.drift_ledger.list_events(limit=1000)
                payload["remediation"] = compute_remediation_metrics(
                    runs, events
                ).as_dict()
                lib = self.server.signature_library
                payload["knowledge"] = {
                    "stats": lib.stats(),
                    "top_signatures": [
                        lib.to_dict(s) for s in lib.top_signatures(limit=10)
                    ],
                }
            except Exception:  # noqa: BLE001 - metrics must never 500
                _logger.exception("remediation metrics rollup failed")
            self._send_json(HTTPStatus.OK, payload)
            return
        if path == "/api/v1/events":
            org_id = self._query_org_id(query)
            if not self._authorize_tenant_read(org_id):
                self._send_json(
                    HTTPStatus.UNAUTHORIZED, {"error": "unauthorized tenant read"}
                )
                return
            try:
                limit_raw = (query.get("limit") or ["50"])[0].strip()
                offset_raw = (query.get("offset") or ["0"])[0].strip()
                limit = int(limit_raw)
                offset = int(offset_raw)
            except ValueError:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "limit and offset must be integers"},
                )
                return
            if limit < 1 or limit > 200 or offset < 0:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "limit must be in 1..200 and offset >= 0"},
                )
                return
            model_vals = query.get("model")
            model_filter = (
                model_vals[0].strip() if model_vals and model_vals[0].strip() else None
            )
            events = self.server.drift_ledger.list_events(
                org_id=org_id,
                model_name=model_filter,
                limit=limit,
                offset=offset,
            )
            self._send_json(
                HTTPStatus.OK,
                {
                    "org_id": org_id,
                    "limit": limit,
                    "offset": offset,
                    "events": [ev.model_dump(mode="json") for ev in events],
                },
            )
            return
        if path == "/api/v1/events/export":
            org_id = self._query_org_id(query)
            if not self._authorize_tenant_read(org_id):
                self._send_json(
                    HTTPStatus.UNAUTHORIZED, {"error": "unauthorized tenant read"}
                )
                return
            fmt = (query.get("format") or ["csv"])[0].strip().lower()
            if fmt not in {"csv", "jsonl"}:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "format must be 'csv' or 'jsonl'"},
                )
                return
            try:
                limit_raw = (query.get("limit") or ["200"])[0].strip()
                offset_raw = (query.get("offset") or ["0"])[0].strip()
                limit = int(limit_raw)
                offset = int(offset_raw)
            except ValueError:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "limit and offset must be integers"},
                )
                return
            if limit < 1 or limit > 1000 or offset < 0:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "limit must be in 1..1000 and offset >= 0"},
                )
                return
            model_vals = query.get("model")
            model_filter = (
                model_vals[0].strip() if model_vals and model_vals[0].strip() else None
            )
            events = self.server.drift_ledger.list_events(
                org_id=org_id,
                model_name=model_filter,
                limit=limit,
                offset=offset,
            )
            safe_org = re.sub(r"[^A-Za-z0-9_.-]+", "_", org_id) or "default"
            extra_headers = {
                "Content-Disposition": (
                    f'attachment; filename="drift-events-{safe_org}.{fmt}"'
                ),
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            }
            if fmt == "jsonl":
                lines = [json.dumps(ev.model_dump(mode="json")) for ev in events]
                body_text = "\n".join(lines) + ("\n" if lines else "")
                self._send_text(
                    HTTPStatus.OK,
                    body_text,
                    content_type="application/x-ndjson; charset=utf-8",
                    extra_headers=extra_headers,
                )
                return

            csv_buf = io.StringIO(newline="")
            writer = csv.writer(csv_buf, lineterminator="\r\n")
            writer.writerow(
                [
                    "event_id",
                    "created_at",
                    "org_id",
                    "model_name",
                    "fingerprint",
                    "has_drift",
                    "issue_count",
                    "issue_kinds",
                    "pr_url",
                ]
            )
            for ev in events:
                writer.writerow(
                    [
                        "" if ev.event_id is None else ev.event_id,
                        ev.created_at,
                        _sanitize_csv_cell(ev.org_id),
                        _sanitize_csv_cell(ev.model_name),
                        _sanitize_csv_cell(ev.fingerprint),
                        ev.has_drift,
                        ev.issue_count,
                        _sanitize_csv_cell(",".join(ev.issue_kinds)),
                        _sanitize_csv_cell(ev.pr_url or ""),
                    ]
                )
            self._send_text(
                HTTPStatus.OK,
                csv_buf.getvalue(),
                content_type="text/csv; charset=utf-8",
                extra_headers=extra_headers,
            )
            return
        if path == "/api/v1/summary":
            org_id = self._query_org_id(query)
            if not self._authorize_tenant_read(org_id):
                self._send_json(
                    HTTPStatus.UNAUTHORIZED, {"error": "unauthorized tenant read"}
                )
                return
            summary = self.server.drift_ledger.get_org_summary(org_id)
            self._send_json(HTTPStatus.OK, summary.model_dump(mode="json"))
            return
        if path == "/dashboard":
            org_id = self._query_org_id(query)
            if not self._authorize_tenant_read(org_id):
                if "text/html" in (self.headers.get("Accept") or ""):
                    self._send_html(
                        HTTPStatus.UNAUTHORIZED,
                        "<!doctype html><html lang=\"en\"><head>"
                        "<meta charset=\"utf-8\">"
                        "<meta name=\"viewport\" content=\"width=device-width,"
                        " initial-scale=1\"><title>Sign in — SelfHeal</title>"
                        "</head><body><main>"
                        "<h1>Sign in required</h1>"
                        "<p>This console needs an organization credential. "
                        "Sign in at <a href=\"/console\">/console</a> with your "
                        "<code>shk_*</code> API key, then reload this page.</p>"
                        "</main></body></html>",
                    )
                else:
                    self._send_json(
                        HTTPStatus.UNAUTHORIZED,
                        {"error": "unauthorized tenant read"},
                    )
                return
            status_vals = query.get("status")
            status_filter = (
                status_vals[0].strip().lower()
                if status_vals and status_vals[0].strip()
                else "all"
            )
            if status_filter not in {"all", "drifted", "ok"}:
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "status must be 'all', 'drifted', or 'ok'"},
                )
                return
            sub = self.server.billing_store.get_subscription(org_id)
            limits = self.server.billing_store.get_limits(org_id)
            summary = self.server.drift_ledger.get_org_summary(org_id)
            fetch_limit = 15 if status_filter == "all" else 100
            events = self.server.drift_ledger.list_events(
                org_id=org_id, limit=fetch_limit
            )
            if status_filter == "drifted":
                events = [ev for ev in events if ev.has_drift][:15]
            elif status_filter == "ok":
                events = [ev for ev in events if not ev.has_drift][:15]
            snap = DashboardSnapshot(
                org_id=org_id,
                plan=str(sub.plan),
                requests_per_minute_limit=limits.max_requests_per_minute,
                llm_calls_limit=limits.max_llm_calls,
                total_events=summary.total_events,
                drifted_events=summary.drifted_events,
                unique_fingerprints=summary.unique_fingerprints,
                prs_opened=summary.prs_opened,
                recent_events=[ev.model_dump(mode="json") for ev in events],
                status_filter=status_filter,
            )
            self._send_html(HTTPStatus.OK, render_dashboard_html(snap))
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_POST(self) -> None:
        if server_hosted.dispatch(self):
            return
        path = self.path.split("?", 1)[0]
        if path == "/webhooks/drift":
            self._handle_drift_webhook()
            return
        if path == "/webhooks/incidents":
            self._handle_incident_webhook()
            return
        if path == "/webhooks/stripe":
            self._handle_stripe_webhook_route()
            return
        if path == "/webhooks/github":
            self._handle_github_webhook_route()
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_PATCH(self) -> None:
        if server_hosted.dispatch(self):
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_DELETE(self) -> None:
        if server_hosted.dispatch(self):
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def _sync_tenant_limits(self, org_id: str, tenant: TenantState | None = None) -> None:
        target = tenant or self.server.registry.get_tenant(org_id)
        if target is None:
            return
        if org_id in self.server.billing_store.list_org_ids():
            limits = self.server.billing_store.get_limits(org_id)
            target.apply_limits(limits.max_requests_per_minute, limits.max_llm_calls)

    def _handle_stripe_webhook_route(self) -> None:
        raw_body = self._read_body()
        if raw_body is None:
            return
        sig_header = self.headers.get("Stripe-Signature", "")
        code, payload = handle_stripe_webhook(
            self.server.config.stripe_webhook_secret,
            raw_body,
            sig_header,
            self.server.billing_store,
        )
        if code == HTTPStatus.OK.value:
            org_id = payload.get("org_id")
            if isinstance(org_id, str) and org_id:
                self._sync_tenant_limits(org_id)
        self._send_json(HTTPStatus(code), payload)

    def _handle_github_webhook_route(self) -> None:
        raw_body = self._read_body()
        if raw_body is None:
            return
        sig_header = self.headers.get("X-Hub-Signature-256", "")
        event_type = self.headers.get("X-GitHub-Event", "")
        code, payload = handle_github_webhook(
            self.server.config.github_webhook_secret,
            raw_body,
            sig_header,
            event_type,
            self.server.installation_registry,
        )
        self._send_json(HTTPStatus(code), payload)

    def _read_body(self) -> bytes | None:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "missing Content-Length header"}
            )
            return None
        try:
            content_length = int(raw_len)
        except ValueError:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length header"}
            )
            return None
        if content_length < 0:
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "invalid Content-Length header"}
            )
            return None
        if content_length > self.server.config.max_body_bytes:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": "request body exceeds maximum allowed size"},
            )
            return None
        return self.rfile.read(content_length)

    @staticmethod
    def _auto_heal_payload(req: DriftWebhookRequest) -> dict[str, Any] | None:
        """Return the drift payload as a dict, or None when not object-shaped."""
        payload = req.payload
        if isinstance(payload, dict):
            return payload
        if isinstance(payload, str):
            try:
                parsed = json.loads(payload)
            except json.JSONDecodeError:
                return None
            return parsed if isinstance(parsed, dict) else None
        return None

    def _try_enqueue_auto_heal(
        self, org_id: str, model_name: str, payload: dict[str, Any]
    ) -> bool:
        """Best-effort auto-heal enqueue; never breaks the webhook path."""
        worker: AutoHealWorker | None = getattr(
            self.server, "auto_heal_worker", None
        )
        if worker is None:
            return False
        try:
            return worker.maybe_enqueue(org_id, model_name, payload)
        except Exception:
            _logger.exception(
                "autoheal enqueue failed request_id pending org=%s model=%s",
                org_id,
                model_name,
            )
            return False

    def _handle_drift_webhook(self) -> None:
        org_id_raw = self.headers.get("X-SelfHeal-Org", "").strip()
        if not org_id_raw or not _ORG_ID_RE.match(org_id_raw):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "missing or invalid X-SelfHeal-Org header"},
            )
            return

        raw_body = self._read_body()
        if raw_body is None:
            return

        existing_tenant = self.server.registry.get_tenant(org_id_raw)
        if existing_tenant is None and not self.server.config.allow_unregistered_tenants:
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": f"unknown organization: {org_id_raw}"},
            )
            return

        expected_secret = (
            existing_tenant.config.webhook_secret
            if existing_tenant is not None
            else self.server.config.webhook_secret
        )
        if expected_secret:
            sig_header = (
                self.headers.get("X-Hub-Signature-256")
                or self.headers.get("X-SelfHeal-Signature")
                or ""
            )
            if not verify_webhook_signature(expected_secret, raw_body, sig_header):
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "invalid or missing webhook signature"},
                )
                return

        tenant = self.server.registry.get_or_create(org_id_raw)
        if tenant is None:
            if self.server.config.allow_unregistered_tenants:
                self._send_json(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    {"error": "tenant capacity exceeded"},
                )
            else:
                self._send_json(
                    HTTPStatus.FORBIDDEN,
                    {"error": f"unknown organization: {org_id_raw}"},
                )
            return

        self._sync_tenant_limits(org_id_raw, tenant=tenant)

        if not tenant.rate_limiter.allow():
            self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "rate limit exceeded"},
                extra_headers={"Retry-After": "60"},
            )
            return

        try:
            decoded = raw_body.decode("utf-8")
            parsed_json = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "invalid JSON request body"}
            )
            return

        if not isinstance(parsed_json, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "request body must be a JSON object"}
            )
            return

        try:
            req = DriftWebhookRequest.model_validate(parsed_json)
        except ValidationError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid webhook request schema", "details": exc.errors()},
            )
            return

        auto_heal_payload = self._auto_heal_payload(req)
        expected_model = self.server.model_registry.get(req.model)
        if expected_model is None:
            if auto_heal_payload is not None and self._try_enqueue_auto_heal(
                org_id_raw, req.model, auto_heal_payload
            ):
                self._send_json(
                    HTTPStatus.ACCEPTED,
                    {
                        "org_id": org_id_raw,
                        "model": req.model,
                        "status": "queued",
                        "auto_heal": True,
                    },
                )
                return
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": f"unknown model: {req.model}"},
            )
            return

        request_id = self._get_request_id()
        try:
            pre_report = detect_drift(
                expected_model, req.payload, mapping_provider=None
            )
            pre_fp = compute_drift_fingerprint(pre_report)

            is_new, cached_plan = tenant.deduplicator.begin(pre_fp)
            report = pre_report
            plan: PatchPlan | None = cached_plan
            if is_new:
                try:
                    if pre_report.has_drift and tenant.mapping_provider is not None:
                        report = detect_drift(
                            expected_model,
                            req.payload,
                            mapping_provider=tenant.mapping_provider,
                        )
                    plan = build_patch_plan(report, root_model=expected_model)
                    tenant.deduplicator.complete(pre_fp, plan)
                except Exception:
                    tenant.deduplicator.abort(pre_fp)
                    raise
            elif plan is None:
                plan = build_patch_plan(report, root_model=expected_model)
            fingerprint = compute_drift_fingerprint(report)

            include_zod = (
                req.include_zod_adapter
                if req.include_zod_adapter is not None
                else self.server.config.include_zod_adapter
            )
            zod_adapter: str | None = None
            if include_zod and plan.actions:
                zod_adapter = synthesize_zod_preprocessor(plan)

            issue_kinds = tuple(str(i.kind) for i in report.issues)
            self.server.drift_ledger.record_event(
                org_id=org_id_raw,
                model_name=req.model,
                fingerprint=fingerprint,
                has_drift=report.has_drift,
                issue_count=len(report.issues),
                issue_kinds=issue_kinds,
            )
            if report.has_drift and is_new and self.server.notifier is not None:
                self.server.notifier.notify(
                    DriftAlert(
                        org_id=org_id_raw,
                        model_name=req.model,
                        fingerprint=fingerprint,
                        issue_count=len(report.issues),
                        issue_kinds=issue_kinds,
                    )
                )
            if report.has_drift and auto_heal_payload is not None:
                self._try_enqueue_auto_heal(
                    org_id_raw, req.model, auto_heal_payload
                )
        except Exception:
            _logger.exception(
                "drift_webhook_failed request_id=%s org_id=%s model=%s",
                request_id,
                org_id_raw,
                req.model,
            )
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "internal server error", "request_id": request_id},
            )
            return

        _logger.info(
            "drift_webhook request_id=%s org_id=%s model=%s "
            "has_drift=%s fingerprint=%s deduplicated=%s",
            request_id,
            org_id_raw,
            req.model,
            report.has_drift,
            fingerprint,
            not is_new,
        )

        self._send_json(
            HTTPStatus.OK,
            {
                "org_id": org_id_raw,
                "model": req.model,
                "has_drift": report.has_drift,
                "fingerprint": fingerprint,
                "deduplicated": not is_new,
                "issues": [issue.model_dump(mode="json") for issue in report.issues],
                "zod_adapter": zod_adapter,
            },
        )

    def _handle_incident_webhook(self) -> None:
        """POST /webhooks/incidents — EXP-24 runtime incident ingestion.

        Same auth contract as ``/webhooks/drift``: ``X-SelfHeal-Org`` plus
        an HMAC signature over the raw body. Incidents are normalized into
        the failure-signature library; when the report carries ``model`` +
        ``payload`` for a bound repo, the payload is offered to the
        auto-heal worker, which re-verifies drift and enforces all policy
        gates (opt-in, kill switch, allowed kinds, quotas, repeat-failure
        brake) before any PR can be opened.
        """
        org_id_raw = self.headers.get("X-SelfHeal-Org", "").strip()
        if not org_id_raw or not _ORG_ID_RE.match(org_id_raw):
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "missing or invalid X-SelfHeal-Org header"},
            )
            return

        raw_body = self._read_body()
        if raw_body is None:
            return

        existing_tenant = self.server.registry.get_tenant(org_id_raw)
        if existing_tenant is None and not self.server.config.allow_unregistered_tenants:
            self._send_json(
                HTTPStatus.FORBIDDEN,
                {"error": f"unknown organization: {org_id_raw}"},
            )
            return

        expected_secret = (
            existing_tenant.config.webhook_secret
            if existing_tenant is not None
            else self.server.config.webhook_secret
        )
        if expected_secret:
            sig_header = (
                self.headers.get("X-Hub-Signature-256")
                or self.headers.get("X-SelfHeal-Signature")
                or ""
            )
            if not verify_webhook_signature(expected_secret, raw_body, sig_header):
                self._send_json(
                    HTTPStatus.UNAUTHORIZED,
                    {"error": "invalid or missing webhook signature"},
                )
                return

        tenant = self.server.registry.get_or_create(org_id_raw)
        if tenant is None:
            self._send_json(
                HTTPStatus.SERVICE_UNAVAILABLE
                if self.server.config.allow_unregistered_tenants
                else HTTPStatus.FORBIDDEN,
                {"error": "tenant unavailable"},
            )
            return

        self._sync_tenant_limits(org_id_raw, tenant=tenant)

        if not tenant.rate_limiter.allow():
            self._send_json(
                HTTPStatus.TOO_MANY_REQUESTS,
                {"error": "rate limit exceeded"},
                extra_headers={"Retry-After": "60"},
            )
            return

        try:
            parsed_json = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "invalid JSON request body"}
            )
            return
        if not isinstance(parsed_json, dict):
            self._send_json(
                HTTPStatus.BAD_REQUEST, {"error": "request body must be a JSON object"}
            )
            return
        try:
            req = IncidentWebhookRequest.model_validate(parsed_json)
        except ValidationError as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {"error": "invalid incident schema", "details": exc.errors()},
            )
            return

        classification = classify_incident(req)
        fingerprint = incident_fingerprint(req)
        detail = (
            f"source={req.source} level={req.level} count={req.count}"
            + (f" env={req.environment}" if req.environment else "")
        )
        try:
            sig_id = self.server.signature_library.record_outcome(
                domain=classification.domain,
                kind=classification.kind,
                surface=classification.surface,
                org_id=org_id_raw,
                outcome=SignatureOutcome.INGESTED,
                model_name=req.model,
                fingerprint=fingerprint,
                detail=detail,
                occurrences=req.count,
                created_at=req.occurred_at,
            )
        except Exception:
            _logger.exception(
                "incident_ingest_failed org_id=%s fingerprint=%s",
                org_id_raw,
                fingerprint,
            )
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"error": "internal server error"},
            )
            return

        auto_heal_queued = False
        if req.model and req.payload is not None:
            auto_heal_queued = self._try_enqueue_auto_heal(
                org_id_raw, req.model, dict(req.payload)
            )

        _logger.info(
            "incident_webhook org_id=%s domain=%s kind=%s surface=%s "
            "signature=%s auto_heal=%s",
            org_id_raw,
            classification.domain,
            classification.kind,
            classification.surface,
            sig_id,
            auto_heal_queued,
        )
        self._send_json(
            HTTPStatus.ACCEPTED,
            {
                "org_id": org_id_raw,
                "status": "ingested",
                "signature_id": sig_id,
                "domain": str(classification.domain),
                "kind": classification.kind,
                "surface": classification.surface,
                "fingerprint": fingerprint,
                "auto_heal": auto_heal_queued,
            },
        )


def _build_notifier_from_config(config: ServerConfig) -> AlertNotifier | None:
    notifiers: list[AlertNotifier] = []
    slack_url = config.slack_webhook_url.strip()
    if slack_url:
        notifiers.append(UrllibSlackNotifier(slack_url))
    webhook_url = config.alert_webhook_url.strip()
    if webhook_url:
        notifiers.append(
            SignedWebhookNotifier(
                webhook_url,
                signing_secret=config.alert_webhook_secret,
            )
        )
    if not notifiers:
        return None
    if len(notifiers) == 1:
        return notifiers[0]
    return CompositeAlertNotifier(notifiers)


def create_server(
    host: str = "0.0.0.0",
    port: int = 8080,
    config: ServerConfig | None = None,
    model_registry: Mapping[str, type[BaseModel]] | None = None,
    notifier: AlertNotifier | None = None,
) -> SelfHealHTTPServer:
    resolved_config = config or ServerConfig(host=host, port=port)
    resolved_models: Mapping[str, type[BaseModel]]
    if model_registry is not None:
        resolved_models = model_registry
    elif resolved_config.model_specs:
        resolved_models = _load_model_registry(resolved_config.model_specs)
    else:
        resolved_models = {}
    resolved_notifier = (
        notifier if notifier is not None else _build_notifier_from_config(resolved_config)
    )
    registry = TenantRegistry(resolved_config)
    db_target = resolved_config.database_url or resolved_config.db_path
    ledger = DriftLedger(db_path=db_target)
    if resolved_config.retention_days > 0:
        ledger.prune_older_than(resolved_config.retention_days * 86400.0)
    billing_store = BillingStore(db_path=db_target)
    installation_registry = InstallationRegistry(db_path=db_target)
    hosted_store = HostedStateStore(db_path=db_target)
    signature_library = SignatureLibrary(db_path=db_target)
    github_app_slug = os.environ.get("SELFHEAL_GITHUB_APP_SLUG", "").strip() or None
    state_secret = os.environ.get("SELFHEAL_STATE_SECRET", "")
    github_app_id = os.environ.get("SELFHEAL_GITHUB_APP_ID", "").strip()
    github_app_key = os.environ.get("SELFHEAL_GITHUB_APP_PRIVATE_KEY", "")
    github_app_auth: GitHubAppAuth | None = None
    if github_app_id and github_app_key:
        github_app_auth = GitHubAppAuth(
            app_id=github_app_id,
            private_key_pem=github_app_key,
            api_base_url=os.environ.get(
                "SELFHEAL_GITHUB_API_BASE_URL", "https://api.github.com"
            ),
            allow_insecure_http=os.environ.get(
                "SELFHEAL_GITHUB_API_INSECURE", ""
            ).lower()
            in {"1", "true", "yes"},
        )
    stripe_secret = os.environ.get("STRIPE_SECRET_KEY", "").strip()
    stripe_api: StripeAPI | None = None
    if stripe_secret:
        stripe_api = StripeAPI(
            secret_key=stripe_secret,
            api_base_url=os.environ.get(
                "STRIPE_API_BASE_URL", "https://api.stripe.com"
            ),
            allow_insecure_http=os.environ.get(
                "STRIPE_API_INSECURE", ""
            ).lower()
            in {"1", "true", "yes"},
        )
    stripe_price_ids = {
        "pro": os.environ.get("STRIPE_PRICE_PRO", "").strip(),
        "team": os.environ.get("STRIPE_PRICE_TEAM", "").strip(),
    }
    public_base_url = os.environ.get(
        "SELFHEAL_PUBLIC_BASE_URL", "http://127.0.0.1:8080"
    ).strip()
    jobs_token = os.environ.get("SELFHEAL_JOBS_TOKEN", "")

    hosted_notifiers: list[AlertNotifier] = []
    email_notifier: EmailAlertNotifier | None = None
    smtp_host = os.environ.get("SELFHEAL_SMTP_HOST", "").strip()
    if smtp_host:
        def _email_recipient(org_id: str) -> str | None:
            rec = installation_registry.get_by_org(org_id)
            if rec is not None and rec.alert_email:
                return rec.alert_email
            return os.environ.get("SELFHEAL_ALERT_EMAIL", "").strip() or None

        email_notifier = EmailAlertNotifier(
            smtp_host=smtp_host,
            smtp_port=int(os.environ.get("SELFHEAL_SMTP_PORT", "587")),
            smtp_user=os.environ.get("SELFHEAL_SMTP_USER", ""),
            smtp_password=os.environ.get("SELFHEAL_SMTP_PASS", ""),
            from_addr=(
                os.environ.get("SELFHEAL_SMTP_FROM", "").strip()
                or os.environ.get("SELFHEAL_SMTP_USER", "")
            ),
            recipient=_email_recipient,
            use_starttls=os.environ.get("SELFHEAL_SMTP_STARTTLS", "1")
            not in {"0", "false", "no"},
        )
        hosted_notifiers.append(email_notifier)
    pd_key = os.environ.get("SELFHEAL_PAGERDUTY_ROUTING_KEY", "").strip()
    if pd_key:
        def _pd_routing_key(org_id: str) -> str | None:
            rec = installation_registry.get_by_org(org_id)
            if rec is not None and rec.pagerduty_routing_key:
                return rec.pagerduty_routing_key
            return pd_key

        hosted_notifiers.append(
            PagerDutyNotifier(
                routing_key=_pd_routing_key,
                events_url=os.environ.get(
                    "SELFHEAL_PAGERDUTY_EVENTS_URL",
                    "https://events.pagerduty.com/v2/enqueue",
                ),
                allow_private_urls=os.environ.get(
                    "SELFHEAL_PAGERDUTY_INSECURE", ""
                ).lower()
                in {"1", "true", "yes"},
            )
        )
    all_notifiers: list[AlertNotifier] = []
    if resolved_notifier is not None:
        all_notifiers.append(resolved_notifier)
    all_notifiers.extend(hosted_notifiers)
    if len(all_notifiers) > 1:
        final_notifier: AlertNotifier | None = CompositeAlertNotifier(all_notifiers)
    elif all_notifiers:
        final_notifier = all_notifiers[0]
    else:
        final_notifier = None

    auto_heal_worker: AutoHealWorker | None = None
    if github_app_auth is not None:
        auto_heal_runner = HostedAutoHealRunner(
            billing_store=billing_store,
            installation_registry=installation_registry,
            hosted_store=hosted_store,
            drift_ledger=ledger,
            github_auth=github_app_auth,
            notifier=final_notifier,
            signature_library=signature_library,
        )
        auto_heal_worker = AutoHealWorker(auto_heal_runner)
        auto_heal_worker.start()

    server = SelfHealHTTPServer(
        (host, port),
        SelfHealRequestHandler,
        config=resolved_config,
        registry=registry,
        model_registry=resolved_models,
        drift_ledger=ledger,
        billing_store=billing_store,
        installation_registry=installation_registry,
        notifier=final_notifier,
        hosted_store=hosted_store,
        github_app_slug=github_app_slug,
        state_secret=state_secret,
        github_app_auth=github_app_auth,
        stripe_api=stripe_api,
        stripe_price_ids=stripe_price_ids,
        public_base_url=public_base_url,
        jobs_token=jobs_token,
        email_notifier=email_notifier,
        auto_heal_worker=auto_heal_worker,
        signature_library=signature_library,
    )
    if os.environ.get("SELFHEAL_DIGEST_SCHEDULER", "").strip().lower() == "inprocess":
        interval = float(
            os.environ.get("SELFHEAL_DIGEST_INTERVAL_SECONDS", "604800")
        )
        server_hosted.start_digest_scheduler(server, interval_seconds=interval)
    specwatch_interval = float(
        os.environ.get("SELFHEAL_SPECWATCH_INTERVAL_SECONDS", "0")
    )
    if specwatch_interval > 0:
        server_hosted.start_specwatch_scheduler(
            server, interval_seconds=specwatch_interval
        )
    return server


def _load_config_from_env_and_file(config_path: str | None) -> ServerConfig:
    if config_path:
        raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
        return ServerConfig.model_validate(raw)
    port_env = int(os.environ.get("PORT", "8080"))
    host_env = os.environ.get("SELFHEAL_HOST", "0.0.0.0")
    secret_env = os.environ.get("SELFHEAL_WEBHOOK_SECRET", "")
    stripe_env = os.environ.get(
        "STRIPE_WEBHOOK_SECRET",
        os.environ.get("SELFHEAL_STRIPE_WEBHOOK_SECRET", ""),
    )
    github_env = os.environ.get(
        "GITHUB_APP_WEBHOOK_SECRET",
        os.environ.get("SELFHEAL_GITHUB_WEBHOOK_SECRET", ""),
    )
    rpm_env = int(os.environ.get("SELFHEAL_MAX_RPM", "60"))
    llm_cap_env = int(os.environ.get("SELFHEAL_MAX_LLM_CALLS", "20"))
    db_path_env = os.environ.get("SELFHEAL_DB_PATH", "").strip() or ":memory:"
    database_url_env = os.environ.get("SELFHEAL_DATABASE_URL", "").strip()
    retention_env = int(os.environ.get("SELFHEAL_RETENTION_DAYS", "0"))
    models_env = _parse_model_specs(os.environ.get("SELFHEAL_MODELS", ""))
    slack_url_env = os.environ.get("SELFHEAL_SLACK_WEBHOOK_URL", "").strip()
    alert_url_env = os.environ.get("SELFHEAL_ALERT_WEBHOOK_URL", "").strip()
    alert_secret_env = os.environ.get("SELFHEAL_ALERT_WEBHOOK_SECRET", "")
    opts: dict[str, Any] = {
        "host": host_env,
        "port": port_env,
        "webhook_secret": secret_env,
        "stripe_webhook_secret": stripe_env,
        "github_webhook_secret": github_env,
        "max_requests_per_minute": rpm_env,
        "max_llm_calls_per_tenant": llm_cap_env,
        "db_path": db_path_env,
        "database_url": database_url_env,
        "retention_days": retention_env,
        "model_specs": models_env,
        "slack_webhook_url": slack_url_env,
        "alert_webhook_url": alert_url_env,
        "alert_webhook_secret": alert_secret_env,
    }
    return ServerConfig(**opts)


def _load_model_registry(specs: list[str]) -> dict[str, type[BaseModel]]:
    """Import ``module.path:ClassName`` specs and validate each is a Pydantic BaseModel."""
    registry: dict[str, type[BaseModel]] = {}
    for raw_spec in specs:
        spec = raw_spec.strip()
        if not spec:
            continue
        if ":" not in spec:
            raise ValueError(
                f"Invalid model spec {spec!r}; expected 'module.path:ClassName'"
            )
        module_path, class_name = spec.split(":", 1)
        module_path = module_path.strip()
        class_name = class_name.strip()
        if not module_path or not class_name:
            raise ValueError(
                f"Invalid model spec {spec!r}; expected 'module.path:ClassName'"
            )
        module = importlib.import_module(module_path)
        attr = getattr(module, class_name, None)
        if attr is None:
            raise ValueError(f"Model {class_name!r} not found in module {module_path!r}")
        if not isinstance(attr, type) or not issubclass(attr, BaseModel):
            raise ValueError(f"Model {spec!r} is not a Pydantic BaseModel subclass")
        registry[class_name] = attr
    return registry


def main_server(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="selfheal-server",
        description="Hosted multi-tenant selfheal-api drift webhook server",
    )
    parser.add_argument("--host", default=None, help="Bind host (default: 0.0.0.0)")
    parser.add_argument(
        "--port", type=int, default=None, help="Bind port (default: $PORT or 8080)"
    )
    parser.add_argument(
        "--config", default=None, help="Optional path to JSON ServerConfig file"
    )
    parser.add_argument(
        "--models",
        action="append",
        default=None,
        help="Model spec(s) 'module.path:ClassName' (or comma-separated via SELFHEAL_MODELS)",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    config = _load_config_from_env_and_file(args.config)
    host = args.host if args.host is not None else config.host
    port = args.port if args.port is not None else config.port

    raw_models: list[str] = []
    if args.models:
        raw_models = _parse_model_specs(args.models)
    else:
        env_models = os.environ.get("SELFHEAL_MODELS", "")
        raw_models = (
            _parse_model_specs(env_models) if env_models.strip() else config.model_specs
        )
    model_registry = _load_model_registry(raw_models)

    server = create_server(
        host=host, port=port, config=config, model_registry=model_registry
    )
    _logger.info("Starting selfheal-server on %s:%d", host, port)
    prev_sigterm: Any = None
    if threading.current_thread() is threading.main_thread():
        def _handle_sigterm(signum: int, _frame: Any) -> None:
            _logger.info("Received signal %d; initiating graceful shutdown", signum)
            threading.Thread(target=server.shutdown, daemon=True).start()

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        _logger.info("Shutting down selfheal-server")
    finally:
        if prev_sigterm is not None and threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, prev_sigterm)
        if hasattr(server, "drift_ledger"):
            server.drift_ledger.close()
        if hasattr(server, "billing_store"):
            server.billing_store.close()
        if hasattr(server, "installation_registry"):
            server.installation_registry.close()
        auto_heal = getattr(server, "auto_heal_worker", None)
        if auto_heal is not None:
            auto_heal.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main_server())
