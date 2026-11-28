"""Run history rows carry the target a run worked on and its error, so the Runs page can show both."""
import time

import pytest


@pytest.fixture()
def runs(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    from campaign_core import runs as runs_module
    from campaign_core import storage

    storage.get_store.cache_clear()
    return runs_module


def wait_finished(registry, run_id):
    for _ in range(500):
        run = registry.get(run_id)
        if run.status in ("done", "error"):
            return run
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} did not finish")


def test_history_rows_carry_target_and_error_live_and_from_the_generation_log(runs):
    registry = runs.RunRegistry()

    def rewrite(progress):
        return {"usage": {"prompt_tokens": 10, "completion_tokens": 2}}

    def failing(progress):
        raise ValueError("no Thai copy for PNS-S4")

    ok = registry.submit("regenerate_message", "postpaid-seg3-399", rewrite, target="MMS-S2")
    bad = registry.submit("background", "postpaid-seg3-399", failing, target="postpaid-seg3-399-PNS-S4-V1")
    wait_finished(registry, ok)
    wait_finished(registry, bad)

    live = {r["run_id"]: r for r in registry.history("postpaid-seg3-399")}
    assert live[ok]["target"] == "MMS-S2" and live[ok]["error"] is None
    assert live[bad]["target"] == "postpaid-seg3-399-PNS-S4-V1"
    assert live[bad]["error"] == "ValueError: no Thai copy for PNS-S4"

    # A fresh registry has no live runs, so these rows come from generation_log.
    logged = {r["run_id"]: r for r in runs.RunRegistry().history("postpaid-seg3-399")}
    assert logged[ok]["target"] == "MMS-S2" and logged[ok]["usage"]["prompt_tokens"] == 10
    assert logged[bad]["target"] == "postpaid-seg3-399-PNS-S4-V1"
    assert logged[bad]["error"] == "ValueError: no Thai copy for PNS-S4"
    assert logged[ok]["error"] is None
