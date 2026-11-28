"""JobsRunner against a fake Jobs API: one job run per run_key, state mapping, and the app's generate endpoint."""
import importlib
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_campaign_run import Fakes  # noqa: E402

from campaign_core import campaign_run, runs  # noqa: E402
from campaign_core.jobs_runner import JobsRunner, job_status  # noqa: E402

BRIEF = "postpaid-seg3-399"
JOB_ID = 4242


class FakeJobs:
    """Jobs API twin: run_now dedupes on idempotency_token the way the service does."""

    def __init__(self):
        self.by_token: dict[str, int] = {}
        self.params: dict[int, dict[str, str]] = {}
        self.states: dict[int, tuple[str, str | None]] = {}

    def run_now(self, job_id, *, job_parameters, idempotency_token):
        assert job_id == JOB_ID and len(idempotency_token) <= 64
        if idempotency_token not in self.by_token:
            run_id = 1000 + len(self.by_token)
            self.by_token[idempotency_token] = run_id
            self.params[run_id] = dict(job_parameters)
            self.states[run_id] = ("QUEUED", None)
        return SimpleNamespace(run_id=self.by_token[idempotency_token])

    def get_run(self, run_id):
        life_cycle, result = self.states[run_id]
        return SimpleNamespace(state=SimpleNamespace(life_cycle_state=life_cycle, result_state=result,
                                                     state_message=f"{life_cycle} {result or ''}".strip()))

    def run_job(self, run_id, fakes, store):
        """Runs every task the way the job would, then terminates the run."""
        p = self.params[run_id]
        self.states[run_id] = ("RUNNING", None)
        for step in campaign_run.STEPS:
            campaign_run.run_task(step, p["run_key"], p["brief_id"], store=store, deps=fakes.deps(), job_run_id=run_id)
        self.states[run_id] = ("TERMINATED", "SUCCESS")


@pytest.fixture()
def setup(tmp_path, monkeypatch, briefs):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    from campaign_core import storage

    storage.get_store.cache_clear()
    store = storage.get_store()
    brief = briefs[BRIEF].model_copy(update={"status": "ready", "creative_languages": ["th"]})
    store.upsert_brief(brief)
    jobs = FakeJobs()

    def runner():
        return JobsRunner(JOB_ID, lambda: jobs, runs.RunRegistry(max_workers=1))

    yield SimpleNamespace(store=store, brief=brief, jobs=jobs, runner=runner)
    storage.get_store.cache_clear()


def unused(progress):
    raise AssertionError("a campaign run must not run in the app process")


def test_same_run_key_twice_starts_one_job_run(setup):
    r = setup.runner()
    job = campaign_run.request_for(setup.brief)
    first = r.submit("generate_plan", BRIEF, unused, job=job)
    second = r.submit("generate_plan", BRIEF, unused, job=job)
    assert first == second == job.run_key
    assert len(setup.jobs.by_token) == 1
    [(token, run_id)] = setup.jobs.by_token.items()
    assert token == job.run_key
    assert setup.jobs.params[run_id] == {"run_key": job.run_key, "brief_id": BRIEF}


def test_two_replicas_racing_on_one_run_key_start_one_job_run(setup, monkeypatch):
    job = campaign_run.request_for(setup.brief)
    a, b = setup.runner(), setup.runner()
    a.submit("generate_plan", BRIEF, unused, job=job)
    real_find = campaign_run.RunLog.find

    def before_a_stored_its_job_run(self, key, brief_id=None):
        found = real_find(self, key, brief_id)
        return found.model_copy(update={"job_run_id": None}) if found else None

    monkeypatch.setattr(campaign_run.RunLog, "find", before_a_stored_its_job_run)
    b.submit("generate_plan", BRIEF, unused, job=job)
    monkeypatch.setattr(campaign_run.RunLog, "find", real_find)
    assert len(setup.jobs.by_token) == 1
    assert a.get(job.run_key).status == b.get(job.run_key).status == "queued"


def test_a_failed_run_submitted_again_requeues_under_the_same_run_key(setup):
    r = setup.runner()
    job = campaign_run.request_for(setup.brief)
    r.submit("generate_plan", BRIEF, unused, job=job)
    [first] = setup.jobs.states
    setup.jobs.states[first] = ("TERMINATED", "FAILED")
    assert r.get(job.run_key).status == "error"

    assert r.submit("generate_plan", BRIEF, unused, job=job) == job.run_key
    assert len(setup.jobs.by_token) == 2
    second = setup.jobs.by_token[campaign_run.RunLog(setup.store).find(job.run_key, BRIEF).token()]
    assert second != first and r.get(job.run_key).status == "queued"


@pytest.mark.parametrize("life_cycle,result,status", [
    ("QUEUED", None, "queued"), ("PENDING", None, "queued"), ("BLOCKED", None, "queued"),
    ("RUNNING", None, "running"), ("TERMINATING", None, "running"), ("WAITING_FOR_RETRY", None, "running"),
    ("TERMINATED", "SUCCESS", "done"), ("TERMINATED", "FAILED", "error"), ("TERMINATED", "TIMEDOUT", "error"),
    ("TERMINATED", "CANCELED", "error"), ("TERMINATED", "UPSTREAM_FAILED", "error"),
    ("INTERNAL_ERROR", "FAILED", "error"), ("SKIPPED", None, "error"),
])
def test_job_states_map_to_run_statuses(life_cycle, result, status):
    run = SimpleNamespace(state=SimpleNamespace(life_cycle_state=life_cycle, result_state=result, state_message=""))
    assert job_status(run)[0] == status


