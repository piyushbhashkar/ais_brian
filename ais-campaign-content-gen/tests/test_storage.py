import os
import sys
import uuid
from types import SimpleNamespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from campaign_core.models import Issue, ValidationReport  # noqa: E402
from campaign_core.storage import DeltaStore, FQ, LocalStore  # noqa: E402
from test_export import make_plan  # noqa: E402

live = pytest.mark.skipif(os.getenv("LIVE") != "1", reason="set LIVE=1 to write Delta tables on the fevm-nbo warehouse")


def plan_with_every_report_kind(briefs, brief_id="postpaid-seg3-399"):
    plan = make_plan(briefs["postpaid-seg3-399"]).model_copy(update={"brief_id": brief_id})
    creative = plan.creatives[0]
    reports = {
        **plan.reports,
        "PLAN": ValidationReport(passed=True, issues=[Issue(severity="warning", rule="R4", message="delta once")]),
        creative.creative_id: ValidationReport(passed=False, issues=[
            Issue(severity="error", rule="F1", message="wrong GB", field="hero_value", language="en")]),
    }
    return plan.model_copy(update={"reports": reports})


def assert_round_trip(store, plan):
    store.save_plan(plan)
    loaded = store.load_plan(plan.brief_id)
    assert loaded is not None
    assert loaded.reports == plan.reports
    assert {"PLAN", plan.creatives[0].creative_id} <= set(loaded.reports)
    assert [m.message_id for m in loaded.messages] == [m.message_id for m in plan.messages]


def test_local_store_round_trips_plan_and_creative_reports(tmp_path, briefs):
    assert_round_trip(LocalStore(tmp_path), plan_with_every_report_kind(briefs))


@live
def test_delta_store_round_trips_plan_and_creative_reports(briefs):
    store = DeltaStore()
    plan = plan_with_every_report_kind(briefs, brief_id=f"test-roundtrip-{uuid.uuid4().hex[:8]}")
    try:
        assert_round_trip(store, plan)
        trimmed = plan.model_copy(update={"reports": {k: v for k, v in plan.reports.items() if k != "PLAN"}})
        store.save_plan(trimmed)
        assert "PLAN" not in store.load_plan(plan.brief_id).reports, "a later save replaces stale report rows"
    finally:
        for table in ("comm_plans", "creatives"):
            store.query(f"DELETE FROM {FQ}.{table} WHERE brief_id = :b", {"b": plan.brief_id})


class FakeWarehouse:
    """statement_execution stand-in: answers each statement from `outcomes` (an error message or None for success)."""

    def __init__(self, outcomes):
        from databricks.sdk.service.sql import StatementState

        self.outcomes, self.calls, self.State = list(outcomes), [], StatementState

    def execute_statement(self, statement, parameters=None, **_):
        from databricks.sdk.service.sql import ServiceError, StatementStatus

        self.calls.append((statement, [(p.name, p.value) for p in parameters or []]))
        err = self.outcomes.pop(0) if self.outcomes else None
        status = (StatementStatus(state=self.State.FAILED, error=ServiceError(message=err)) if err
                  else StatementStatus(state=self.State.SUCCEEDED))
        return SimpleNamespace(status=status, manifest=None, result=None, statement_id=f"s{len(self.calls)}")


def delta_store(monkeypatch, outcomes):
    from campaign_core import storage

    store = DeltaStore(warehouse_id="w")
    warehouse = FakeWarehouse(outcomes)
    store._client = SimpleNamespace(statement_execution=warehouse)
    sleeps = []
    monkeypatch.setattr(storage.time, "sleep", sleeps.append)
    return store, warehouse, sleeps


CONFLICT = ("[DELTA_CONCURRENT_APPEND] ConcurrentAppendException: Files were added to the root of the table by a "
            "concurrent update. Please try the operation again.")


def test_render_save_retries_a_delta_conflict_with_the_same_statement(monkeypatch, briefs):
    store, warehouse, sleeps = delta_store(monkeypatch, [CONFLICT])
    creative = make_plan(briefs["postpaid-seg3-399"]).creatives[0]
    store.set_rendered_path(creative, "th", "/Volumes/x/th.png")
    assert len(warehouse.calls) == 2
    first, second = warehouse.calls
    assert first[0] == second[0] and dict(first[1]) | {"ts": None} == dict(second[1]) | {"ts": None}
    assert "map_filter" in first[0] and ("lang", "th") in first[1], "the language key is set inside the one MERGE"
    assert len(sleeps) == 1 and 0 <= sleeps[0] <= 0.25


@pytest.mark.parametrize("message", [
    "[DELTA_CONCURRENT_DELETE_READ] ConcurrentDeleteReadException: This transaction attempted to read files",
    "io.delta.exceptions.ConcurrentTransactionException: [DELTA_CONCURRENT_TRANSACTION]",
    "[DELTA_METADATA_CHANGED] MetadataChangedException: The metadata of the Delta table has been changed",
])
def test_every_delta_conflict_kind_is_retried(monkeypatch, briefs, message):
    store, warehouse, _ = delta_store(monkeypatch, [message, message])
    store.upsert_creative(make_plan(briefs["postpaid-seg3-399"]).creatives[0])
    assert len(warehouse.calls) == 3


def test_other_sql_errors_and_endless_conflicts_raise(monkeypatch, briefs):
    from campaign_core.storage import CONFLICT_ATTEMPTS, StorageError

    creative = make_plan(briefs["postpaid-seg3-399"]).creatives[0]
    store, warehouse, sleeps = delta_store(monkeypatch, ["[TABLE_OR_VIEW_NOT_FOUND] creatives"])
    with pytest.raises(StorageError, match="TABLE_OR_VIEW_NOT_FOUND"):
        store.set_rendered_path(creative, "en", "/Volumes/x/en.png")
    assert len(warehouse.calls) == 1 and not sleeps

    store, warehouse, sleeps = delta_store(monkeypatch, [CONFLICT] * 99)
    with pytest.raises(StorageError, match="DELTA_CONCURRENT_APPEND"):
        store.set_rendered_path(creative, "en", "/Volumes/x/en.png")
    assert len(warehouse.calls) == CONFLICT_ATTEMPTS and len(sleeps) == CONFLICT_ATTEMPTS - 1
    assert all(s <= 8 for s in sleeps)
