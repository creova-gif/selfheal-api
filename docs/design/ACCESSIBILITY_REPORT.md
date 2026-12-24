# Accessibility Report — WCAG 2.2 AA

Target: WCAG 2.2 Level AA. Method: manual code review of every render path +
HTTP-level verification. No automated axe/Lighthouse harness exists in the
repo (see RI-2); findings below are from source inspection.

## Per-criterion status

| Criterion | Status | Evidence / notes |
|---|---|---|
| 1.3.1 Info & relationships | Pass | `<main>`, `<nav aria-label>`, `<header>`/`<footer>` landmarks on marketing page; `<main id="main-content">` on onboarding/sign-in; semantic `<table>` + `th scope="col"` in consoles |
| 1.4.3 Contrast (AA) | Pass | Eyebrow fixed `--accent` → `--accent-ink` (~4.5:1+). Remaining `--muted` usages are ≥12px or large-text contexts; amber accent reserved for borders/fills with dark text |
| 1.4.4 Resize text | Pass | Fluid layouts (`auto-fit` grids, `flex-wrap`), `rem`-relative sizing, viewport meta present on all pages |
| 1.4.10 Reflow | Pass | Tables scroll inside `.table-wrap` (now `tabindex="0"` for keyboard scroll, 2.1.1); grids collapse to single column |
| 2.1.1 Keyboard | Pass | Skip links on all multi-section pages; all interactive elements are native `<a>`/`<button>`/`<input>`; scrollable table regions focusable |
| 2.4.1 Bypass blocks | Pass | `.skip-link` → `#main` (dashboard/console), `#main-content` (onboarding), `#main` (marketing) |
| 2.4.7 Focus visible | Pass | `:focus-visible` outline (`--accent-ink`, 2px/2px offset) in `_DATA_PI_CSS`, marketing page, app-created page |
| 2.5.8 Target size (AA, 2.2) | Pass (min) | Nav links padded to ≥24px effective height; `.filter-link` padding increased; buttons ≥ ~32px. Dense table links remain the tightest targets — accepted for data-dense enterprise UI |
| 3.3.2 Labels | Pass | `label.ob-label` + `for`/`id` on org input and console key input; all other inputs are inside labeled forms or have `aria`-equivalent text |
| 3.3.3 Error suggestion | Pass | Form validation via `required`/`pattern`; server errors rendered as readable pages, not silent failures |
| 4.1.2 Name/role/value | Pass | `role="status" aria-live="polite"` added to install-token region; sign-out is a real link; no ARIA misuse found |
| 1.4.2 Audio control | N/A | No audio |
| Motion | N/A→Pass | No animations/transitions exist in any surface; `prefers-reduced-motion` moot |

## Known gaps (documented, not blocking)

- **RI-1**: `?key=` in URL — credential visible in history; a11y-adjacent
  security issue tracked in the register.
- **RI-2**: No automated axe scan in CI — recommend Playwright + axe when
  browser test budget exists.
- Sign-in page is a single-field form; no password-manager `autocomplete`
  token appropriate for API keys (`autocomplete="off"` intentional).
