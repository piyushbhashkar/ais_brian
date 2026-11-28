#!/usr/bin/env bash
# Deploys Campaign Studio into the workspace of one bundle target, from prerequisite checks to a health check.
# Every step is idempotent, so a rerun after a failure picks up where the last run stopped. See RUNBOOK.md.
#
#   scripts/bootstrap.sh [--dry-run] [--no-genie] <profile> <target>
#
# --dry-run  runs only the read-only checks and prints every other command with its resolved values.
# --no-genie skips the Genie space; the Ask page then reports that Genie is not set up.
set -euo pipefail

usage() { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }
DRY=0
GENIE=1
args=()
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    --no-genie) GENIE=0 ;;
    -h|--help) usage ;;
    -*) echo "unknown flag $a" >&2; usage 2 ;;
    *) args+=("$a") ;;
  esac
done
[[ ${#args[@]} == 2 ]] || usage 2
PROFILE="${args[0]}"
TARGET="${args[1]}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export MLFLOW_DISABLE_AGENT_HINT=1
MIN_CLI=1.27.0
OVERRIDES="$ROOT/.databricks/bundle/$TARGET/variable-overrides.json"
STARTED=$SECONDS
FAILS=0

say() { printf '%s\n' "$*"; }
step() { printf '\n== %s  (%ss elapsed)\n' "$*" "$((SECONDS - STARTED))"; }
check() {  # check <PASS|FAIL|INFO|WARN> <what> <detail>
  printf '%-5s %-34s %s\n' "$1" "$2" "$3"
  if [[ "$1" == FAIL ]]; then FAILS=$((FAILS + 1)); fi
}
show() { printf '+ %s\n' "$(printf '%q ' "$@")"; }
run() {  # prints the command with its resolved values, then runs it unless --dry-run
  show "$@"
  if [[ $DRY == 1 ]]; then return 0; fi
  "$@"
}
q() { "$@" >/dev/null 2>&1; }  # true when a read-only command succeeds
bundle() { databricks bundle "$@" -t "$TARGET" -p "$PROFILE"; }
resolve() { CFG=$(bundle validate -o json 2>/dev/null); }
var() { jq -r --arg k "$1" '.variables[$k].value // empty' <<<"$CFG"; }
set_override() {  # set_override <variable> <value>: stored where the CLI reads it for every command on this target
  mkdir -p "$(dirname "$OVERRIDES")"
  local current='{}'
  if [[ -s "$OVERRIDES" ]]; then current=$(cat "$OVERRIDES"); fi
  jq --arg k "$1" --arg v "$2" '. + {($k): $v}' <<<"$current" >"$OVERRIDES.tmp" && mv "$OVERRIDES.tmp" "$OVERRIDES"
  say "wrote $1=$2 to $OVERRIDES"
}

step "Prerequisites (read-only)"
for tool in databricks jq uv python3; do
  if command -v "$tool" >/dev/null; then check PASS "tool $tool" "$(command -v "$tool")"; else check FAIL "tool $tool" "not on PATH"; fi
done
cli=$(databricks --version | grep -oE '[0-9]+\.[0-9]+\.[0-9]+' | head -1)
if [[ "$(printf '%s\n%s\n' "$MIN_CLI" "$cli" | sort -V | head -1)" == "$MIN_CLI" ]]; then
  check PASS "Databricks CLI >= $MIN_CLI" "v$cli"
else
  check FAIL "Databricks CLI >= $MIN_CLI" "v$cli; upgrade: brew upgrade databricks, or see docs.databricks.com/dev-tools/cli/install"
fi
if ! me=$(databricks current-user me -p "$PROFILE" -o json 2>&1); then
  check FAIL "auth profile $PROFILE" "${me:0:200}; run: databricks auth login --profile $PROFILE"
  say "cannot continue without a working profile"; exit 1
fi
auth_type=$(databricks auth describe -p "$PROFILE" -o json 2>/dev/null | jq -r '.details.auth_type // "unknown"' || true)
check PASS "auth profile $PROFILE" "$(jq -r .userName <<<"$me"), auth type $auth_type"
if [[ "$auth_type" == pat ]]; then
  check WARN "OAuth for the health check" "apps reject PATs; the app checks will be SKIPPED. Use: databricks auth login --profile $PROFILE"
fi
if ! out=$(bundle validate --strict 2>&1); then
  check FAIL "bundle validate --strict" "$(tail -5 <<<"$out")"
  say "fix targets/$TARGET.yml first"; exit 1
fi
check PASS "bundle validate --strict" "target $TARGET"
resolve
CATALOG=$(var catalog); SCHEMA=$(var schema); WAREHOUSE=$(var warehouse_id)
APP=$(var app_name); AGENT_APP=$(var agent_app_name); SUFFIX=$(var name_suffix)
PROJECT=$(var lakebase_project); BRANCH=$(var lakebase_branch); LB_SCHEMA=$(var lakebase_schema)
OFFERS_SCHEMA=$(var offers_schema); HISTORY_SCHEMA=$(var history_schema); FUNCTION_SCHEMA=$(var uc_function_schema)
NBO_SCHEMA=$(var nbo_schema); EXPERIMENT_NAME=$(var experiment_name); EXPERIMENT_ID=$(var experiment_id)
HOST=$(jq -r .workspace.host <<<"$CFG")
say "target $TARGET on $HOST"
say "  catalog $CATALOG, schema $SCHEMA, warehouse $WAREHOUSE, apps $APP and $AGENT_APP, name suffix $SUFFIX"
say "  Lakebase project $PROJECT branch $BRANCH, Postgres schema $LB_SCHEMA, offers schema $OFFERS_SCHEMA"
say "  CDF history schema $HISTORY_SCHEMA, agent function schema $FUNCTION_SCHEMA, NBO schema $NBO_SCHEMA"
say "  trace experiment $EXPERIMENT_NAME (id ${EXPERIMENT_ID:-not created yet})"

if q databricks catalogs get "$CATALOG" -p "$PROFILE"; then
  check PASS "catalog $CATALOG" "exists (bootstrap never creates a catalog)"
else
  check FAIL "catalog $CATALOG" "not found or not visible; set var catalog to an existing catalog"
fi
if q databricks schemas get "$CATALOG.$SCHEMA" -p "$PROFILE"; then
  check PASS "schema $CATALOG.$SCHEMA" "exists"
else
  privs=$(databricks grants get-effective catalog "$CATALOG" --principal "$(jq -r .userName <<<"$me")" -p "$PROFILE" -o json 2>/dev/null |
    jq -r '[.privilege_assignments[]?.privileges[]?.privilege] | unique | join(",")' || true)
  if [[ ",$privs," == *",ALL_PRIVILEGES,"* || ",$privs," == *",CREATE_SCHEMA,"* || ",$privs," == *",MANAGE,"* ]]; then
    check PASS "schema $CATALOG.$SCHEMA" "will be created (you hold ${privs:0:60} on the catalog)"
  else
    check FAIL "schema $CATALOG.$SCHEMA" "missing, and you lack CREATE SCHEMA on $CATALOG (have: ${privs:-none})"
  fi
fi
if wh=$(databricks warehouses get "$WAREHOUSE" -p "$PROFILE" -o json 2>/dev/null); then
  check PASS "SQL warehouse $WAREHOUSE" "$(jq -r '"\(.name), \(.warehouse_type), serverless \(.enable_serverless_compute), \(.state)"' <<<"$wh")"
else
  check FAIL "SQL warehouse $WAREHOUSE" "not found; pick one from: databricks warehouses list -p $PROFILE"
fi
check INFO "compute" "jobs and pipelines run on serverless compute; the bundle declares no cluster"
for v in copy_model copy_model_fast judge_model image_model image_model_fast agent_model; do
  ep=$(var "$v")
  ready=$(databricks serving-endpoints get "$ep" -p "$PROFILE" -o json 2>/dev/null | jq -r '.state.ready // "UNKNOWN"' || true)
  if [[ "$ready" == READY ]]; then
    check PASS "model $v" "$ep READY"
  else
    check FAIL "model $v" "$ep is ${ready:-missing}; set $v in targets/$TARGET.yml to an endpoint from: databricks serving-endpoints list -p $PROFILE"
  fi
done
if q databricks postgres list-projects -p "$PROFILE"; then
  if q databricks postgres get-project "projects/$PROJECT" -p "$PROFILE"; then
    check PASS "Lakebase" "project $PROJECT exists"
  else
    check PASS "Lakebase" "available; project $PROJECT will be created"
  fi
else
  check FAIL "Lakebase" "databricks postgres list-projects failed; Lakebase Autoscaling must be enabled in the workspace"
fi
if q databricks apps list -p "$PROFILE"; then
  for a in "$APP" "$AGENT_APP"; do
    if (( ${#a} > 30 )); then check FAIL "app name $a" "longer than 30 characters"; fi
    if q databricks apps get "$a" -p "$PROFILE"; then check PASS "app $a" "exists"; else check PASS "app $a" "will be created"; fi
  done
else
  check FAIL "Databricks Apps" "databricks apps list failed; Apps must be enabled in the workspace"
fi
if [[ $GENIE == 1 ]]; then
  if q databricks genie list-spaces -p "$PROFILE"; then
    check PASS "Genie" "available; the space will be created or updated"
  else
    check WARN "Genie" "databricks genie list-spaces failed; skipping the Genie step"
    GENIE=0
  fi
fi
missing_fns=()
for fn in get_segment_overview get_campaign_performance get_offer_effectiveness get_churn_risk_summary get_channel_capacity; do
  q databricks functions get "$CATALOG.$FUNCTION_SCHEMA.$fn" -p "$PROFILE" || missing_fns+=("$fn")
done
if (( ${#missing_fns[@]} == 0 )); then
  check PASS "agent functions" "all five exist in $CATALOG.$FUNCTION_SCHEMA"
else
  check PASS "agent functions" "${#missing_fns[@]} of 5 missing in $CATALOG.$FUNCTION_SCHEMA; scripts/setup_agent_functions.sql creates them"
fi
if [[ -n "$EXPERIMENT_ID" ]]; then
  check INFO "trace experiment" "id $EXPERIMENT_ID set for this target"
elif exp=$(databricks experiments get-by-name "$EXPERIMENT_NAME" -p "$PROFILE" -o json 2>/dev/null); then
  check INFO "trace experiment" "$EXPERIMENT_NAME exists ($(jq -r .experiment.experiment_id <<<"$exp")); setup_traces.py reuses it"
else
  check INFO "trace experiment" "$EXPERIMENT_NAME will be created"
fi
if (( FAILS > 0 )); then
  say "$FAILS prerequisite check(s) failed."
  if [[ $DRY == 0 ]]; then exit 1; fi
fi

SQL_ENV=(env "DATABRICKS_CONFIG_PROFILE=$PROFILE" "DATABRICKS_WAREHOUSE_ID=$WAREHOUSE" "CATALOG=$CATALOG" "SCHEMA=$SCHEMA" "APP=$APP")
VOLUME="dbfs:/Volumes/$CATALOG/$SCHEMA/assets"
LAKEBASE_ARGS=(--profile "$PROFILE" --project "$PROJECT" --branch "$BRANCH" --catalog "$CATALOG" --app "$APP"
  --schema "$LB_SCHEMA" --uc-schema "$SCHEMA" --offers-schema "$OFFERS_SCHEMA")

step "1. UC schema, assets volume and Delta tables"
run "${SQL_ENV[@]}" scripts/setup_uc.sh
for d in offer_drops campaign_results creatives samples; do run databricks fs mkdir "$VOLUME/$d" -p "$PROFILE"; done

step "2. Seed files and the synthetic offer catalog"
run scripts/sync_seed.sh
run databricks fs cp --overwrite data/catalog/ais_offer_catalog_2026W48.xlsx "$VOLUME/offer_drops/ais_offer_catalog_2026W48.xlsx" -p "$PROFILE"
run databricks fs cp --overwrite data/catalog/campaign_results_2026W48.csv "$VOLUME/campaign_results/campaign_results_2026W48.csv" -p "$PROFILE"

step "3. Trace experiment bound to $CATALOG.$SCHEMA.traces_otel_*"
traces_cmd=(env "DATABRICKS_CONFIG_PROFILE=$PROFILE" uv run python scripts/setup_traces.py --catalog "$CATALOG" --schema "$SCHEMA"
  --name "$EXPERIMENT_NAME")
show "${traces_cmd[@]}"
if [[ $DRY == 1 ]]; then
  if [[ -z "$EXPERIMENT_ID" ]]; then say "would write experiment_id=<id printed by setup_traces.py> to $OVERRIDES"; fi
else
  created=$("${traces_cmd[@]}" | tail -1)
  if [[ -z "$EXPERIMENT_ID" ]]; then
    set_override experiment_id "$created"
    resolve
    [[ "$(var experiment_id)" == "$created" ]] || { say "FAIL the bundle does not pick up experiment_id from $OVERRIDES"; exit 1; }
  elif [[ "$EXPERIMENT_ID" != "$created" ]]; then
    say "FAIL targets/$TARGET.yml sets experiment_id $EXPERIMENT_ID but $EXPERIMENT_NAME is $created"; exit 1
  fi
  say "experiment_id $(var experiment_id)"
fi

step "4. Lakebase project and workflow tables (before deploy: the app's postgres resource needs the project)"
run uv run python scripts/setup_lakebase.py "${LAKEBASE_ARGS[@]}"

step "5. Deploy everything except the Campaign Agent (its functions need the pipeline's tables)"
selected=$(jq -r '.resources | to_entries[] | .key as $t | .value | keys[] | "\($t).\(.)"' <<<"$CFG" | grep -vx 'apps.campaign_agent' | paste -sd, -)
run databricks bundle deploy -t "$TARGET" -p "$PROFILE" --auto-approve --select "$selected"

step "6. First offer pipeline update (bronze, silver, gold from the uploaded drop)"
run databricks bundle run offer_catalog -t "$TARGET" -p "$PROFILE"

step "7. Governance tags and app grants"
run "${SQL_ENV[@]}" TAGS_OPTIONAL=1 scripts/run_sql.sh scripts/setup_governance.sql
run "${SQL_ENV[@]}" "NBO_SCHEMA=$NBO_SCHEMA" scripts/grant_app_sp.sh

step "8. Lakebase role and grants for $APP, synced table $OFFERS_SCHEMA.gold_campaign_offers"
run uv run python scripts/setup_lakebase.py "${LAKEBASE_ARGS[@]}"

step "9. Change Data Feed $LB_SCHEMA -> $CATALOG.$HISTORY_SCHEMA (REPLICA IDENTITY FULL first), then the current-state views"
run uv run python scripts/setup_lakebase_cdf.py --profile "$PROFILE" --project "$PROJECT" --branch "$BRANCH" \
  --catalog "$CATALOG" --history-schema "$HISTORY_SCHEMA" --postgres-schema "$LB_SCHEMA"
run databricks bundle run prod_sync -t "$TARGET" -p "$PROFILE"
say "activation views read the Lakebase tables through their _current views"
run "${SQL_ENV[@]}" APP_TABLE_SUFFIX=_current TAGS_OPTIONAL=1 scripts/run_sql.sh scripts/setup_activation.sql

step "10. Campaign Agent functions in $CATALOG.$FUNCTION_SCHEMA"
if (( ${#missing_fns[@]} == 0 )); then
  say "all five exist; nothing to create"
else
  run "${SQL_ENV[@]}" "FUNCTION_SCHEMA=$FUNCTION_SCHEMA" scripts/run_sql.sh scripts/setup_agent_functions.sql
fi

step "11. Genie space for the Ask page"
if [[ $GENIE == 0 ]]; then
  say "SKIPPED (--no-genie or Genie unavailable)"
else
  genie_cmd=(uv run python scripts/setup_genie.py --profile "$PROFILE" --catalog "$CATALOG" --schema "$SCHEMA"
    --warehouse "$WAREHOUSE" --app "$APP" --title "AIS Campaign Studio ($APP)" --app-table-suffix _current)
  show "${genie_cmd[@]}"
  if [[ $DRY == 1 ]]; then
    say "would write genie_space_id=<space_id printed by setup_genie.py> to $OVERRIDES"
  else
    space=$("${genie_cmd[@]}" | tail -1 | jq -r .space_id)
    set_override genie_space_id "$space"
    resolve
  fi
fi

step "12. Full deploy: the Campaign Agent, and GENIE_SPACE_ID for the Studio app"
run databricks bundle deploy -t "$TARGET" -p "$PROFILE" --auto-approve

step "13. Campaign Agent grants"
run env "AGENT_APP=$AGENT_APP" "STUDIO_APP=$APP" "CATALOG=$CATALOG" "SCHEMA=$SCHEMA" "FUNCTION_SCHEMA=$FUNCTION_SCHEMA" \
  "DATABRICKS_WAREHOUSE_ID=$WAREHOUSE" scripts/grant_campaign_agent.sh "$PROFILE"

step "14. Start both apps with the deployed source"
run databricks bundle run campaign_studio -t "$TARGET" -p "$PROFILE"
run databricks bundle run campaign_agent -t "$TARGET" -p "$PROFILE"

step "15. Health check"
health=(uv run python scripts/health_check.py --profile "$PROFILE" --app "$APP" --agent-app "$AGENT_APP")
if [[ $GENIE == 1 ]]; then health+=(--expect-genie); fi
run "${health[@]}"
if [[ $DRY == 1 ]]; then
  say "dry run done in $((SECONDS - STARTED)) s: $FAILS prerequisite check(s) failed, nothing was changed"
  exit $((FAILS > 0 ? 1 : 0))
fi
say "bootstrap done in $((SECONDS - STARTED)) s. Open $(databricks apps get "$APP" -p "$PROFILE" -o json | jq -r .url)"
