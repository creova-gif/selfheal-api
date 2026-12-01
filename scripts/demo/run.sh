#!/usr/bin/env bash
# EXP-21/T21 — one-command SelfHeal E2E demo.
# Usage: scripts/demo/run.sh [--out DIR]
set -euo pipefail
cd "$(dirname "$0")/../.."
exec .venv/bin/python scripts/demo/run_demo.py "$@"
