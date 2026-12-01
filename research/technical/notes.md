# Technical Research Notes

- Sandbox isolation options for untrusted synthesized code: evaluated in
  `docs/security/sandbox-eval.md` (BoxLite microVM vs rlimit-subprocess;
  decision + re-evaluation triggers).
- RS256 JWT without `cryptography`: vendored pure-Python implementation in
  `src/selfheal_api/github_jwt.py` — preserves the zero-runtime-dep
  constraint; JWKS round-trip tested.
- Stdlib Stripe client in `billing.py`: checkout/portal sessions only;
  webhook signature path is the security boundary.
- SQLite control plane: single-instance posture (D4); Postgres migration is
  the documented scale-out path.
