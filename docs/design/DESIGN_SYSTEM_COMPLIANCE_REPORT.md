# Design System Compliance Report

## Source of truth

`docs/design/README.md` + `_DATA_PI_CSS` in `src/selfheal_api/dashboard.py`:
server-rendered HTML, inline CSS, no JS framework, XSS-escaped output,
dark-first palette with light `prefers-color-scheme` override, amber accent
(`--accent` / `--accent-ink`), Instrument Sans + IBM Plex Mono.

## Compliance findings

| Check | Result |
|---|---|
| Token usage (no hardcoded one-off colors in new code) | Pass — all additions use `var(--*)` tokens; favicon SVG uses the brand amber `#e8930c` / ink `#1a1206` as a static asset exception (data-URI cannot reference CSS vars) |
| Shared CSS reuse | Pass — onboarding/sign-in pages import `_DATA_PI_CSS`, `_FONT_LINKS`, `_FAVICON_LINK` from `dashboard.py` rather than duplicating the sheet |
| Component consistency | Pass — sign-in page reuses `.ob-*` onboarding primitives; console sign-out reuses `.action-link` |
| XSS escaping | Pass — all dynamic content still routed through `html.escape`; new sign-in page has no user-controlled interpolation |
| CSP posture | Pass — unchanged; no inline scripts added (existing install-done page script predates this pass) |
| Typography scale | Pass — 11px floor enforced; no sizes below it remain in audited CSS |
| Dark mode | Pass — new elements inherit token-driven colors; `prefers-color-scheme` blocks untouched |
| No new dependencies | Pass — zero JS/CSS frameworks added |

## Extensions made to the system (documented)

- `_FAVICON_LINK` / `_FAVICON_SVG` — new shared token-level constant in
  `dashboard.py`, consumed by console, dashboard, and onboarding renders.
- `.ob-label` — new onboarding form-label class (12px/600/`--ink`), the first
  explicit label style in the system.
- `.skip` (static site) — mirrors the existing `.skip-link` pattern already in
  `_DATA_PI_CSS`.

No competing components, arbitrary styling, or duplicated tokens were
introduced.
