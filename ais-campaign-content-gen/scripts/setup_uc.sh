#!/usr/bin/env bash
# Creates the schema, volume and tables from jobs/setup_uc.sql in $CATALOG.$SCHEMA. Every statement is IF NOT EXISTS.
#   DATABRICKS_CONFIG_PROFILE=<p> DATABRICKS_WAREHOUSE_ID=<id> CATALOG=<c> SCHEMA=<s> scripts/setup_uc.sh
set -euo pipefail
PROFILE="${DATABRICKS_CONFIG_PROFILE:?set DATABRICKS_CONFIG_PROFILE}"
WAREHOUSE="${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID}"
CATALOG="${CATALOG:?set CATALOG}"
SCHEMA="${SCHEMA:?set SCHEMA}"
SQL="$(dirname "$0")/../jobs/setup_uc.sql"
grep -v '^\s*$' "$SQL" | sed -e "s/\${catalog}/$CATALOG/g" -e "s/\${schema}/$SCHEMA/g" | while IFS= read -r stmt; do
  echo "$stmt"
  databricks experimental aitools tools query "$stmt" --profile "$PROFILE" --warehouse "$WAREHOUSE" -o json </dev/null >/dev/null
done
