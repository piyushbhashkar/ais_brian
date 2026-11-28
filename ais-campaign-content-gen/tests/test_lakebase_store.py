"""LakebaseStore (STORAGE=lakebase) on the SQLite stand-in, and on real Postgres when LAKEBASE_TEST_DSN is set.

Each case builds its own store over a fresh database, so writers in different threads behave like separate app
instances: nothing is shared but the rows.
"""
import importlib
import os
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from campaign_core import lakebase, migrations  # noqa: E402
from campaign_core.lakebase_store import LakebaseStore  # noqa: E402
from campaign_core.models import Issue, ValidationReport  # noqa: E402
from campaign_core.storage import LocalStore, StaleWrite  # noqa: E402
from test_export import make_plan  # noqa: E402
from test_storage import assert_round_trip, plan_with_every_report_kind  # noqa: E402

PG_DSN = os.getenv("LAKEBASE_TEST_DSN")
BRIEF = "postpaid-seg3-399"


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(
    not PG_DSN, reason="set LAKEBASE_TEST_DSN to a Postgres conninfo to run against Postgres"))])
def store(request, tmp_path, monkeypatch):
    if request.param == "sqlite":
        db = lakebase._Sqlite(tmp_path / "lakebase.sqlite")
    else:
        db = lakebase._Postgres(dsn=PG_DSN, schema=f"store_test_{uuid.uuid4().hex[:8]}")
    migrations.apply(db)
    monkeypatch.setattr(lakebase, "backend", lambda: db)
    yield LakebaseStore(files=LocalStore(tmp_path / "files"))
    if request.param == "postgres":
        db.run(f"DROP SCHEMA IF EXISTS {db.schema} CASCADE")


def edit(plan, message_id, text):
    return plan.model_copy(update={"messages": [m.model_copy(update={"body_en": text}) if m.message_id == message_id
                                                else m for m in plan.messages]})


def body(plan, message_id):
    return next(m.body_en for m in plan.messages if m.message_id == message_id)


def test_round_trips_plan_reports_order_and_usage(store, briefs):
    plan = plan_with_every_report_kind(briefs)
    assert_round_trip(store, plan)
    loaded = store.load_plan(plan.brief_id)
    assert [c.creative_id for c in loaded.creatives] == [c.creative_id for c in plan.creatives], "plan order kept"
    assert loaded.model_dump() == plan.model_dump()


def test_brief_round_trip_and_a_stale_brief_save_is_refused(store, briefs):
    store.upsert_brief(briefs[BRIEF])
    first, second = store.get_brief(BRIEF), store.get_brief(BRIEF)
    store.upsert_brief(first.model_copy(update={"status": "in_review"}))
    with pytest.raises(StaleWrite):
        store.upsert_brief(second.model_copy(update={"status": "needs_facts"}))
    assert store.get_brief(BRIEF).status == "in_review", "the stale save changed nothing"
    store.upsert_brief(store.get_brief(BRIEF).model_copy(update={"status": "approved"}))
    assert [b.status for b in store.list_briefs()] == ["approved"]


