"""Self-contained XSS-safe HTML5 Drift Console dashboard renderer.

Visual language follows the Datapi design system (Paper file
"DataPI — Brand & Product Design"): Instrument Sans + IBM Plex Mono,
paper/canvas grounds, ink text, #E8930C accent, severity-colored status
pills, and mono micro-labels.
"""

from __future__ import annotations

import html
import time
import urllib.parse
from typing import Any

from pydantic import BaseModel, Field

_FONT_LINKS = """  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link
    href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=Instrument+Sans:wght@400;500;600;700&display=swap"
    rel="stylesheet"
  />
"""

_FAVICON_SVG = (
    "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E"
    "%3Crect width='16' height='16' rx='3' fill='%23e8930c'/%3E"
    "%3Ctext x='8' y='12.5' font-size='11' text-anchor='middle' "
    "fill='%231a1206' font-weight='bold'%3ES%3C/text%3E%3C/svg%3E"
)
_FAVICON_LINK = f'  <link rel="icon" href="data:image/svg+xml,{_FAVICON_SVG}" />\n'

_DATA_PI_CSS = """
    :root {
      --paper: #ffffff;
      --canvas: #f5f6f7;
      --ink: #12151a;
      --muted: #4b525b;
      --rule: #e2e5e9;
      --accent: #e8930c;
      --accent-ink: #8a5a00;
      --on-accent: #1a1206;
      --wash: #fbf1de;
      --success: #176046;
      --warning: #8b4a0e;
      --danger: #a02b37;
      --night: #0e1117;
      --fog: #9aa6bb;
      --font-sans: "Instrument Sans", ui-sans-serif, system-ui, -apple-system,
        "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      --font-mono: "IBM Plex Mono", ui-monospace, SFMono-Regular, Menlo, Monaco,
        Consolas, "Liberation Mono", monospace;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: var(--font-sans);
      background: var(--canvas);
      color: var(--ink);
      font-size: 14px;
      line-height: 1.5;
      -webkit-font-smoothing: antialiased;
    }
    .mono {
      font-family: var(--font-mono);
      font-size: 0.85rem;
      font-variant-numeric: tabular-nums;
    }
    .pr-link { color: var(--accent-ink); text-decoration: none; }
    .pr-link:hover { text-decoration: underline; }
    .card-value, .mono { font-variant-numeric: tabular-nums; }

    /* Top bar — paper ground, rule border, brand + mono context + status pills */
    .topbar {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 0.75rem;
      padding: 14px 28px;
      background: var(--paper);
      border-bottom: 1px solid var(--rule);
    }
    .brand-block { display: flex; align-items: baseline; gap: 10px; }
    .brand {
      font-size: 14px;
      font-weight: 700;
      letter-spacing: -0.01em;
      color: var(--ink);
    }
    .brand-context {
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--muted);
    }
    .topbar-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }

    /* Status pills — mono micro type, transparent ground, colored hairline */
    .badge {
      display: inline-block;
      padding: 4px 11px;
      border-radius: 999px;
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 500;
      letter-spacing: 0.02em;
      text-transform: uppercase;
      border: 1px solid var(--rule);
      color: var(--muted);
      background: transparent;
      white-space: nowrap;
    }
    .badge-plan {
      border: 1.5px dashed var(--ink);
      color: var(--ink);
      font-weight: 600;
    }
    .status-drifted { border-color: var(--warning); color: var(--warning); }
    .status-ok { border-color: var(--success); color: var(--success); }
    .status-escalated { border-color: var(--danger); color: var(--danger); }
    .status-failed { border-color: var(--danger); color: var(--danger); }
    .badge-pr { border-color: var(--accent); color: var(--accent-ink); }

    .container {
      max-width: 1320px;
      margin: 0 auto;
      padding: 24px 28px 48px;
    }
    .page-title {
      margin: 0 0 4px;
      font-size: 20px;
      font-weight: 700;
      letter-spacing: -0.02em;
      color: var(--ink);
    }
    .subtitle {
      margin: 0 0 20px;
      color: var(--muted);
      font-size: 13px;
    }

    /* Metric strip — DataPI quota-pill pattern */
    .quota-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 20px;
    }
    .quota-pill {
      background: var(--paper);
      border: 1px solid var(--rule);
      border-radius: 10px;
      padding: 10px 14px;
      font-size: 12px;
      color: var(--muted);
    }
    .quota-pill strong {
      color: var(--ink);
      font-weight: 600;
      margin-left: 6px;
      font-variant-numeric: tabular-nums;
    }

    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }
    .card {
      background: var(--paper);
      border: 1px solid var(--rule);
      border-radius: 12px;
      padding: 16px 18px;
    }
    .card-label {
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .card-value {
      margin-top: 6px;
      font-size: 26px;
      font-weight: 700;
      letter-spacing: -0.02em;
      color: var(--ink);
    }

    /* Panels — paper card, rule hairline, mono micro section labels */
    .panel {
      background: var(--paper);
      border: 1px solid var(--rule);
      border-radius: 12px;
      overflow: hidden;
      margin-bottom: 20px;
    }
    .panel-header {
      padding: 14px 20px;
      border-bottom: 1px solid var(--rule);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
    }
    .panel-title {
      margin: 0;
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--muted);
    }
    .table-wrap { overflow-x: auto; }
    table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    th, td {
      text-align: left;
      padding: 11px 18px;
      border-bottom: 1px solid var(--rule);
      vertical-align: top;
    }
    th {
      background: var(--canvas);
      color: var(--muted);
      font-family: var(--font-mono);
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      white-space: nowrap;
    }
    tbody tr:last-child td { border-bottom: none; }
    tbody tr:hover td { background: var(--wash); }
    .empty-state {
      text-align: center;
      color: var(--muted);
      padding: 32px 16px;
      font-size: 13px;
    }

    .skip-link {
      position: absolute;
      left: -9999px;
      top: auto;
      width: 1px;
      height: 1px;
      overflow: hidden;
    }
    .skip-link:focus {
      position: static;
      width: auto;
      height: auto;
      display: inline-block;
      margin: 8px 16px;
      padding: 8px 14px;
      background: var(--ink);
      color: var(--paper);
      border-radius: 8px;
      text-decoration: none;
      font-weight: 600;
    }
    :focus-visible {
      outline: 2px solid var(--accent-ink);
      outline-offset: 2px;
    }
    .action-link {
      display: inline-block;
      padding: 7px 14px;
      border: 1px solid var(--rule);
      border-radius: 8px;
      color: var(--ink);
      text-decoration: none;
      font-size: 12px;
      font-weight: 600;
      background: var(--paper);
    }
    .action-link:hover { border-color: var(--accent); color: var(--accent-ink); }
    .filter-bar {
      display: flex;
      gap: 6px;
      flex-wrap: wrap;
    }
    .filter-link {
      padding: 6px 12px;
      border-radius: 999px;
      border: 1px solid var(--rule);
      font-family: var(--font-mono);
      font-size: 11px;
      color: var(--muted);
      text-decoration: none;
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .filter-link[aria-current="page"] {
      border-color: var(--accent);
      color: var(--accent-ink);
      background: var(--wash);
      font-weight: 600;
    }

    /* Billing — self-serve upgrade/manage entry points */
    .notice {
      border-radius: 10px;
      padding: 12px 16px;
      font-size: 13px;
      margin-bottom: 20px;
      border: 1px solid var(--rule);
      background: var(--paper);
      color: var(--ink);
    }
    .notice-ok { border-color: var(--success); color: var(--success); }
    .notice-warn { border-color: var(--warning); color: var(--warning); }
    .billing-row {
      display: flex;
      align-items: center;
      gap: 12px;
      flex-wrap: wrap;
      padding: 16px 20px;
    }
    .billing-status {
      font-size: 11px;
      color: var(--muted);
      text-transform: uppercase;
      letter-spacing: 0.06em;
    }
    .billing-actions { display: flex; gap: 8px; margin-left: auto; flex-wrap: wrap; }
    .btn-primary {
      display: inline-block;
      padding: 8px 16px;
      border-radius: 8px;
      background: var(--accent);
      color: var(--on-accent);
      font-weight: 600;
      font-size: 12px;
      text-decoration: none;
    }
    .btn-primary:hover { filter: brightness(1.1); }
    .icon {
      width: 15px;
      height: 15px;
      vertical-align: -2px;
      stroke: currentColor;
      fill: none;
      stroke-width: 1.75;
      stroke-linecap: round;
      stroke-linejoin: round;
    }

    /* Dark scheme — DataPI night tokens */
    @media (prefers-color-scheme: dark) {
      :root {
        --paper: #16191e;
        --canvas: #0d0f12;
        --ink: #e8eaed;
        --muted: #9aa3ad;
        --rule: #2a2f37;
        --accent: #f0a93b;
        --accent-ink: #f0a93b;
        --on-accent: #1a1206;
        --wash: #2a2113;
        --success: #54c29b;
        --warning: #e0a458;
        --danger: #e5646e;
      }
      .btn-primary { color: var(--on-accent); }
    }
"""


