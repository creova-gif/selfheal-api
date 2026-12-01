# Demo evidence (EXP-21/T21)

Each run of `scripts/demo/run.sh` writes a timestamped bundle here:

- `evidence.json` — full drift report, patch plan, verification result, step log
- `PR.md` — reviewable pull-request description with detection + verification evidence
- `pr.diff` — the exact patch the auto-heal pipeline would open as a draft PR
- `patched_models.py` — patched consumer model source

Latest run:

- [`2026*/`](.) — see the newest timestamped directory for the most recent evidence.
