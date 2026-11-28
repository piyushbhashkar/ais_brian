#!/usr/bin/env bash
# Copies the repo's seed data into the app source dir so the deployed app can read it
# (app.py seeds campaign_briefs from app/data/sample_briefs.json; prompts.py reads app/data/golden_messages.json).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$ROOT/app/data"
for f in sample_briefs.json golden_messages.json guardrails.json image_prompt.json; do
  if [[ -f "$ROOT/data/$f" ]]; then cp "$ROOT/data/$f" "$ROOT/app/data/$f"; echo "synced $f"; else echo "missing data/$f (skipped)"; fi
done
