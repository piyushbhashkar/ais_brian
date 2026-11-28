"""Which Lakebase tables reach Unity Catalog, and the SQL that turns a Change Data Feed history table into current state.

Postgres schema var.lakebase_schema streams through the CDF config into `<catalog>.<history_schema>` (var.history_schema)
as `lb_<table>_history`. `history` below is that `<catalog>.<history_schema>` prefix. The prod_sync pipeline publishes one
`<table>_current` materialized view per table into var.schema. The suffix keeps clear of the Delta tables
(`campaign_briefs`, `comm_plans`, `creatives`) that already use the bare names there.

Table names and keys follow `app/campaign_core/migrations.py`.
"""
from __future__ import annotations

SYNCED_TABLES: dict[str, tuple[str, ...]] = {
    "campaign_briefs": ("brief_id",),
    "comm_plans": ("brief_id", "message_id"),
    "creatives": ("creative_id",),
    "generation_log": ("run_id",),
    "templates": ("template_id",),
    "template_versions": ("template_id", "version"),
    "segment_bindings": ("binding_id",),
    "runs": ("run_key",),
    "run_events": ("id",),
    "approvals": ("id",),
}

CDC_COLUMNS = ("_pg_change_type", "_pg_lsn", "_pg_xid", "_timestamp", "_sort_by")


def history_table(history: str, table: str) -> str:
    return f"{history}.lb_{table}_history"


def current_view_name(table: str) -> str:
    return f"{table}_current"


def current_state_sql(history: str, table: str, keys: tuple[str, ...]) -> str:
    """Latest change per key, deletes dropped. Ordering by (_pg_lsn, _sort_by): two changes to one key inside one
    transaction share a commit LSN, and _sort_by orders them."""
    if not keys:
        raise ValueError(f"{table}: a current-state view needs at least one key column")
    partition = ", ".join(f"`{k}`" for k in keys)
    return (
        f"SELECT * EXCEPT (_rn, {', '.join(CDC_COLUMNS)}), _timestamp AS _synced_at\n"
        f"FROM (\n"
        f"  SELECT *, ROW_NUMBER() OVER (PARTITION BY {partition} ORDER BY _pg_lsn DESC, _sort_by DESC) AS _rn\n"
        f"  FROM {history_table(history, table)}\n"
        f"  WHERE _pg_change_type IN ('insert', 'update_postimage', 'delete')\n"
        f")\n"
        f"WHERE _rn = 1 AND _pg_change_type != 'delete'"
    )


def cdf_problems(history: str, present: set[str], statuses: dict[str, tuple[str, str | None]]) -> list[str]:
    """Synced tables that exist in Postgres but do not stream into the expected history table.

    `statuses` maps postgres_table to (state, uc_table) from list-cdf-statuses. The CDF config judges a table once, when
    it first sees it: a table without REPLICA IDENTITY FULL at that moment stays SKIPPED after a later ALTER. Recreating
    the config re-snapshots, but next to old history tables it writes `lb_<table>_history_1`, so the view would read a
    dead table. Both cases need `--resnapshot`."""
    problems = []
    for table in sorted(present & SYNCED_TABLES.keys()):
        state, uc_table = statuses.get(table, ("missing", None))
        if state != "CDF_STATE_STREAMING":
            problems.append(f"{table}: {state}")
        elif uc_table != history_table(history, table):
            problems.append(f"{table}: streams into {uc_table}, expected {history_table(history, table)}")
    return problems
