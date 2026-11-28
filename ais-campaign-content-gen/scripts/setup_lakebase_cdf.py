"""Idempotent setup for the Lakebase Change Data Feed from a Postgres schema into Unity Catalog.

    uv run python scripts/setup_lakebase_cdf.py --profile <p> --project <lakebase_project> --catalog <catalog>
        --history-schema <history_schema> --postgres-schema <lakebase_schema> [--branch production] [--resnapshot]

scripts/bootstrap.sh passes the target's bundle variables.

1. UC schema <catalog>.<history-schema> for the `lb_<table>_history` tables.
2. REPLICA IDENTITY FULL on every synced table (pipelines/prod_sync/sync_tables.py) that exists in Postgres.
3. CDF config named after the Postgres schema on the branch's databricks_postgres database.
4. A per-table status check. A table the config skipped, or one streaming under a `_1` name, exits 1.
   `--resnapshot` repairs both: it deletes the config, drops the history tables, and recreates the config, which
   snapshots every table again. History before that point is lost; current state is not.

Rerun after the data layer creates or alters tables. Tables created later with REPLICA IDENTITY FULL in the same
transaction as CREATE TABLE stream without a rerun.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipelines" / "prod_sync"))

from sync_tables import SYNCED_TABLES, cdf_problems  # noqa: E402

BRANCH = CATALOG = HISTORY_SCHEMA = POSTGRES_SCHEMA = CONFIG_ID = ""


def step(msg: str) -> None:
    print(f"[setup_lakebase_cdf] {msg}", flush=True)


def connect(w):
    import psycopg

    ep = next(e for e in w.postgres.list_endpoints(parent=BRANCH) if str(e.status.endpoint_type).endswith("READ_WRITE"))
    token = w.postgres.generate_database_credential(endpoint=ep.name).token
    return psycopg.connect(host=ep.status.hosts.host, dbname="databricks_postgres", user=w.current_user.me().user_name,
                           password=token, sslmode="require", autocommit=True)


def database_path(w) -> str:
    for db in w.postgres.list_databases(parent=BRANCH):
        if db.status and db.status.postgres_database == "databricks_postgres":
            return db.name
    raise RuntimeError(f"no databricks_postgres database on {BRANCH}")


def ensure_uc_schema(w) -> None:
    if any(s.name == HISTORY_SCHEMA for s in w.schemas.list(catalog_name=CATALOG)):
        step(f"UC schema {CATALOG}.{HISTORY_SCHEMA} exists")
        return
    w.schemas.create(name=HISTORY_SCHEMA, catalog_name=CATALOG,
                     comment=f"Lakebase Change Data Feed history tables from Postgres schema {POSTGRES_SCHEMA}")
    step(f"created UC schema {CATALOG}.{HISTORY_SCHEMA}")


def ensure_replica_identity(conn) -> set[str]:
    rows = conn.execute(
        "SELECT c.relname, c.relreplident FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "WHERE n.nspname = %s AND c.relkind = 'r' AND c.relname = ANY(%s)",
        (POSTGRES_SCHEMA, list(SYNCED_TABLES))).fetchall()
    for table, ident in rows:
        if ident != "f":
            conn.execute(f'ALTER TABLE {POSTGRES_SCHEMA}."{table}" REPLICA IDENTITY FULL')
            step(f"set REPLICA IDENTITY FULL on {POSTGRES_SCHEMA}.{table}")
    present = {r[0] for r in rows}
    missing = sorted(SYNCED_TABLES.keys() - present)
    step(f"{len(present)} synced tables in Postgres; not created yet: {', '.join(missing) or 'none'}")
    return present


def get_config(w, db: str):
    from databricks.sdk.errors import NotFound

    try:
        return w.postgres.get_cdf_config(name=f"{db}/cdf-configs/{CONFIG_ID}")
    except NotFound:
        return None


def create_config(w, db: str) -> None:
    from databricks.sdk.service.postgres import CdfConfig

    w.postgres.create_cdf_config(parent=db, cdf_config_id=CONFIG_ID, cdf_config=CdfConfig(
        catalog=CATALOG, schema=HISTORY_SCHEMA, postgres_schema=POSTGRES_SCHEMA)).wait()
    step(f"created CDF config {CONFIG_ID}: {POSTGRES_SCHEMA} -> {CATALOG}.{HISTORY_SCHEMA}")


def ensure_config(w, db: str) -> None:
    cfg = get_config(w, db)
    if cfg is None:
        create_config(w, db)
        return
    target = (cfg.catalog, cfg.schema, cfg.postgres_schema)
    if target != (CATALOG, HISTORY_SCHEMA, POSTGRES_SCHEMA):
        raise RuntimeError(f"CDF config {CONFIG_ID} replicates {target}; configs are immutable, delete it by hand")
    step(f"CDF config {CONFIG_ID} exists")


def statuses(w, db: str) -> dict[str, tuple[str, str | None]]:
    from databricks.sdk.errors import NotFound

    try:
        found = w.postgres.list_cdf_statuses(parent=f"{db}/cdf-configs/{CONFIG_ID}")
        return {s.postgres_table: (s.state.value if s.state else "unknown", s.uc_table) for s in found}
    except NotFound:
        return {}


# A table takes its initial snapshot before it streams; that state is progress, not a failure.
SETTLING = {"CDF_STATE_SNAPSHOTTING", "unknown"}


def wait_for_statuses(w, db: str, present: set[str], timeout_s: int = 600) -> dict[str, tuple[str, str | None]]:
    deadline = time.time() + timeout_s
    while True:
        found = statuses(w, db)
        settled = present <= found.keys() and not any(found[t][0] in SETTLING for t in present)
        if settled or time.time() > deadline:
            return found
        time.sleep(5)


def resnapshot(w, db: str) -> None:
    from databricks.sdk.errors import NotFound

    if get_config(w, db) is not None:
        w.postgres.delete_cdf_config(name=f"{db}/cdf-configs/{CONFIG_ID}").wait()
        step(f"deleted CDF config {CONFIG_ID}")
    for t in w.tables.list(catalog_name=CATALOG, schema_name=HISTORY_SCHEMA):
        if t.name.startswith("lb_") and "_history" in t.name:
            try:
                w.tables.delete(full_name=t.full_name)
                step(f"dropped {t.full_name}")
            except NotFound:
                pass
    create_config(w, db)


def main() -> None:
    global BRANCH, CATALOG, HISTORY_SCHEMA, POSTGRES_SCHEMA, CONFIG_ID
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True)
    parser.add_argument("--project", required=True, help="Lakebase project id")
    parser.add_argument("--branch", default="production", help="branch id in the project")
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--history-schema", required=True, help="UC schema for lb_<table>_history")
    parser.add_argument("--postgres-schema", required=True, help="Postgres schema to replicate; also the config id")
    parser.add_argument("--resnapshot", action="store_true", help="drop the history tables and snapshot every table again")
    args = parser.parse_args()
    BRANCH = f"projects/{args.project}/branches/{args.branch}"
    CATALOG, HISTORY_SCHEMA = args.catalog, args.history_schema
    POSTGRES_SCHEMA = CONFIG_ID = args.postgres_schema
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=args.profile)
    db = database_path(w)
    ensure_uc_schema(w)
    with connect(w) as conn:
        conn.execute(f"CREATE SCHEMA IF NOT EXISTS {POSTGRES_SCHEMA}")
        present = ensure_replica_identity(conn)
    if args.resnapshot:
        resnapshot(w, db)
    else:
        ensure_config(w, db)
    found = wait_for_statuses(w, db, present)
    for table in sorted(present):
        state, uc_table = found.get(table, ("missing", None))
        step(f"{table}: {state} -> {uc_table}")
    problems = cdf_problems(f"{CATALOG}.{HISTORY_SCHEMA}", present, found)
    if problems:
        for p in problems:
            step(f"NOT SYNCING {p}")
        step("rerun with --resnapshot to snapshot these tables again")
        sys.exit(1)
    step("done")


if __name__ == "__main__":
    main()
