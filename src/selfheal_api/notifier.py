from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import smtplib
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from email.message import EmailMessage
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

logger = logging.getLogger(__name__)


class DriftAlert(BaseModel):
    """Zero-PII structural alert payload for schema drift notifications."""

    model_config = ConfigDict(frozen=True)

    org_id: str
    model_name: str
    fingerprint: str
    issue_count: int
    issue_kinds: tuple[str, ...]
    pr_url: str | None = None


def format_slack_drift_alert(alert: DriftAlert) -> dict[str, Any]:
    """Build a Slack Block Kit payload containing strictly structural metadata."""
    kinds_text = ", ".join(alert.issue_kinds) if alert.issue_kinds else "none"
    summary_text = (
        f"Schema drift detected for {alert.model_name} "
        f"(org={alert.org_id}, issues={alert.issue_count}, fp={alert.fingerprint})"
    )

    fields: list[dict[str, str]] = [
        {"type": "mrkdwn", "text": f"*Org ID:*\n`{alert.org_id}`"},
        {"type": "mrkdwn", "text": f"*Model:*\n`{alert.model_name}`"},
        {"type": "mrkdwn", "text": f"*Fingerprint:*\n`{alert.fingerprint}`"},
        {"type": "mrkdwn", "text": f"*Issue Count:*\n{alert.issue_count}"},
        {"type": "mrkdwn", "text": f"*Issue Kinds:*\n`{kinds_text}`"},
    ]

    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"Schema Drift Detected: {alert.model_name}",
            },
        },
        {
            "type": "section",
            "fields": fields,
        },
    ]

    if alert.pr_url is not None:
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Remediation PR:* <{alert.pr_url}|View Pull Request>",
                },
            }
        )

    return {
        "text": summary_text,
        "blocks": blocks,
    }


class AlertNotifier(Protocol):
    """Protocol for delivering zero-PII schema drift alerts."""

    def notify(self, alert: DriftAlert) -> bool: ...


class MockAlertNotifier:
    """In-memory thread-safe notifier for deterministic unit testing."""

    def __init__(self, *, should_succeed: bool = True) -> None:
        self._lock = threading.Lock()
        self._should_succeed = should_succeed
        self.alerts: list[DriftAlert] = []

    def notify(self, alert: DriftAlert) -> bool:
        with self._lock:
            self.alerts.append(alert)
            return self._should_succeed


def _validate_webhook_config(
    webhook_url: str, timeout_s: float, *, allow_private_urls: bool = False
) -> None:
    parsed = urllib.parse.urlparse(webhook_url)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.hostname:
        raise ValueError("webhook_url must be a valid https:// URL")
    if timeout_s <= 0:
        raise ValueError("timeout_s must be > 0")
    if not allow_private_urls:
        host = parsed.hostname.strip().lower().rstrip(".")
        if host == "localhost" or host.endswith((".local", ".internal")):
            raise ValueError("webhook_url must not target localhost or internal hosts")
        try:
            addr = ipaddress.ip_address(host)
        except ValueError:
            return
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            raise ValueError("webhook_url must not target private or link-local IP addresses")


