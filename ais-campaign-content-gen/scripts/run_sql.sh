#!/usr/bin/env bash
# Runs a templated SQL file statement by statement: fills ${catalog}, ${schema}, ${function_schema}, ${app_sp} (the
# service principal of $APP) and ${app_table_suffix} ($APP_TABLE_SUFFIX: _current when the app stores on Lakebase), drops comment lines, splits on ';'. Files must keep ';' out of string literals.
# With TAGS_OPTIONAL=1 a rejected tag statement (a workspace tag policy can refuse a key or value) prints a WARN line
# and the run continues; any other failed statement stops the run.
#   DATABRICKS_CONFIG_PROFILE=<p> DATABRICKS_WAREHOUSE_ID=<id> CATALOG=<c> SCHEMA=<s> APP=<app_name> \
#     scripts/run_sql.sh scripts/setup_governance.sql
set -euo pipefail
PROFILE="${DATABRICKS_CONFIG_PROFILE:?set DATABRICKS_CONFIG_PROFILE}"
WAREHOUSE="${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID}"
CATALOG="${CATALOG:?set CATALOG}"
SCHEMA="${SCHEMA:?set SCHEMA}"
FUNCTION_SCHEMA="${FUNCTION_SCHEMA:-$SCHEMA}"
APP="${APP:?set APP}"
APP_TABLE_SUFFIX="${APP_TABLE_SUFFIX:-}"
SP=$(databricks apps get "$APP" --profile "$PROFILE" -o json | jq -r .service_principal_client_id)
rejected=0
while IFS= read -r stmt; do
  echo "${stmt:0:120}"
  if ! out=$(databricks experimental aitools tools query "$stmt" --profile "$PROFILE" --warehouse "$WAREHOUSE" -o json </dev/null 2>&1); then
    if [[ "${TAGS_OPTIONAL:-0}" == 1 && "$stmt" == *TAG* ]]; then
      echo "WARN tag rejected: ${out:0:300}"
      rejected=$((rejected + 1))
    else
      echo "$out" >&2
      exit 1
    fi
  fi
done < <(grep -v '^--' "$1" |
  sed -e "s/\${catalog}/$CATALOG/g" -e "s/\${schema}/$SCHEMA/g" -e "s/\${function_schema}/$FUNCTION_SCHEMA/g" -e "s/\${app_sp}/$SP/g" -e "s/\${app_table_suffix}/$APP_TABLE_SUFFIX/g" |
  tr '\n' ' ' | tr ';' '\n' | grep -v '^ *$')
echo "done: $1 ($rejected tag statements rejected)"