class DashboardSnapshot(BaseModel, frozen=True):
    """Immutable snapshot of tenant drift telemetry and quota state for the Drift Console."""

    org_id: str
    plan: str
    requests_per_minute_limit: int
    llm_calls_limit: int
    total_events: int
    drifted_events: int
    unique_fingerprints: int
    prs_opened: int
    recent_events: list[dict[str, Any]] = Field(default_factory=list)
    status_filter: str = "all"


def _esc(value: object) -> str:
    """Escape any dynamic value for safe HTML5 text and attribute interpolation."""
    return html.escape(str(value), quote=True)


def _format_event_field_summary(event: dict[str, Any]) -> str:
    """Summarize redacted drift field metadata from an event record."""
    parts: list[str] = []
    missing = event.get("missing_fields")
    if isinstance(missing, list) and missing:
        joined = ", ".join(_esc(item) for item in missing)
        parts.append(f"missing: [{joined}]")
    extra = event.get("extra_fields")
    if isinstance(extra, list) and extra:
        joined = ", ".join(_esc(item) for item in extra)
        parts.append(f"extra: [{joined}]")
    detail = event.get("detail") or event.get("summary")
    if detail and not parts:
        parts.append(_esc(detail))
    if not parts and "issue_count" in event:
        kinds = event.get("issue_kinds")
        if isinstance(kinds, (list, tuple)) and kinds:
            joined = ", ".join(_esc(k) for k in kinds)
            parts.append(f"{_esc(event.get('issue_count', 0))} issues ({joined})")
        else:
            parts.append(f"{_esc(event.get('issue_count', 0))} issues")
    return "; ".join(parts) if parts else "—"


