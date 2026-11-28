#!/usr/bin/env bash
# Deletes everything scripts/bootstrap.sh created for one target. Never touches the catalog, the warehouse or the
# serving endpoints. Keeps a Lakebase project or UC schema that another target in targets/ also uses.
#
#   scripts/teardown.sh [--dry-run] --yes <profile> <target>
#
# Refuses target dev, the production copy.
set -euo pipefail

usage() { sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
DRY=0
YES=0
args=()
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --yes) YES=1 ;;
    -h|--help) usage ;;
    -*) echo "unknown flag $a" >&2; usage 2 ;;
    *) args+=("$a") ;;
  esac
done
[[ ${#args[@]} == 2 ]] || usage 2
PROFILE="${args[0]}"
TARGET="${args[1]}"
if [[ "$TARGET" == dev ]]; then echo "refusing to tear down dev, the production copy" >&2; exit 1; fi
if [[ $YES == 0 && $DRY == 0 ]]; then echo "pass --yes to delete, or --dry-run to list what would go" >&2; exit 2; fi
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
OVERRIDES="$ROOT/.databricks/bundle/$TARGET/variable-overrides.json"

say() { printf '%s\n' "$*"; }
run() {  # a failed delete (already gone) prints and continues, so a rerun finishes the job
  printf '+ %s\n' "$(printf '%q ' "$@")"
  if [[ $DRY == 1 ]]; then return 0; fi
  "$@" || say "  (failed or already gone; continuing)"
}
cfg() { databricks bundle validate -t "$1" -p "$PROFILE" -o json 2>/dev/null; }
var() { jq -r --arg k "$1" '.variables[$k].value // empty' <<<"$CFG"; }

CFG=$(cfg "$TARGET")
CATALOG=$(var catalog); SCHEMA=$(var schema); WAREHOUSE=$(var warehouse_id); PROJECT=$(var lakebase_project)
BRANCH=$(var lakebase_branch); LB_SCHEMA=$(var lakebase_schema); OFFERS_SCHEMA=$(var offers_schema)
HISTORY_SCHEMA=$(var history_schema); EXPERIMENT_NAME=$(var experiment_name); GENIE_SPACE=$(var genie_space_id)

shared=()
for f in targets/*.yml; do
  other=$(basename "$f" .yml)
  [[ "$other" == "$TARGET" ]] && continue
  o=$(cfg "$other") || continue
  shared+=("$(jq -r '.variables | "project:\(.lakebase_project.value) schema:\(.schema.value) schema:\(.history_schema.value) schema:\(.offers_schema.value)"' <<<"$o")")
done
is_shared() { [[ " ${shared[*]} " == *" $1 "* ]]; }

say "tearing down target $TARGET: catalog $CATALOG, schema $SCHEMA, Lakebase project $PROJECT"
if [[ -n "$GENIE_SPACE" && "$GENIE_SPACE" != none ]]; then
  run databricks genie trash-space "$GENIE_SPACE" -p "$PROFILE"
fi
run databricks bundle destroy -t "$TARGET" -p "$PROFILE" --auto-approve
run databricks postgres delete-synced-table "synced_tables/$CATALOG.$OFFERS_SCHEMA.gold_campaign_offers" -p "$PROFILE"
DB="projects/$PROJECT/branches/$BRANCH/databases/databricks-postgres"
run databricks postgres delete-cdf-config "$DB/cdf-configs/$LB_SCHEMA" -p "$PROFILE"
if is_shared "project:$PROJECT"; then
  say "keeping Lakebase project $PROJECT: another target uses it. Drop Postgres schemas $LB_SCHEMA and $OFFERS_SCHEMA by hand."
else
  run databricks postgres delete-project "projects/$PROJECT" -p "$PROFILE"
fi
for s in "$SCHEMA" "$HISTORY_SCHEMA" "$OFFERS_SCHEMA"; do
  if is_shared "schema:$s"; then say "keeping $CATALOG.$s: another target uses it"; continue; fi
  run databricks experimental aitools tools query "DROP SCHEMA IF EXISTS $CATALOG.$s CASCADE" -p "$PROFILE" --warehouse "$WAREHOUSE" -o json
done
if exp=$(databricks experiments get-by-name "$EXPERIMENT_NAME" -p "$PROFILE" -o json 2>/dev/null); then
  run databricks experiments delete-experiment "$(jq -r .experiment.experiment_id <<<"$exp")" -p "$PROFILE"
fi
run rm -f "$OVERRIDES"
say "teardown of $TARGET finished"
