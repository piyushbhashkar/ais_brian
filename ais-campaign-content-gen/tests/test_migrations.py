"""Versioned DDL (campaign_core.migrations) on the SQLite stand-in, and on real Postgres when LAKEBASE_TEST_DSN is set."""
import os
import sys
import threading
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from campaign_core import lakebase, migrations  # noqa: E402

PG_DSN = os.getenv("LAKEBASE_TEST_DSN")
needs_pg = pytest.mark.skipif(not PG_DSN, reason="set LAKEBASE_TEST_DSN to a Postgres conninfo to run against Postgres")


def tables(backend) -> set[str]:
    if backend.dialect == "postgres":
        return {r["tablename"] for r in backend.run("SELECT tablename FROM pg_tables WHERE schemaname = %s",
                                                     (backend.schema,))}
    return {r["name"] for r in backend.run("SELECT name FROM sqlite_master WHERE type = 'table'")}


EXPECTED = {"schema_migrations", "comments", "status_events", "asset_versions", "guardrails_config", "style_kits",
            "campaign_results", "campaign_briefs", "comm_plans", "creatives", "generation_log", "templates",
            "template_versions", "segment_bindings", "runs", "run_events", "approvals"}


def test_apply_creates_every_table_and_records_each_version_once(tmp_path):
    db = lakebase._Sqlite(tmp_path / "db.sqlite")
    assert migrations.apply(db) == [1, 2, 3]
    assert EXPECTED <= tables(db)
    assert migrations.apply(db) == [], "a second apply finds nothing to do"
    assert migrations.applied_versions(db) == {1, 2, 3}


def test_a_schema_made_before_versioning_is_adopted_without_losing_rows(tmp_path):
    db = lakebase._Sqlite(tmp_path / "db.sqlite")
    with db.transaction() as tx:
        for statement in migrations.REVIEW_TABLES.statements:
            tx.run(migrations.render(statement, "sqlite"))
        tx.run("INSERT INTO comments (brief_id, target, author, body, created_at) VALUES ('b', 'plan', 'a', 'kept', 'now')")
    assert migrations.apply(db) == [1, 2, 3]
    assert db.run("SELECT body FROM comments") == [{"body": "kept"}]


def test_a_failed_migration_records_nothing_and_the_next_apply_finishes(tmp_path, monkeypatch):
    db = lakebase._Sqlite(tmp_path / "db.sqlite")
    broken = migrations.Migration(3, "broken", ("CREATE TABLE IF NOT EXISTS half_done (x INTEGER)", "NOT SQL"))
    monkeypatch.setattr(migrations, "MIGRATIONS", (migrations.REVIEW_TABLES, migrations.STORE_TABLES, broken))
    with pytest.raises(Exception):
        migrations.apply(db)
    assert migrations.applied_versions(db) == set()
    assert "half_done" not in tables(db), "the whole apply rolled back"
    monkeypatch.setattr(migrations, "MIGRATIONS", (migrations.REVIEW_TABLES, migrations.STORE_TABLES,
                                                   migrations.DOMAIN_TABLES))
    assert migrations.apply(db) == [1, 2, 3]


@needs_pg
def test_postgres_apply_is_idempotent_and_safe_when_instances_start_together():
    schema = f"mig_test_{uuid.uuid4().hex[:8]}"
    backends = [lakebase._Postgres(dsn=PG_DSN, schema=schema) for _ in range(4)]
    try:
        results: list[list[int]] = []
        threads = [threading.Thread(target=lambda b=b: results.append(migrations.apply(b))) for b in backends]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(results, key=len) == [[], [], [], [1, 2, 3]], "exactly one instance ran the DDL"
        assert EXPECTED <= tables(backends[0])
    finally:
        backends[0].run(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
