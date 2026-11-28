#!/usr/bin/env bash
# Uploads the Deloitte sample creatives (top-level MMS/PNS folders only, v1/ drafts skipped) to the assets volume.
# Re-running overwrites the same paths, so it is safe to repeat.
set -euo pipefail
SRC="${1:-/tmp/ais_inputs/samples/Campaign Assets}"
PROFILE="${DATABRICKS_CONFIG_PROFILE:-fevm-nbo}"
DEST="dbfs:/Volumes/${CATALOG:-ais_nbo_demo_catalog}/${SCHEMA:-campaign_studio}/assets/samples"
for line in Prepaid Postpaid; do
  for ch in MMS PNS; do
    databricks fs mkdir "$DEST/$line/$ch" --profile "$PROFILE"
    find "$SRC/$line/Images/$ch" -maxdepth 1 -type f \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' \) -print0 |
      while IFS= read -r -d '' f; do
        databricks fs cp --overwrite "$f" "$DEST/$line/$ch/$(basename "$f")" --profile "$PROFILE"
      done
  done
done
databricks fs ls -l "$DEST" --profile "$PROFILE" >/dev/null && echo "samples uploaded to $DEST"
