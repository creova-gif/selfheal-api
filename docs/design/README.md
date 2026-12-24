# Design

UI surfaces are server-rendered HTML with inline CSS (no JS framework, no
build step), XSS-escaped via `html.escape`, CSP `default-src 'none'`.

- `src/selfheal_api/dashboard.py` — `render_dashboard_html` (drift console)
  and `render_console_html` (integration health console, EXP-15).
- Design tokens: dark-first palette with `prefers-color-scheme: light`
  override; indigo accent; status badges (ok / drifted / PR).
- Accessibility: skip link, semantic tables with `scope="col"`, focus-visible
  outlines, responsive grid.

Prior design exploration: `docs/designs/2026-11-30-selfheal-hosted-launch-expansion.md`.

2026-12-24 enterprise UI/UX audit artifacts: `UI_UX_AUDIT_REPORT.md`,
`DESIGN_ISSUE_REGISTER.md`, `DESIGN_REMEDIATION_PLAN.md`,
`DESIGN_SYSTEM_COMPLIANCE_REPORT.md`, `ACCESSIBILITY_REPORT.md`,
`WORKFLOW_VERIFICATION_REPORT.md`, `DESIGN_CHANGELOG.md`,
`TEST_AND_VALIDATION_REPORT.md`.
