#!/usr/bin/env bash
# Grants the Campaign Agent app's service principal what resources/campaign_agent.yml cannot declare. Safe to rerun.
#   AGENT_APP=<agent_app_name> STUDIO_APP=<app_name> CATALOG=<c> SCHEMA=<s> FUNCTION_SCHEMA=<uc_function_schema> \
#     DATABRICKS_WAREHOUSE_ID=<id> scripts/grant_campaign_agent.sh <profile>
set -euo pipefail
P="${1:?profile}"
AGENT_APP="${AGENT_APP:?set AGENT_APP}"
STUDIO_APP="${STUDIO_APP:?set STUDIO_APP}"
C="${CATALOG:?set CATALOG}"
S="${SCHEMA:?set SCHEMA}"
F="${FUNCTION_SCHEMA:-$S}"
WAREHOUSE="${DATABRICKS_WAREHOUSE_ID:?set DATABRICKS_WAREHOUSE_ID}"
SP=$(databricks apps get "$AGENT_APP" --profile "$P" -o json | jq -r .service_principal_client_id)
databricks apps update-permissions "$STUDIO_APP" --profile "$P" \
  --json "{\"access_control_list\":[{\"service_principal_name\":\"$SP\",\"permission_level\":\"CAN_USE\"}]}" >/dev/null
grants=("GRANT USE CATALOG ON CATALOG $C TO \`$SP\`" "GRANT USE SCHEMA ON SCHEMA $C.$F TO \`$SP\`"
        "GRANT USE SCHEMA ON SCHEMA $C.$S TO \`$SP\`")
# scripts/setup_agent_functions.sql puts the functions in the deployment schema; they read its pipeline tables.
if [[ "$F" == "$S" ]]; then grants+=("GRANT SELECT ON SCHEMA $C.$S TO \`$SP\`"); fi
for sql in "${grants[@]}"; do
  databricks experimental aitools tools query "$sql" --profile "$P" --warehouse "$WAREHOUSE" -o json </dev/null >/dev/null
done
echo "granted $AGENT_APP ($SP): CAN_USE on $STUDIO_APP, USE CATALOG $C, USE SCHEMA $C.$F and $C.$S"
