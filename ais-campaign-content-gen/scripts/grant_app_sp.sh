#!/usr/bin/env bash
# Grants the Campaign Studio app's service principal the UC privileges it needs in $CATALOG.$SCHEMA. GRANT is
# idempotent, so reruns are safe. CAN_EDIT on the trace experiment and MODIFY on the traces_otel_* tables come from the
# app's resources in resources/app.yml. The NBO tables in $NBO_SCHEMA are optional and skipped when absent.
#   DATABRICKS_CONFIG_PROFILE=<p> DATABRICKS_WAREHOUSE_ID=<id> CATALOG=<c> SCHEMA=<s> APP=<app_name> [NBO_SCHEMA=curated] \
#     scripts/grant_app_sp.sh
set -euo pipefail
PROFILE="${DATABRICKS_CONFIG_PROFILE:?set DATABRICKS_CONFIG_PROFILE}"
WAREHOUSE="${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID}"
C="${CATALOG:?set CATALOG}"
S="${SCHEMA:?set SCHEMA}"
N="${NBO_SCHEMA:-curated}"
SP=$(databricks apps get "${APP:?set APP}" --profile "$PROFILE" -o json | jq -r .service_principal_client_id)
grants=(
  "GRANT USE CATALOG ON CATALOG $C TO \`$SP\`"
  "GRANT USE SCHEMA, SELECT, MODIFY ON SCHEMA $C.$S TO \`$SP\`"
  "GRANT READ VOLUME, WRITE VOLUME ON VOLUME $C.$S.assets TO \`$SP\`"
)
if databricks schemas get "$C.$N" --profile "$PROFILE" >/dev/null 2>&1; then
  grants+=("GRANT USE SCHEMA ON SCHEMA $C.$N TO \`$SP\`")
  for t in curated_product_offering nbo_rankings segment_analytics; do
    if databricks tables exists "$C.$N.$t" --profile "$PROFILE" -o json 2>/dev/null | jq -e '.table_exists' >/dev/null; then
      grants+=("GRANT SELECT ON TABLE $C.$N.$t TO \`$SP\`")
    else
      echo "skip: $C.$N.$t does not exist (the NBO offer screen stays empty)"
    fi
  done
else
  echo "skip: schema $C.$N does not exist (the NBO offer screen stays empty)"
fi
for stmt in "${grants[@]}"; do
  echo "$stmt"
  databricks experimental aitools tools query "$stmt" --profile "$PROFILE" --warehouse "$WAREHOUSE" -o json </dev/null >/dev/null
done