def _post_json(
    *,
    webhook_url: str,
    body: bytes,
    headers: dict[str, str],
    timeout_s: float,
    alert: DriftAlert,
    channel_label: str,
) -> bool:
    request = urllib.request.Request(
        webhook_url,
        data=body,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            status = getattr(response, "status", 200)
            return 200 <= int(status) < 300
    except (urllib.error.URLError, OSError) as exc:
        logger.warning(
            "%s drift alert delivery failed for org=%s model=%s: %s",
            channel_label,
            alert.org_id,
            alert.model_name,
            type(exc).__name__,
        )
        return False


class UrllibSlackNotifier:
    """Slack webhook notifier using stdlib urllib with fail-closed error handling."""

    def __init__(
        self,
        webhook_url: str,
        *,
        timeout_s: float = 5.0,
        allow_private_urls: bool = False,
    ) -> None:
        _validate_webhook_config(
            webhook_url, timeout_s, allow_private_urls=allow_private_urls
        )
        self._webhook_url = webhook_url
        self._timeout_s = timeout_s

    def notify(self, alert: DriftAlert) -> bool:
        payload = format_slack_drift_alert(alert)
        body = json.dumps(payload).encode("utf-8")
        return _post_json(
            webhook_url=self._webhook_url,
            body=body,
            headers={"Content-Type": "application/json"},
            timeout_s=self._timeout_s,
            alert=alert,
            channel_label="Slack",
        )


class SignedWebhookNotifier:
    """Generic JSON webhook notifier with optional HMAC-SHA256 request signing."""

    def __init__(
        self,
        webhook_url: str,
        *,
        signing_secret: str = "",
        timeout_s: float = 5.0,
        allow_private_urls: bool = False,
    ) -> None:
        _validate_webhook_config(
            webhook_url, timeout_s, allow_private_urls=allow_private_urls
        )
        self._webhook_url = webhook_url
        self._signing_secret = signing_secret
        self._timeout_s = timeout_s

    def notify(self, alert: DriftAlert) -> bool:
        body = json.dumps(
            alert.model_dump(mode="json"),
            separators=(",", ":"),
        ).encode("utf-8")
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._signing_secret:
            digest = hmac.new(
                self._signing_secret.encode("utf-8"),
                body,
                hashlib.sha256,
            ).hexdigest()
            headers["X-SelfHeal-Signature"] = f"sha256={digest}"

        return _post_json(
            webhook_url=self._webhook_url,
            body=body,
            headers=headers,
            timeout_s=self._timeout_s,
            alert=alert,
            channel_label="Signed webhook",
        )


_PD_SEVERITY_MAP: dict[str, str] = {
    "type_mismatch": "critical",
    "invalid_json": "critical",
    "missing_field": "error",
    "nullability_drift": "error",
    "enum_drift": "error",
    "extra_field": "warning",
}
_PD_SEVERITY_RANK = {"critical": 3, "error": 2, "warning": 1, "info": 0}


def _alert_severity(alert: DriftAlert) -> str:
    """Highest PagerDuty severity implied by the alert's issue kinds."""
    best = "info"
    for kind in alert.issue_kinds:
        sev = _PD_SEVERITY_MAP.get(kind, "error")
        if _PD_SEVERITY_RANK.get(sev, 0) > _PD_SEVERITY_RANK.get(best, 0):
            best = sev
    return best


RecipientResolver = Any  # Callable[[str], str | None]


class EmailAlertNotifier:
    """SMTP email notifier for zero-PII drift alerts and weekly digests.

    ``recipient`` may be a static address or a callable ``org_id -> address``
    resolving per-org ``alert_email`` settings with env defaults upstream.
    """

    def __init__(
        self,
        *,
        smtp_host: str,
        smtp_port: int = 587,
        smtp_user: str = "",
        smtp_password: str = "",
        from_addr: str,
        recipient: str | RecipientResolver,
        use_starttls: bool = True,
        timeout_s: float = 10.0,
    ) -> None:
        if not smtp_host or not from_addr:
            raise ValueError("smtp_host and from_addr are required")
        self._smtp_host = smtp_host
        self._smtp_port = smtp_port
        self._smtp_user = smtp_user
        self._smtp_password = smtp_password
        self._from_addr = from_addr
        self._recipient = recipient
        self._use_starttls = use_starttls
        self._timeout_s = timeout_s

    def _resolve(self, org_id: str) -> str | None:
        if callable(self._recipient):
            result = self._recipient(org_id)
            return result if isinstance(result, str) and result else None
        return self._recipient or None

    def _smtp_send(
        self, to_addr: str, subject: str, body_text: str, *, log_org: str
    ) -> bool:
        msg = EmailMessage()
        msg["From"] = self._from_addr
        msg["To"] = to_addr
        msg["Subject"] = subject
        msg.set_content(body_text)
        try:
            with smtplib.SMTP(self._smtp_host, self._smtp_port, timeout=self._timeout_s) as smtp:
                if self._use_starttls:
                    smtp.starttls()
                if self._smtp_user:
                    smtp.login(self._smtp_user, self._smtp_password)
                smtp.send_message(msg)
            return True
        except (OSError, smtplib.SMTPException) as exc:
            logger.warning(
                "Email delivery failed for org=%s: %s", log_org, type(exc).__name__
            )
            return False

    def notify(self, alert: DriftAlert) -> bool:
        to_addr = self._resolve(alert.org_id)
        if to_addr is None:
            logger.info("No email recipient for org=%s; skipping", alert.org_id)
            return False
        kinds = ", ".join(alert.issue_kinds) if alert.issue_kinds else "none"
        pr_line = f"\nRemediation PR: {alert.pr_url}\n" if alert.pr_url else ""
        body = (
            f"Schema drift detected.\n\n"
            f"Org: {alert.org_id}\n"
            f"Model: {alert.model_name}\n"
            f"Fingerprint: {alert.fingerprint}\n"
            f"Issues: {alert.issue_count} ({kinds})\n"
            f"{pr_line}"
        )
        return self._smtp_send(
            to_addr,
            f"[SelfHeal] Drift: {alert.model_name} ({alert.org_id})",
            body,
            log_org=alert.org_id,
        )

    def send_digest(self, org_id: str, subject: str, body_text: str) -> bool:
        """Send a weekly digest email; returns False when no recipient resolves."""
        to_addr = self._resolve(org_id)
        if to_addr is None:
            return False
        return self._smtp_send(to_addr, subject, body_text, log_org=org_id)


class PagerDutyNotifier:
    """PagerDuty Events API v2 trigger notifier for drift alerts."""

    def __init__(
        self,
        *,
        routing_key: str | RecipientResolver,
        events_url: str = "https://events.pagerduty.com/v2/enqueue",
        timeout_s: float = 5.0,
        allow_private_urls: bool = False,
    ) -> None:
        _validate_webhook_config(
            events_url, timeout_s, allow_private_urls=allow_private_urls
        )
        self._routing_key = routing_key
        self._events_url = events_url
        self._timeout_s = timeout_s

    def _resolve_key(self, org_id: str) -> str | None:
        if callable(self._routing_key):
            result = self._routing_key(org_id)
            return result if isinstance(result, str) and result else None
        return self._routing_key or None

    def notify(self, alert: DriftAlert) -> bool:
        routing_key = self._resolve_key(alert.org_id)
        if routing_key is None:
            logger.info("No PagerDuty routing key for org=%s; skipping", alert.org_id)
            return False
        kinds = ", ".join(alert.issue_kinds) if alert.issue_kinds else "none"
        payload = {
            "routing_key": routing_key,
            "event_action": "trigger",
            "dedup_key": alert.fingerprint,
            "client": "selfheal",
            "payload": {
                "summary": (
                    f"Schema drift: {alert.model_name} "
                    f"({alert.issue_count} issues)"
                ),
                "severity": _alert_severity(alert),
                "source": f"selfheal:{alert.org_id}",
                "component": alert.model_name,
                "group": alert.org_id,
                "custom_details": {
                    "org_id": alert.org_id,
                    "fingerprint": alert.fingerprint,
                    "issue_count": alert.issue_count,
                    "issue_kinds": kinds,
                    "pr_url": alert.pr_url or "",
                },
            },
        }
        body = json.dumps(payload).encode("utf-8")
        return _post_json(
            webhook_url=self._events_url,
            body=body,
            headers={"Content-Type": "application/json"},
            timeout_s=self._timeout_s,
            alert=alert,
            channel_label="PagerDuty",
        )


class CompositeAlertNotifier:
    """Fan-out notifier that delivers alerts across multiple independent channels."""

    def __init__(self, notifiers: Sequence[AlertNotifier]) -> None:
        self._notifiers = tuple(notifiers)

    def notify(self, alert: DriftAlert) -> bool:
        any_succeeded = False
        for notifier in self._notifiers:
            try:
                if notifier.notify(alert):
                    any_succeeded = True
            except Exception as exc:
                logger.warning(
                    "Alert notifier %s raised %s for org=%s model=%s",
                    type(notifier).__name__,
                    type(exc).__name__,
                    alert.org_id,
                    alert.model_name,
                )
        return any_succeeded
