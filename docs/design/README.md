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
