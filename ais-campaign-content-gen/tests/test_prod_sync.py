import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipelines" / "prod_sync"))

from sync_tables import SYNCED_TABLES, cdf_problems, current_state_sql, history_table  # noqa: E402

STREAMING = "CDF_STATE_STREAMING"
HISTORY = "ais_nbo_demo_catalog.campaign_studio_lb"


def test_current_state_reads_the_history_table_partitioned_by_every_key():
    sql = current_state_sql(HISTORY, "comm_plans", ("brief_id", "message_id"))
    assert "FROM ais_nbo_demo_catalog.campaign_studio_lb.lb_comm_plans_history" in sql
    assert "PARTITION BY `brief_id`, `message_id` ORDER BY _pg_lsn DESC, _sort_by DESC" in sql


def test_current_state_ignores_preimages_and_drops_deleted_keys():
    sql = current_state_sql(HISTORY, "runs", ("run_key",))
    assert "_pg_change_type IN ('insert', 'update_postimage', 'delete')" in sql
    assert "_pg_change_type != 'delete'" in sql


def test_current_state_hides_cdc_columns_but_keeps_sync_time():
    sql = current_state_sql(HISTORY, "runs", ("run_key",))
    assert "EXCEPT (_rn, _pg_change_type, _pg_lsn, _pg_xid, _timestamp, _sort_by), _timestamp AS _synced_at" in sql


def test_current_state_without_keys_is_refused():
    with pytest.raises(ValueError):
        current_state_sql(HISTORY, "runs", ())


def test_every_synced_table_has_a_key():
    assert all(SYNCED_TABLES.values())


def test_streaming_tables_under_expected_names_are_healthy():
    statuses = {t: (STREAMING, history_table(HISTORY, t)) for t in ("runs", "templates")}
    assert cdf_problems(HISTORY, {"runs", "templates"}, statuses) == []


def test_skipped_table_is_a_problem():
    statuses = {"runs": ("CDF_STATE_SKIPPED", None)}
    assert cdf_problems(HISTORY, {"runs"}, statuses) == ["runs: CDF_STATE_SKIPPED"]


def test_table_streaming_under_a_suffixed_name_is_a_problem():
    statuses = {"runs": (STREAMING, history_table(HISTORY, "runs") + "_1")}
    assert cdf_problems(HISTORY, {"runs"}, statuses) == [
        "runs: streams into ais_nbo_demo_catalog.campaign_studio_lb.lb_runs_history_1, "
        "expected ais_nbo_demo_catalog.campaign_studio_lb.lb_runs_history"]


def test_table_without_status_yet_is_a_problem():
    assert cdf_problems(HISTORY, {"runs"}, {}) == ["runs: missing"]


def test_tables_outside_the_registry_or_not_yet_created_are_ignored():
    statuses = {"comments": ("CDF_STATE_SKIPPED", None)}
    assert cdf_problems(HISTORY, {"comments"}, statuses) == []
    assert cdf_problems(HISTORY, set(), statuses) == []