def _render_event_row(event: dict[str, Any]) -> str:
    """Render a single redacted drift event as an escaped HTML table row."""
    timestamp = _esc(event.get("timestamp") or event.get("created_at") or "—")
    model_name = _esc(event.get("model_name") or "unknown")
    fingerprint = _esc(event.get("fingerprint") or "—")
    fingerprint_short = (
        f"{fingerprint[:18]}…" if len(fingerprint) > 18 else fingerprint
    )
    drifted = bool(event.get("drifted", event.get("has_drift", False)))
    status_class = "status-drifted" if drifted else "status-ok"
    status_label = "DRIFTED" if drifted else "OK"
    pr_value = event.get("pr_url") or event.get("pr_number") or event.get("pr_opened")
    if pr_value is True:
        pr_cell = '<span class="badge badge-pr">Opened</span>'
    elif isinstance(pr_value, str) and pr_value.startswith(("https://", "http://")):
        safe_url = _esc(pr_value)
        pr_cell = (
            f'<a class="pr-link mono" href="{safe_url}" '
            'target="_blank" rel="noopener noreferrer">'
            f"{safe_url}</a>"
        )
    elif pr_value:
        pr_cell = f'<span class="mono">{_esc(pr_value)}</span>'
    else:
        pr_cell = "—"
    fields_summary = _format_event_field_summary(event)

    return (
        "<tr>"
        f'<td class="mono">{timestamp}</td>'
        f'<td class="mono">{model_name}</td>'
        f'<td class="mono" title="{fingerprint}">{fingerprint_short}</td>'
        f'<td><span class="badge {status_class}">{status_label}</span></td>'
        f"<td>{fields_summary}</td>"
        f"<td>{pr_cell}</td>"
        "</tr>"
    )


