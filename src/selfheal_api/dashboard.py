"""Self-contained XSS-safe HTML5 Drift Console dashboard renderer."""

from __future__ import annotations

import html
import time
import urllib.parse
from typing import Any

from pydantic import BaseModel, Field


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


_STATUS_BADGE_CLASS = {
    "pr_opened": "badge-pr",
    "escalated": "status-drifted",
    "failed_verification": "status-drifted",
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

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Datapi SelfHeal Console — {org_id}</title>
  <style>
    :root {{
      --bg: #09090b;
      --surface: #111114;
      --surface-alt: #18181b;
      --border: rgba(255, 255, 255, 0.09);
      --text: #fafafa;
      --muted: #a1a1aa;
      --accent: #6366f1;
      --ok-bg: rgba(16, 185, 129, 0.14);
      --ok-fg: #34d399;
      --warn-bg: rgba(245, 158, 11, 0.16);
      --warn-fg: #fbbf24;
      --pr-bg: rgba(99, 102, 241, 0.16);
      --pr-fg: #818cf8;
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: #fafafa;
        --surface: #ffffff;
        --surface-alt: #f4f4f5;
        --border: rgba(9, 9, 11, 0.1);
        --text: #09090b;
        --muted: #71717a;
        --accent: #4f46e5;
        --ok-bg: rgba(16, 185, 129, 0.12);
        --ok-fg: #059669;
        --warn-bg: rgba(245, 158, 11, 0.14);
        --warn-fg: #d97706;
        --pr-bg: rgba(79, 70, 229, 0.12);
        --pr-fg: #4f46e5;
      }}
    }}
    .pr-link {{ color: var(--pr-fg); text-decoration: none; }}
    .pr-link:hover {{ text-decoration: underline; }}
    .card-value, .mono {{ font-variant-numeric: tabular-nums; }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .container {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 2rem 1.25rem 3rem;
    }}
    .header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 1rem;
      padding-bottom: 1.5rem;
      border-bottom: 1px solid var(--border);
    }}
    .title {{
      margin: 0;
      font-size: 1.5rem;
      font-weight: 700;
      letter-spacing: -0.01em;
    }}
    .subtitle {{
      margin: 0.25rem 0 0;
      color: var(--muted);
      font-size: 0.9rem;
    }}
    .header-meta {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
    }}
    .badge {{
      display: inline-block;
      padding: 0.25rem 0.65rem;
      border-radius: 9999px;
      font-size: 0.75rem;
      font-weight: 600;
      letter-spacing: 0.03em;
      text-transform: uppercase;
    }}
    .badge-plan {{
      background: rgba(56, 189, 248, 0.18);
      color: var(--accent);
      border: 1px solid rgba(56, 189, 248, 0.35);
    }}
    .status-drifted {{
      background: var(--warn-bg);
      color: var(--warn-fg);
    }}
    .status-ok {{
      background: var(--ok-bg);
      color: var(--ok-fg);
    }}
    .badge-pr {{
      background: var(--pr-bg);
      color: var(--pr-fg);
    }}
    .quota-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 1rem;
      margin: 1.25rem 0 1.5rem;
    }}
    .quota-pill {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.5rem;
      padding: 0.6rem 0.9rem;
      font-size: 0.85rem;
      color: var(--muted);
    }}
    .quota-pill strong {{
      color: var(--text);
      margin-left: 0.35rem;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 1rem;
      margin-bottom: 2rem;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      padding: 1.1rem 1.25rem;
    }}
    .card-label {{
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
    }}
    .card-value {{
      margin-top: 0.4rem;
      font-size: 1.85rem;
      font-weight: 700;
      color: var(--text);
    }}
    .panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      overflow: hidden;
      margin-bottom: 1.5rem;
    }}
    .panel-header {{
      padding: 1rem 1.25rem;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .panel-title {{
      margin: 0;
      font-size: 1rem;
      font-weight: 600;
    }}
    .table-wrap {{
      overflow-x: auto;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.875rem;
    }}
    th, td {{
      text-align: left;
      padding: 0.75rem 1rem;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    th {{
      background: var(--surface-alt);
      color: var(--muted);
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      font-weight: 600;
    }}
    tbody tr:last-child td {{
      border-bottom: none;
    }}
    .mono {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.82rem;
    }}
    .empty-state {{
      text-align: center;
      color: var(--muted);
      padding: 2rem 1rem;
    }}
    .skip-link {{
      position: absolute;
      left: -9999px;
      top: auto;
      width: 1px;
      height: 1px;
      overflow: hidden;
    }}
    .skip-link:focus {{
      position: static;
      width: auto;
      height: auto;
      display: inline-block;
      margin: 0.5rem 1rem;
      padding: 0.4rem 0.75rem;
      background: var(--accent);
      color: #ffffff;
      border-radius: 6px;
      text-decoration: none;
    }}
    :focus-visible {{
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }}
    .action-link {{
      display: inline-block;
      padding: 0.3rem 0.65rem;
      border: 1px solid var(--border);
      border-radius: 6px;
      color: var(--text);
      text-decoration: none;
      font-size: 0.8rem;
      background: var(--surface);
    }}
    .action-link:hover {{
      border-color: var(--accent);
    }}
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <main id="main-content" class="container">
    <header class="header">
      <div>
        <h1 class="title">Datapi SelfHeal Integration Console</h1>
        <p class="subtitle">
          Monitored dependencies, drift events &amp; verified remediation —
          Org: <span class="mono">{org_id}</span>
        </p>
      </div>
      <div class="header-meta">
        <span class="badge badge-plan plan-{plan_slug}">Plan: {plan}</span>
      </div>
    </header>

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

    <section class="panel" aria-label="Monitored Dependencies">
      <div class="panel-header">
        <h2 class="panel-title">Monitored Dependencies</h2>
      </div>
      <div class="table-wrap">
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
      <div class="table-wrap">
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
      <div class="table-wrap">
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
      <div class="table-wrap">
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
      <div class="table-wrap">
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
  <style>
    :root {{
      --bg: #09090b;
      --surface: #111114;
      --surface-alt: #18181b;
      --border: rgba(255, 255, 255, 0.09);
      --text: #fafafa;
      --muted: #a1a1aa;
      --accent: #6366f1;
      --ok-bg: rgba(16, 185, 129, 0.14);
      --ok-fg: #34d399;
      --warn-bg: rgba(245, 158, 11, 0.16);
      --warn-fg: #fbbf24;
      --pr-bg: rgba(99, 102, 241, 0.16);
      --pr-fg: #818cf8;
    }}
    @media (prefers-color-scheme: light) {{
      :root {{
        --bg: #fafafa;
        --surface: #ffffff;
        --surface-alt: #f4f4f5;
        --border: rgba(9, 9, 11, 0.1);
        --text: #09090b;
        --muted: #71717a;
        --accent: #4f46e5;
        --ok-bg: rgba(16, 185, 129, 0.12);
        --ok-fg: #059669;
        --warn-bg: rgba(245, 158, 11, 0.14);
        --warn-fg: #d97706;
        --pr-bg: rgba(79, 70, 229, 0.12);
        --pr-fg: #4f46e5;
      }}
    }}
    .icon {{
      width: 15px;
      height: 15px;
      vertical-align: -2px;
      stroke: currentColor;
      fill: none;
      stroke-width: 1.75;
      stroke-linecap: round;
      stroke-linejoin: round;
    }}
    .pr-link {{ color: var(--pr-fg); text-decoration: none; }}
    .pr-link:hover {{ text-decoration: underline; }}
    .card-value, .mono {{ font-variant-numeric: tabular-nums; }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
    }}
    .container {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 2rem 1.25rem 3rem;
    }}
    .header {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 1rem;
      padding-bottom: 1.5rem;
      border-bottom: 1px solid var(--border);
    }}
    .title {{
      margin: 0;
      font-size: 1.5rem;
      font-weight: 700;
      letter-spacing: -0.01em;
    }}
    .subtitle {{
      margin: 0.25rem 0 0;
      color: var(--muted);
      font-size: 0.9rem;
    }}
    .header-meta {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.75rem;
    }}
    .badge {{
      display: inline-block;
      padding: 0.25rem 0.65rem;
      border-radius: 9999px;
      font-size: 0.75rem;
      font-weight: 600;
      letter-spacing: 0.03em;
      text-transform: uppercase;
    }}
    .badge-plan {{
      background: rgba(56, 189, 248, 0.18);
      color: var(--accent);
      border: 1px solid rgba(56, 189, 248, 0.35);
    }}
    .status-drifted {{
      background: var(--warn-bg);
      color: var(--warn-fg);
    }}
    .status-ok {{
      background: var(--ok-bg);
      color: var(--ok-fg);
    }}
    .badge-pr {{
      background: var(--pr-bg);
      color: var(--pr-fg);
    }}
    .quota-bar {{
      display: flex;
      flex-wrap: wrap;
      gap: 1rem;
      margin: 1.25rem 0 1.5rem;
    }}
    .quota-pill {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.5rem;
      padding: 0.6rem 0.9rem;
      font-size: 0.85rem;
      color: var(--muted);
    }}
    .quota-pill strong {{
      color: var(--text);
      margin-left: 0.35rem;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 1rem;
      margin-bottom: 2rem;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      padding: 1.1rem 1.25rem;
    }}
    .card-label {{
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--muted);
    }}
    .card-value {{
      margin-top: 0.4rem;
      font-size: 1.85rem;
      font-weight: 700;
      color: var(--text);
    }}
    .panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 0.75rem;
      overflow: hidden;
    }}
    .panel-header {{
      padding: 1rem 1.25rem;
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
    }}
    .panel-title {{
      margin: 0;
      font-size: 1rem;
      font-weight: 600;
    }}
    .table-wrap {{
      overflow-x: auto;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.875rem;
    }}
    th, td {{
      text-align: left;
      padding: 0.75rem 1rem;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    th {{
      background: var(--surface-alt);
      color: var(--muted);
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      font-weight: 600;
    }}
    tbody tr:last-child td {{
      border-bottom: none;
    }}
    .mono {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      font-size: 0.82rem;
    }}
    .empty-state {{
      text-align: center;
      color: var(--muted);
      padding: 2rem 1rem;
    }}
    .skip-link {{
      position: absolute;
      left: -9999px;
      top: auto;
      width: 1px;
      height: 1px;
      overflow: hidden;
    }}
    .skip-link:focus {{
      position: static;
      width: auto;
      height: auto;
      display: inline-block;
      margin: 0.5rem 1rem;
      padding: 0.4rem 0.75rem;
      background: var(--accent);
      color: #ffffff;
      border-radius: 6px;
      text-decoration: none;
    }}
    :focus-visible {{
      outline: 2px solid var(--accent);
      outline-offset: 2px;
    }}
    .action-link {{
      display: inline-block;
      padding: 0.3rem 0.65rem;
      border: 1px solid var(--border);
      border-radius: 6px;
      color: var(--text);
      text-decoration: none;
      font-size: 0.8rem;
      background: var(--surface);
    }}
    .action-link:hover {{
      border-color: var(--accent);
    }}
    .filter-bar {{
      display: flex;
      gap: 0.4rem;
      flex-wrap: wrap;
    }}
    .filter-link {{
      padding: 0.2rem 0.55rem;
      border-radius: 999px;
      border: 1px solid var(--border);
      color: var(--muted);
      text-decoration: none;
      font-size: 0.75rem;
    }}
    .filter-link[aria-current="page"] {{
      border-color: var(--accent);
      color: var(--text);
      background: var(--pr-bg);
    }}
  </style>
</head>
<body>
  <a class="skip-link" href="#main-content">Skip to main content</a>
  <main id="main-content" class="container">
    <header class="header">
      <div>
        <h1 class="title">Datapi SelfHeal Drift Console</h1>
        <p class="subtitle">
          Zero-PII Schema Drift Telemetry &amp; Verified Remediation —
          Org: <span class="mono">{org_id}</span>
        </p>
      </div>
      <div class="header-meta">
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
    </header>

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
      <div class="table-wrap">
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