def test_sdk_enums_map_like_their_names():
    from databricks.sdk.service.jobs import RunLifeCycleState, RunResultState

    run = SimpleNamespace(state=SimpleNamespace(life_cycle_state=RunLifeCycleState.TERMINATED,
                                                result_state=RunResultState.SUCCESS, state_message=None))
    assert job_status(run) == ("done", None)


def test_get_reports_task_progress_then_the_plan_when_the_job_finishes(setup):
    r = setup.runner()
    finished = []
    r.on_done = finished.append
    job = campaign_run.request_for(setup.brief)
    key = r.submit("generate_plan", BRIEF, unused, job=job)
    [run_id] = setup.jobs.states
    assert r.get(key).status == "queued"

    setup.jobs.states[run_id] = ("RUNNING", None)
    campaign_run.run_task("generate", key, BRIEF, store=setup.store, deps=Fakes().deps(), job_run_id=run_id)
    running = r.get(key)
    assert running.status == "running" and "Writing copy" in running.progress and running.result is None

    setup.jobs.run_job(run_id, Fakes(), setup.store)
    done = r.get(key)
    assert done.status == "done" and done.public()["result"]["brief_id"] == BRIEF
    assert len(done.result["creatives"]) == len(setup.store.load_plan(BRIEF).creatives)
    r.get(key)
    assert [f.run_id for f in finished] == [key], "on_done fires once per finished run"


def test_a_task_failure_reads_as_retrying_then_error(setup):
    r = setup.runner()
    fakes = Fakes()
    job = campaign_run.request_for(setup.brief)
    key = r.submit("generate_plan", BRIEF, unused, job=job)
    [run_id] = setup.jobs.states
    for step in ("generate", "paint"):
        campaign_run.run_task(step, key, BRIEF, store=setup.store, deps=fakes.deps(), job_run_id=run_id)
    fakes.fail_render = {c.creative_id for c in setup.store.load_plan(BRIEF).creatives}
    with pytest.raises(RuntimeError):
        campaign_run.run_task("render", key, BRIEF, store=setup.store, deps=fakes.deps(), job_run_id=run_id)

    setup.jobs.states[run_id] = ("WAITING_FOR_RETRY", None)
    retrying = r.get(key)
    assert retrying.status == "running" and "renderer crashed" in retrying.progress
    setup.jobs.states[run_id] = ("TERMINATED", "FAILED")
    failed = r.get(key)
    assert failed.status == "error" and "renderer crashed" in failed.error


def test_a_run_survives_an_app_restart(setup):
    job = campaign_run.request_for(setup.brief)
    key = setup.runner().submit("generate_plan", BRIEF, unused, job=job)
    [run_id] = setup.jobs.states
    setup.jobs.states[run_id] = ("RUNNING", None)
    fresh = setup.runner()
    assert fresh.get(key).status == "running"
    assert key in [h["run_id"] for h in fresh.history(BRIEF)]


def test_submits_without_a_campaign_run_request_stay_in_process(setup):
    r = setup.runner()
    run_id = r.submit("draft_brief", None, lambda progress: {"ok": True})
    for _ in range(100):
        if r.get(run_id).status == "done":
            break
        time.sleep(0.01)
    assert r.get(run_id).result == {"ok": True}
    assert setup.jobs.by_token == {}


def test_runner_env_selects_jobs_and_needs_a_job_id(monkeypatch):
    monkeypatch.setenv("RUNNER", "jobs")
    monkeypatch.delenv("CAMPAIGN_RUN_JOB_ID", raising=False)
    with pytest.raises(RuntimeError, match="CAMPAIGN_RUN_JOB_ID"):
        runs._make_registry()
    monkeypatch.setenv("CAMPAIGN_RUN_JOB_ID", str(JOB_ID))
    assert isinstance(runs._make_registry(), JobsRunner)
    monkeypatch.delenv("RUNNER")
    assert type(runs._make_registry()) is runs.RunRegistry


def test_generate_endpoint_double_submit_makes_one_job_run(setup, monkeypatch):
    app_module = importlib.import_module("app")
    app_module._plans.clear()
    runner = setup.runner()
    runner.on_done = app_module._forget_plan
    monkeypatch.setattr(app_module, "registry", runner)
    with TestClient(app_module.app) as client:
        first = client.post("/api/plans/generate", json={"brief_id": BRIEF}).json()["run_id"]
        second = client.post("/api/plans/generate", json={"brief_id": BRIEF}).json()["run_id"]
        assert first == second
        assert len(setup.jobs.by_token) == 1
        assert client.get(f"/api/runs/{first}").json()["status"] == "queued"

        [run_id] = setup.jobs.states
        setup.jobs.run_job(run_id, Fakes(), setup.store)
        body = client.get(f"/api/runs/{first}").json()
        assert body["status"] == "done" and body["result"]["brief_id"] == BRIEF
        assert client.get(f"/api/plans/{BRIEF}").json()["creatives"][0]["qa"]["verdict"] == "checked"
        [row] = [h for h in client.get(f"/api/runs?brief_id={BRIEF}").json() if h["run_id"] == first]
        assert row["status"] == "done" and row["kind"] == "generate_plan"