class ConsoleSnapshot(BaseModel, frozen=True):
    """Per-org integration health console data (EXP-15/T16)."""

    org_id: str
    plan: str
    bindings: list[dict[str, Any]] = Field(default_factory=list)
    total_events: int = 0
    drifted_events: int = 0
    recent_events: list[dict[str, Any]] = Field(default_factory=list)
    repair_runs: list[dict[str, Any]] = Field(default_factory=list)
    patch_correctness: float | None = None
    regression_rate: float | None = None
    ttr_seconds_mean: float | None = None
    watched_specs: list[dict[str, Any]] = Field(default_factory=list)
    spec_events: list[dict[str, Any]] = Field(default_factory=list)
    signature_events: list[dict[str, Any]] = Field(default_factory=list)
    subscription_status: str = "active"
    billing_configured: bool = False
    billing_notice: str | None = None


_STATUS_BADGE_CLASS = {
    "pr_opened": "badge-pr",
    "escalated": "status-escalated",
    "failed_verification": "status-failed",
    "reverted": "status-ok",
}


def _fmt_ts(value: object) -> str:
    if isinstance(value, (int, float)):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(float(value)))
    if isinstance(value, str):
        try:
            return time.strftime(
                "%Y-%m-%d %H:%M:%S", time.gmtime(float(value))
            )
        except ValueError:
            pass
    return _esc(value) if value else "—"


def _render_binding_row(binding: dict[str, Any]) -> str:
    repo = _esc(binding.get("repo") or "—")
    base = _esc(binding.get("base_branch") or "—")
    inst = _esc(binding.get("installation_id") or "—")
    models_map = binding.get("models_map")
    if isinstance(models_map, dict) and models_map:
        models = ", ".join(_esc(k) for k in sorted(models_map))
    elif isinstance(models_map, list) and models_map:
        models = ", ".join(_esc(m) for m in models_map)
    else:
        models = "—"
    return (
        "<tr>"
        f'<td class="mono">{repo}</td>'
        f'<td class="mono">{base}</td>'
        f'<td class="mono">{inst}</td>'
        f"<td>{models}</td>"
        "</tr>"
    )


def _render_spec_row(spec: dict[str, Any]) -> str:
    repo = _esc(spec.get("repo") or "—")
    url = str(spec.get("spec_url") or "")
    safe_url = _esc(url)
    url_cell = (
        f'<a class="pr-link mono" href="{safe_url}" '
        'target="_blank" rel="noopener noreferrer">spec</a>'
        if url.startswith(("https://", "http://"))
        else '<span class="mono">—</span>'
    )
    version = _esc(spec.get("last_seen_version") or "—")
    updated = _fmt_ts(spec.get("updated_at"))
    return (
        "<tr>"
        f'<td class="mono">{repo}</td>'
        f"<td>{url_cell}</td>"
        f'<td class="mono">{version}</td>'
        f'<td class="mono">{updated}</td>'
        "</tr>"
    )


def _render_spec_event_row(event: dict[str, Any]) -> str:
    ts = _fmt_ts(event.get("detected_at"))
    repo = _esc(event.get("repo") or "—")
    url = _esc(event.get("spec_url") or "—")
    old_v = _esc(event.get("old_version") or "—")
    new_v = _esc(event.get("new_version") or "unversioned")
    return (
        "<tr>"
        f'<td class="mono">{ts}</td>'
        f'<td class="mono">{repo}</td>'
        f'<td class="mono">{url}</td>'
        f'<td class="mono">{old_v} → {new_v}</td>'
        "</tr>"
    )