def test_two_writers_editing_different_messages_from_one_read_both_land(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    a, b = store.load_plan(BRIEF), store.load_plan(BRIEF)
    first, second = a.messages[0].message_id, a.messages[1].message_id
    store.save_plan(edit(a, first, "edit A"))
    store.save_plan(edit(b, second, "edit B"))
    stored = store.load_plan(BRIEF)
    assert (body(stored, first), body(stored, second)) == ("edit A", "edit B")


def test_two_writers_editing_the_same_message_from_one_read_the_second_gets_stale_write(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    a, b = store.load_plan(BRIEF), store.load_plan(BRIEF)
    target = a.messages[0].message_id
    store.save_plan(edit(a, target, "first writer"))
    with pytest.raises(StaleWrite):
        store.save_plan(edit(b, target, "second writer"))
    assert body(store.load_plan(BRIEF), target) == "first writer"


def test_a_saved_plan_is_the_base_for_its_next_edit(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    plan = store.load_plan(BRIEF)
    target = plan.messages[0].message_id
    for i in range(3):
        plan = edit(plan, target, f"edit {i}")
        store.save_plan(plan)
    assert body(store.load_plan(BRIEF), target) == "edit 2"


def test_regenerating_replaces_the_plan_and_a_writer_holding_the_old_one_is_refused(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    stale = store.load_plan(BRIEF)
    fresh = make_plan(briefs[BRIEF], tag="v2")
    fresh = fresh.model_copy(update={"messages": fresh.messages[1:], "creatives": fresh.creatives[1:]})
    store.save_plan(fresh)
    stored = store.load_plan(BRIEF)
    assert [m.message_id for m in stored.messages] == [m.message_id for m in fresh.messages], "dropped rows deleted"
    assert len(stored.creatives) == len(fresh.creatives)
    with pytest.raises(StaleWrite):
        store.save_plan(edit(stale, stale.messages[1].message_id, "edited the replaced plan"))


def test_removing_a_message_deletes_its_row_and_a_concurrent_edit_of_it_is_refused(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    a, b = store.load_plan(BRIEF), store.load_plan(BRIEF)
    gone = a.messages[-1].message_id
    store.save_plan(edit(b, gone, "edited"))
    with pytest.raises(StaleWrite):
        store.save_plan(a.model_copy(update={"messages": a.messages[:-1]}))
    store.save_plan(store.load_plan(BRIEF).model_copy(update={"messages": a.messages[:-1]}))
    assert gone not in [m.message_id for m in store.load_plan(BRIEF).messages]


def test_the_plan_level_report_never_conflicts(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    a, b = store.load_plan(BRIEF), store.load_plan(BRIEF)
    warn = ValidationReport(passed=True, issues=[Issue(severity="warning", rule="R4", message="from A")])
    store.save_plan(edit(a, a.messages[0].message_id, "A").model_copy(update={"reports": {**a.reports, "PLAN": warn}}))
    store.save_plan(edit(b, b.messages[1].message_id, "B").model_copy(update={"reports": {**b.reports, "PLAN": warn.model_copy(
        update={"issues": [warn.issues[0].model_copy(update={"message": "from B"})]})}}))
    assert store.load_plan(BRIEF).reports["PLAN"].issues[0].message == "from B", "last writer wins on PLAN"


def test_twenty_concurrent_saves_to_one_brief_lose_nothing(store, briefs):
    """The phase 1 exit check: 20 writers, each its own read-modify-write with retry on 409, all edits survive."""
    store.save_plan(make_plan(briefs[BRIEF]))
    message_ids = [m.message_id for m in store.load_plan(BRIEF).messages]
    refused = []
    start = threading.Barrier(20)

    def writer(i: int) -> None:
        target = message_ids[i % len(message_ids)]
        start.wait()
        while True:
            plan = store.load_plan(BRIEF)
            try:
                store.save_plan(edit(plan, target, f"{body(plan, target)} [w{i}]"))
                return
            except StaleWrite:
                refused.append(i)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    stored = store.load_plan(BRIEF)
    for i in range(20):
        assert f"[w{i}]" in body(stored, message_ids[i % len(message_ids)]), f"writer {i}'s edit was lost"


def test_rendering_languages_in_parallel_keeps_every_path_and_is_not_an_edit(store, briefs):
    store.save_plan(make_plan(briefs[BRIEF]))
    plan = store.load_plan(BRIEF)
    creative = plan.creatives[0]
    threads = [threading.Thread(target=store.set_rendered_path, args=(creative, lang, f"/Volumes/x/{lang}.png"))
               for lang in ("th", "en", "bilingual")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert store.rendered_map(BRIEF)[creative.creative_id] == {
        "th": "/Volumes/x/th.png", "en": "/Volumes/x/en.png", "bilingual": "/Volumes/x/bilingual.png"}
    edited = creative.model_copy(update={"concept": "after render"})
    store.save_plan(plan.model_copy(update={"creatives": [edited, *plan.creatives[1:]]}))
    assert store.get_creative(creative.creative_id).concept == "after render"


def test_single_creative_saves_are_versioned(store, briefs):
    plan = make_plan(briefs[BRIEF])
    store.save_plan(plan)
    a, b = store.get_creative(plan.creatives[0].creative_id), store.get_creative(plan.creatives[0].creative_id)
    store.upsert_creative(a.model_copy(update={"concept": "A"}))
    with pytest.raises(StaleWrite):
        store.upsert_creative(b.model_copy(update={"concept": "B"}))
    assert store.get_creative(a.creative_id).concept == "A"
    extra = plan.creatives[0].model_copy(update={"creative_id": "extra"})
    store.upsert_creative(extra)
    assert store.load_plan(BRIEF).creatives[-1].creative_id == "extra", "an unplanned creative lands last"


def test_generation_log_round_trip(store):
    started = datetime(2026, 11, 20, 1, tzinfo=timezone.utc)
    store.log_run("r1", "generate_plan", BRIEF, "running", started, None, {"progress": "copy", "at": started})
    store.log_run("r1", "generate_plan", BRIEF, "done", started, started, {"progress": "saved"})
    store.log_run("r2", "qa_samples", None, "done", started.replace(hour=2), None, {})
    [only] = store.list_runs(BRIEF, 10)
    assert (only.status, only.finished_at, only.detail) == ("done", started, {"progress": "saved"})
    assert [r.run_id for r in store.list_runs(None, 10)] == ["r2", "r1"]


def test_files_and_warehouse_sql_go_to_the_file_store(store):
    store.write_file("/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/x/a.png", b"png")
    assert store.read_file("/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/x/a.png") == b"png"
    assert store.list_files("/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/x") == [
        "/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/x/a.png"]


def test_a_stale_plan_edit_through_the_api_is_a_409_and_the_retry_succeeds(tmp_path, monkeypatch, briefs):
    monkeypatch.setenv("STORAGE", "lakebase")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("LAKEBASE_SQLITE_PATH", str(tmp_path / "store" / "lakebase.sqlite"))
    from campaign_core import storage

    storage.get_store.cache_clear()
    lakebase.reset()
    app_module = importlib.import_module("app")
    app_module._plans.clear()
    store = storage.get_store()
    store.upsert_brief(briefs[BRIEF])
    store.save_plan(make_plan(briefs[BRIEF]))
    try:
        with TestClient(app_module.app) as http:
            cached = http.get(f"/api/plans/{BRIEF}").json()
            message = cached["messages"][0]
            other_instance = store.load_plan(BRIEF)
            store.save_plan(edit(other_instance, message["message_id"], "saved by another instance"))
            url = f"/api/plans/{BRIEF}/messages/{message['message_id']}"
            res = http.put(url, json={**message, "body_en": "stale edit"})
            assert res.status_code == 409, res.text
            assert body(store.load_plan(BRIEF), message["message_id"]) == "saved by another instance"
            assert http.get(f"/api/plans/{BRIEF}").json()["messages"][0]["body_en"] == "saved by another instance", \
                "the 409 dropped the stale cached plan"
            assert http.put(url, json={**message, "body_en": "retried edit"}).status_code == 200
            assert body(store.load_plan(BRIEF), message["message_id"]) == "retried edit"
    finally:
        storage.get_store.cache_clear()
        lakebase.reset()
        app_module._plans.clear()
