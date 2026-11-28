"""Idempotent Lakebase setup for Campaign Studio. Safe to rerun; every step checks before it creates.

    uv run python scripts/setup_lakebase.py --profile <p> --project <lakebase_project> --catalog <catalog>
        --app <app_name> --schema <lakebase_schema> --uc-schema <schema> --offers-schema <offers_schema>

scripts/bootstrap.sh runs it twice with the target's bundle variables: before the first deploy (the app's `postgres`
resource needs the project) and after the first pipeline update (the app's role, grants and the synced table).

1. Lakebase Autoscaling project --project (production branch, primary endpoint at 0.5 CU, the smallest
   size, scale-to-zero after 5 minutes).
2. A Postgres role for the app service principal, so grants can name it before the app is redeployed with the
   `postgres` resource (resources/app.yml).
3. Postgres schema --schema (sets LAKEBASE_SCHEMA) with every table in campaign_core.migrations, guardrails seeded with defaults, and
   grants for the app service principal.
4. A Lakebase synced table `<offers-schema>.gold_campaign_offers` (SNAPSHOT) of the UC gold table in --uc-schema,
   registered through the UC schema `<catalog>.<offers-schema>` (a standard catalog, so no CREATE CATALOG is needed).
   The offer pipeline creates the gold table; until it exists this step prints a skip line and the rest of the setup
   still succeeds. It waits up to --sync-wait-s for the first snapshot, then grants the offers schema to the app.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

PROJECT = BRANCH = UC_CATALOG = APP_NAME = UC_SCHEMA = OFFERS_SCHEMA = ""
SYNC_WAIT_S = 600


def step(msg: str) -> None:
    print(f"[setup_lakebase] {msg}", flush=True)


def ensure_project(w) -> None:
    from databricks.sdk.errors import NotFound
    from databricks.sdk.service.postgres import Project, ProjectDefaultEndpointSettings, ProjectSpec

    try:
        w.postgres.get_project(name=f"projects/{PROJECT}")
        step(f"project {PROJECT} exists")
    except NotFound:
        step(f"creating project {PROJECT} at 0.5 CU")
        spec = ProjectSpec(display_name=PROJECT, pg_version=17, default_endpoint_settings=ProjectDefaultEndpointSettings(
            autoscaling_limit_min_cu=0.5, autoscaling_limit_max_cu=0.5))
        w.postgres.create_project(project=Project(spec=spec), project_id=PROJECT).wait()


def primary_endpoint(w):
    for _ in range(60):
        for ep in w.postgres.list_endpoints(parent=BRANCH):
            if ep.status and ep.status.hosts and ep.status.hosts.host:
                return ep
        time.sleep(5)
    raise RuntimeError(f"no endpoint with a host on {BRANCH}")


def ensure_sp_role(w) -> str | None:
    from databricks.sdk.service.postgres import Role, RoleAuthMethod, RoleIdentityType, RoleRoleSpec

    try:
        sp = w.apps.get(APP_NAME).service_principal_client_id
    except Exception as exc:
        step(f"app {APP_NAME} not found ({exc}); skipping service principal grants")
        return None
    existing = {r.status.postgres_role for r in w.postgres.list_roles(parent=BRANCH) if r.status}
    if sp in existing:
        step(f"role for app service principal {sp} exists")
    else:
        step(f"creating role for app service principal {sp}")
        w.postgres.create_role(parent=BRANCH, role_id=f"app-{sp[:8]}", role=Role(spec=RoleRoleSpec(
            identity_type=RoleIdentityType.SERVICE_PRINCIPAL, postgres_role=sp,
            auth_method=RoleAuthMethod.LAKEBASE_OAUTH_V1))).wait()
    return sp


def ensure_schema(endpoint_name: str, sp: str | None) -> None:
    os.environ.pop("STORAGE", None)
    os.environ["LAKEBASE_ENDPOINT"] = endpoint_name
    from campaign_core import lakebase

    db = lakebase.backend()
    step(f"schema {lakebase.APP_SCHEMA} and tables ready")
    step("seeded guardrails from data/guardrails.json" if lakebase.seed_guardrails() else "guardrails config current (or edited by a reviewer; left alone)")
    if sp:
        s = lakebase.APP_SCHEMA
        for sql in (f'GRANT USAGE, CREATE ON SCHEMA {s} TO "{sp}"',
                    f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA {s} TO "{sp}"',
                    f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {s} TO "{sp}"',
                    f'ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "{sp}"',
                    f'ALTER DEFAULT PRIVILEGES IN SCHEMA {s} GRANT USAGE, SELECT ON SEQUENCES TO "{sp}"'):
            db.run(sql)
        step(f"granted {s} to {sp}")


def ensure_synced_offers(w, sp: str | None) -> None:
    from databricks.sdk.errors import NotFound
    from databricks.sdk.service.postgres import (
        NewPipelineSpec,
        SyncedTable,
        SyncedTableSyncedTableSpec,
        SyncedTableSyncedTableSpecSyncedTableSchedulingPolicy as Policy,
    )

    gold = f"{UC_CATALOG}.{UC_SCHEMA}.gold_campaign_offers"
    synced = f"{UC_CATALOG}.{OFFERS_SCHEMA}.gold_campaign_offers"
    try:
        w.tables.get(gold)
    except NotFound:
        step(f"skip synced table: {gold} does not exist yet (Data agent pipeline); rerun after its first update")
        return
    if not any(sc.name == OFFERS_SCHEMA for sc in w.schemas.list(catalog_name=UC_CATALOG)):
        step(f"creating UC schema {UC_CATALOG}.{OFFERS_SCHEMA}")
        w.schemas.create(name=OFFERS_SCHEMA, catalog_name=UC_CATALOG)
    try:
        st = w.postgres.get_synced_table(name=f"synced_tables/{synced}")
        step(f"synced table {synced} exists ({st.status.detailed_state if st.status else 'unknown'})")
    except NotFound:
        step(f"creating synced table {synced} from {gold} (SNAPSHOT)")
        w.postgres.create_synced_table(synced_table_id=synced, synced_table=SyncedTable(spec=SyncedTableSyncedTableSpec(
            source_table_full_name=gold, primary_key_columns=["offer_code", "segment_code"],
            scheduling_policy=Policy.SNAPSHOT, branch=BRANCH, postgres_database="databricks_postgres",
            create_database_objects_if_missing=True,
            new_pipeline_spec=NewPipelineSpec(storage_catalog=UC_CATALOG, storage_schema=UC_SCHEMA))))
        step("synced table requested; waiting for the first snapshot")
    state = wait_online(w, synced)
    step(f"synced table {synced}: {state}")
    if sp:
        from campaign_core import lakebase

        try:
            for sql in (f'GRANT USAGE ON SCHEMA {OFFERS_SCHEMA} TO "{sp}"',
                        f'GRANT SELECT ON ALL TABLES IN SCHEMA {OFFERS_SCHEMA} TO "{sp}"',
                        f'ALTER DEFAULT PRIVILEGES IN SCHEMA {OFFERS_SCHEMA} GRANT SELECT ON TABLES TO "{sp}"'):
                lakebase.backend().run(sql)
            step(f"granted {OFFERS_SCHEMA} to {sp}")
        except Exception as exc:
            step(f"offers grants deferred ({exc.__class__.__name__}: {exc}); rerun once the sync is ONLINE")


def wait_online(w, synced: str) -> str:
    deadline = time.time() + SYNC_WAIT_S
    while True:
        st = w.postgres.get_synced_table(name=f"synced_tables/{synced}")
        state = str(getattr(st.status, "detailed_state", "") or "")
        if "ONLINE" in state or "FAILED" in state or time.time() > deadline:
            return state
        time.sleep(10)


def main() -> None:
    global PROJECT, BRANCH, UC_CATALOG, APP_NAME, UC_SCHEMA, OFFERS_SCHEMA, SYNC_WAIT_S
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True)
    parser.add_argument("--project", required=True, help="Lakebase project id; created when missing")
    parser.add_argument("--branch", default="production", help="branch id in the project")
    parser.add_argument("--catalog", required=True, help="existing UC catalog")
    parser.add_argument("--app", required=True, help="Campaign Studio app whose service principal gets the grants")
    parser.add_argument("--schema", required=True, help="Postgres schema for the workflow tables")
    parser.add_argument("--uc-schema", required=True, help="UC schema holding gold_campaign_offers")
    parser.add_argument("--offers-schema", required=True, help="UC and Postgres schema for the synced offers table")
    parser.add_argument("--sync-wait-s", type=int, default=SYNC_WAIT_S, help="how long to wait for the first snapshot")
    args = parser.parse_args()
    PROJECT, UC_CATALOG, APP_NAME = args.project, args.catalog, args.app
    BRANCH = f"projects/{PROJECT}/branches/{args.branch}"
    UC_SCHEMA, OFFERS_SCHEMA, SYNC_WAIT_S = args.uc_schema, args.offers_schema, args.sync_wait_s
    os.environ.update(LAKEBASE_SCHEMA=args.schema, LAKEBASE_PROJECT=PROJECT, LAKEBASE_BRANCH=BRANCH,
                      DATABRICKS_CONFIG_PROFILE=args.profile)
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=args.profile)
    ensure_project(w)
    ep = primary_endpoint(w)
    step(f"endpoint {ep.name} host {ep.status.hosts.host}")
    sp = ensure_sp_role(w)
    ensure_schema(ep.name, sp)
    ensure_synced_offers(w, sp)
    step("done")


if __name__ == "__main__":
    main()