def _render_repair_run_row(run: dict[str, Any]) -> str:
    ts = _fmt_ts(run.get("created_at"))
    repo = _esc(run.get("repo") or "—")
    model = _esc(run.get("model_name") or "—")
    status = str(run.get("status") or "unknown")
    badge_class = _STATUS_BADGE_CLASS.get(status, "status-drifted")
    status_label = _esc(status.replace("_", " "))
    fingerprint = _esc(str(run.get("fingerprint") or "—")[:18])
    pr_url = run.get("pr_url")
    if isinstance(pr_url, str) and pr_url.startswith(("https://", "http://")):
        safe = _esc(pr_url)
        pr_cell = (
            f'<a class="pr-link mono" href="{safe}" '
            'target="_blank" rel="noopener noreferrer">PR</a>'
        )
    else:
        pr_cell = "—"
    return (
        "<tr>"
        f'<td class="mono">{ts}</td>'
        f'<td class="mono">{repo}</td>'
        f'<td class="mono">{model}</td>'
        f'<td class="mono" title="{_esc(run.get("fingerprint") or "")}">{fingerprint}</td>'
        f'<td><span class="badge {badge_class}">{status_label}</span></td>'
        f"<td>{pr_cell}</td>"
        "</tr>"
    )


def _render_signature_event_row(event: dict[str, Any]) -> str:
    ts = _fmt_ts(event.get("created_at"))
    surface = _esc(event.get("surface") or event.get("model_name") or "—")
    kind = _esc(event.get("kind") or "—")
    outcome = str(event.get("outcome") or "unknown")
    badge_class = _STATUS_BADGE_CLASS.get(outcome, "status-drifted")
    outcome_label = _esc(outcome.replace("_", " "))
    domain = _esc(event.get("domain") or "—")
    return (
        "<tr>"
        f'<td class="mono">{ts}</td>'
        f'<td class="mono">{domain}</td>'
        f'<td class="mono">{surface}</td>'
        f'<td class="mono">{kind}</td>'
        f'<td><span class="badge {badge_class}">{outcome_label}</span></td>'
        "</tr>"
    )


