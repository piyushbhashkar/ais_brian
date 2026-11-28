"""Current-state materialized views over the Lakebase Change Data Feed history tables, one per synced table.

The pipeline configuration (resources/prod_sync.yml) names where the history tables are. scripts/setup_lakebase_cdf.py
creates every history table before the first pipeline run. Serverless pipelines cannot call spark.catalog.tableExists,
so the views are defined unconditionally.
"""
from pyspark import pipelines as dp

from sync_tables import SYNCED_TABLES, current_state_sql, current_view_name, history_table

HISTORY = f"{spark.conf.get('history_catalog')}.{spark.conf.get('history_schema')}"
POSTGRES_SCHEMA = spark.conf.get("postgres_schema")


def define(table: str, keys: tuple[str, ...]) -> None:
    # Lakebase timestamps without a time zone arrive as TIMESTAMP_NTZ, which Delta accepts only with this feature on.
    @dp.materialized_view(
        name=current_view_name(table),
        table_properties={"delta.feature.timestampNtz": "supported"},
        comment=(f"Current state of Lakebase {POSTGRES_SCHEMA}.{table}, one row per ({', '.join(keys)}), deleted "
                 f"rows removed. Built from {history_table(HISTORY, table)}. _synced_at is when the change reached "
                 f"Unity Catalog."),
    )
    def current():
        return spark.sql(current_state_sql(HISTORY, table, keys))


for _table, _keys in SYNCED_TABLES.items():
    define(_table, _keys)