def render_console_html(snapshot: ConsoleSnapshot) -> str:
    """Render the per-org integration health console (EXP-15)."""
    org_id = _esc(snapshot.org_id)
    plan = _esc(snapshot.plan)
    plan_slug = _esc(snapshot.plan.strip().lower().replace(" ", "-"))
    drift_rate = (
        f"{(snapshot.drifted_events / snapshot.total_events) * 100:.1f}%"
        if snapshot.total_events > 0
        else "0.0%"
    )
    escalated = sum(
        1 for r in snapshot.repair_runs if r.get("status") == "escalated"
    )
    prs_opened = sum(
        1 for r in snapshot.repair_runs if r.get("status") == "pr_opened"
    )

    def _pct(value: float | None) -> str:
        return f"{value * 100:.0f}%" if value is not None else "—"

    def _secs(value: float | None) -> str:
        if value is None:
            return "—"
        return f"{value / 60:.1f}m" if value >= 90 else f"{value:.0f}s"

    patch_correctness_label = _pct(snapshot.patch_correctness)
    regression_rate_label = _pct(snapshot.regression_rate)
    ttr_label = _secs(snapshot.ttr_seconds_mean)

    notice_html = ""
    if snapshot.billing_notice:
        notice_kind = (
            "notice-ok"
            if snapshot.billing_notice.startswith("Subscription activated")
            else "notice-warn"
        )
        notice_html = (
            f'<div class="notice {notice_kind}">{_esc(snapshot.billing_notice)}</div>'
        )

    plan_key = snapshot.plan.strip().lower()
    paid_active = (
        snapshot.billing_configured
        and plan_key in {"pro", "team"}
        and snapshot.subscription_status in {"active", "trialing", "past_due"}
    )
    billing_panel_html = ""
    if snapshot.billing_configured:
        if paid_active:
            billing_panel_html = f"""
    <section class="panel" aria-label="Billing">
      <div class="billing-row">
        <span class="badge badge-pr">Plan: {plan}</span>
        <span class="billing-status mono">{_esc(snapshot.subscription_status)}</span>
        <span class="billing-actions">
          <a class="btn-primary" href="/billing/manage">Manage billing</a>
        </span>
      </div>
    </section>"""
        else:
            billing_panel_html = f"""
    <section class="panel" aria-label="Billing">
      <div class="billing-row">
        <span class="badge">Plan: {plan}</span>
        <span class="billing-actions">
          <a class="btn-primary" href="/billing/upgrade?plan=pro">Upgrade to Pro · $49/mo</a>
          <a class="action-link" href="/billing/upgrade?plan=team">Upgrade to Team · $199/mo</a>
        </span>
      </div>
    </section>"""

    if snapshot.bindings:
        bindings_rows = "\n".join(
            _render_binding_row(b) for b in snapshot.bindings
        )
    else:
        bindings_rows = (
            '<tr><td colspan="4" class="empty-state">'
            "No repositories bound. Connect a repo with "
            '<span class="mono">selfheal connect bind</span>.'
            "</td></tr>"
        )

    if snapshot.recent_events:
        events_rows = "\n".join(
            _render_event_row(ev) for ev in snapshot.recent_events
        )
    else:
        events_rows = (
            '<tr><td colspan="6" class="empty-state">'
            "No drift events recorded for this organization."
            "</td></tr>"
        )

    if snapshot.repair_runs:
        runs_rows = "\n".join(
            _render_repair_run_row(r) for r in snapshot.repair_runs
        )
    else:
        runs_rows = (
            '<tr><td colspan="6" class="empty-state">'
            "No auto-heal runs yet. Enable auto-heal in org settings to "
            "generate verified remediation proposals."
            "</td></tr>"
        )

    if snapshot.watched_specs:
        specs_rows = "\n".join(
            _render_spec_row(s) for s in snapshot.watched_specs
        )
    else:
        specs_rows = (
            '<tr><td colspan="4" class="empty-state">'
            "No upstream specs watched. Register one with "
            '<span class="mono">POST /connect/specs</span>.'
            "</td></tr>"
        )

    if snapshot.spec_events:
        spec_events_rows = "\n".join(
            _render_spec_event_row(e) for e in snapshot.spec_events
        )
    else:
        spec_events_rows = (
            '<tr><td colspan="4" class="empty-state">'
            "No contract version changes detected yet."
            "</td></tr>"
        )

    if snapshot.signature_events:
        signature_rows = "\n".join(
            _render_signature_event_row(e) for e in snapshot.signature_events
        )
    else:
        signature_rows = (
            '<tr><td colspan="5" class="empty-state">'
            "No diagnosed failures recorded yet — signatures accumulate "
            "as auto-heal runs complete."
            "</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Datapi SelfHeal Console — {org_id}</title>
{_FONT_LINKS}{_FAVICON_LINK}  <style>
{_DATA_PI_CSS}
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <div class="topbar">
    <div class="brand-block">
      <span class="brand">Datapi SelfHeal</span>
      <span class="brand-context">integration console · <span class="mono">{org_id}</span></span>
    </div>
    <div class="topbar-meta">
      <a class="action-link" href="/console/signout">Sign out</a>
      <span class="badge badge-plan plan-{plan_slug}">Plan: {plan}</span>
    </div>
  </div>
  <main id="main-content" class="container">
    <h1 class="page-title">Datapi SelfHeal Integration Console</h1>
    <p class="subtitle">
      Monitored dependencies, drift events &amp; verified remediation
    </p>
    {notice_html}

    <section class="quota-bar" aria-label="Integration Health">
      <div class="quota-pill">Drift Rate:<strong>{drift_rate}</strong></div>
      <div class="quota-pill">PRs Opened:<strong>{prs_opened}</strong></div>
      <div class="quota-pill">Escalated:<strong>{escalated}</strong></div>
      <div class="quota-pill">Patch Correctness:<strong>{patch_correctness_label}</strong></div>
      <div class="quota-pill">Regression Rate:<strong>{regression_rate_label}</strong></div>
      <div class="quota-pill">Mean TTR:<strong>{ttr_label}</strong></div>
    </section>

    <section class="grid" aria-label="Integration Metrics">
      <article class="card">
        <div class="card-label">Monitored Repos</div>
        <div class="card-value">{_esc(len(snapshot.bindings))}</div>
      </article>
      <article class="card">
        <div class="card-label">Drift Events</div>
        <div class="card-value">{_esc(snapshot.drifted_events)}</div>
      </article>
      <article class="card">
        <div class="card-label">Total Events</div>
        <div class="card-value">{_esc(snapshot.total_events)}</div>
      </article>
      <article class="card">
        <div class="card-label">Repair Runs</div>
        <div class="card-value">{_esc(len(snapshot.repair_runs))}</div>
      </article>
    </section>

    {billing_panel_html}

    <section class="panel" aria-label="Monitored Dependencies">
      <div class="panel-header">
        <h2 class="panel-title">Monitored Dependencies</h2>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Repository</th>
              <th scope="col">Base Branch</th>
              <th scope="col">Installation</th>
              <th scope="col">Models</th>
            </tr>
          </thead>
          <tbody>
            {bindings_rows}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel" aria-label="Recent Drift Events">
      <div class="panel-header">
        <h2 class="panel-title">Recent Drift Events</h2>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Timestamp</th>
              <th scope="col">Model</th>
              <th scope="col">Fingerprint</th>
              <th scope="col">Status</th>
              <th scope="col">Redacted Field Summary</th>
              <th scope="col">PR</th>
            </tr>
          </thead>
          <tbody>
            {events_rows}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel" aria-label="Remediation Proposals">
      <div class="panel-header">
        <h2 class="panel-title">Remediation Proposals &amp; PR Status</h2>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Timestamp</th>
              <th scope="col">Repo</th>
              <th scope="col">Model</th>
              <th scope="col">Fingerprint</th>
              <th scope="col">Status</th>
              <th scope="col">PR</th>
            </tr>
          </thead>
          <tbody>
            {runs_rows}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel" aria-label="Watched Upstream Specs">
      <div class="panel-header">
        <h2 class="panel-title">Watched Upstream Specs</h2>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Repository</th>
              <th scope="col">Spec</th>
              <th scope="col">Version</th>
              <th scope="col">Updated</th>
            </tr>
          </thead>
          <tbody>
            {specs_rows}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel" aria-label="Contract Version Events">
      <div class="panel-header">
        <h2 class="panel-title">Contract Version Events</h2>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Detected</th>
              <th scope="col">Repo</th>
              <th scope="col">Spec</th>
              <th scope="col">Version Change</th>
            </tr>
          </thead>
          <tbody>
            {spec_events_rows}
          </tbody>
        </table>
      </div>
    </section>

    <section class="panel" aria-label="Failure Intelligence">
      <div class="panel-header">
        <h2 class="panel-title">Failure Intelligence</h2>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Timestamp</th>
              <th scope="col">Domain</th>
              <th scope="col">Failure Shape</th>
              <th scope="col">Issue Kinds</th>
              <th scope="col">Outcome</th>
            </tr>
          </thead>
          <tbody>
            {signature_rows}
          </tbody>
        </table>
      </div>
    </section>
  </main>
</body>
</html>
"""


def render_dashboard_html(snapshot: DashboardSnapshot) -> str:
    """Render a self-contained, responsive, XSS-safe HTML5 Drift Console page."""
    org_id = _esc(snapshot.org_id)
    org_q = urllib.parse.quote(snapshot.org_id, safe="")
    plan = _esc(snapshot.plan)
    plan_slug = _esc(snapshot.plan.strip().lower().replace(" ", "-"))
    rpm_limit = _esc(snapshot.requests_per_minute_limit)
    llm_limit = _esc(snapshot.llm_calls_limit)
    total_events = _esc(snapshot.total_events)
    drifted_events = _esc(snapshot.drifted_events)
    unique_fingerprints = _esc(snapshot.unique_fingerprints)
    prs_opened = _esc(snapshot.prs_opened)
    drift_rate = (
        f"{(snapshot.drifted_events / snapshot.total_events) * 100:.1f}%"
        if snapshot.total_events > 0
        else "0.0%"
    )

    if snapshot.recent_events:
        rows_html = "\n".join(_render_event_row(event) for event in snapshot.recent_events)
    else:
        rows_html = (
            '<tr><td colspan="6" class="empty-state">'
            "No recent redacted drift events recorded for this organization."
            "</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Datapi SelfHeal Drift Console — {org_id}</title>
{_FONT_LINKS}{_FAVICON_LINK}  <style>
{_DATA_PI_CSS}
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <div class="topbar">
    <div class="brand-block">
      <span class="brand">Datapi SelfHeal</span>
      <span class="brand-context">drift console · <span class="mono">{org_id}</span></span>
    </div>
    <div class="topbar-meta">
      <a
        class="action-link"
        href="/api/v1/events/export?org_id={org_q}&amp;format=csv"
      >Export CSV</a>
      <a
        class="action-link"
        href="/api/v1/events/export?org_id={org_q}&amp;format=jsonl"
      >Export JSONL</a>
      <span class="badge badge-plan plan-{plan_slug}">Plan: {plan}</span>
    </div>
  </div>
  <main id="main-content" class="container">
    <h1 class="page-title">Datapi SelfHeal Drift Console</h1>
    <p class="subtitle">
      Zero-PII Schema Drift Telemetry &amp; Verified Remediation
    </p>

    <section class="quota-bar" aria-label="Plan Quotas">
      <div class="quota-pill">Rate Limit:<strong>{rpm_limit} req/min</strong></div>
      <div class="quota-pill">LLM Synthesis Quota:<strong>{llm_limit} calls</strong></div>
      <div class="quota-pill">Drift Rate:<strong>{drift_rate}</strong></div>
    </section>

    <section class="grid" aria-label="Drift Metrics">
      <article class="card">
        <div class="card-label">Total Events</div>
        <div class="card-value">{total_events}</div>
      </article>
      <article class="card">
        <div class="card-label">Drifted Events</div>
        <div class="card-value">{drifted_events}</div>
      </article>
      <article class="card">
        <div class="card-label">Unique Fingerprints</div>
        <div class="card-value">{unique_fingerprints}</div>
      </article>
      <article class="card">
        <div class="card-label">PRs Opened</div>
        <div class="card-value">{prs_opened}</div>
      </article>
    </section>

    <section class="panel" aria-label="Recent Redacted Drift Events">
      <div class="panel-header">
        <h2 class="panel-title">Recent Redacted Drift Events</h2>
        <nav class="filter-bar" aria-label="Filter events by status">
          <a
            class="filter-link"
            href="/dashboard?org_id={org_q}&amp;status=all"
            {"aria-current=\"page\"" if snapshot.status_filter == "all" else ""}
          >All</a>
          <a
            class="filter-link"
            href="/dashboard?org_id={org_q}&amp;status=drifted"
            {"aria-current=\"page\"" if snapshot.status_filter == "drifted" else ""}
          >Drifted</a>
          <a
            class="filter-link"
            href="/dashboard?org_id={org_q}&amp;status=ok"
            {"aria-current=\"page\"" if snapshot.status_filter == "ok" else ""}
          >OK</a>
        </nav>
      </div>
      <div class="table-wrap" tabindex="0">
        <table>
          <thead>
            <tr>
              <th scope="col">Timestamp</th>
              <th scope="col">Model</th>
              <th scope="col">Fingerprint</th>
              <th scope="col">Status</th>
              <th scope="col">Redacted Field Summary</th>
              <th scope="col">PR</th>
            </tr>
          </thead>
          <tbody>
            {rows_html}
          </tbody>
        </table>
      </div>
    </section>
  </main>
</body>
</html>
"""
