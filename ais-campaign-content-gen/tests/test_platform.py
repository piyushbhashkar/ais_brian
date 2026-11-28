"""GET /api/platform against a scripted workspace: every card renders, one failing or slow component only marks its own
card, and the answer is cached."""
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import routes_platform  # noqa: E402
from campaign_core import lakebase, tracing_health  # noqa: E402

HOST = "https://fevm-nbo.cloud.databricks.com"
PIPELINE = "pipe-1"
LATEST, OLDER = "upd-2", "upd-1"
JOB = "[dev deepak_jayakumaran] ais_campaign_batch_generation"


def flow(update_id, expectations):
    return {"event_type": "flow_progress", "origin": {"update_id": update_id},
            "details": {"flow_progress": {"data_quality": {"expectations": expectations}}}}


EVENTS = [
    flow(LATEST, [{"name": "ussd_present", "dataset": "cat.s.silver_campaign_offers", "passed_records": 1499, "failed_records": 1},
                  {"name": "offer_code_present", "dataset": "cat.s.silver_campaign_offers", "passed_records": 1500, "failed_records": 0}]),
    {"event_type": "update_progress", "origin": {"update_id": LATEST}},
    flow(OLDER, [{"name": "ussd_present", "dataset": "cat.s.silver_campaign_offers", "passed_records": 0, "failed_records": 9}]),
]


class FakeWorkspace:
    def __init__(self):
        self.calls = 0
        self.config = NS(host=HOST)
        self.api_client = NS(do=lambda method, path, query=None: {"events": EVENTS})
        self.pipelines = NS(get=self._pipeline)
        self.serving_endpoints = NS(get=lambda name: NS(state=NS(ready=NS(value="NOT_READY" if name == "databricks-gemini-3-8-flash" else "READY"),
                                                                   config_update=NS(value="NOT_UPDATING"))))
        self.genie = NS(get_space=lambda space_id: NS(title="AIS Campaign Studio", warehouse_id="wh1"))
        self.experiments = NS(get_experiment=lambda exp_id: NS(experiment=NS(name="/Shared/ais-campaign-studio-traces")))
        self.current_user = NS(me=lambda: NS(user_name="deepak.jayakumaran@databricks.com"))
        self.jobs = NS(list=self._jobs, list_runs=lambda job_id, limit: iter([NS(
            state=NS(life_cycle_state=NS(value="TERMINATED"), result_state=NS(value="FAILED")),
            start_time=1795133186097, run_page_url=f"{HOST}/#job/{job_id}/run/9")]))
        self.apps = NS(get=lambda name: NS(app_status=NS(state=NS(value="RUNNING")), compute_status=NS(state=NS(value="ACTIVE")),
                                           active_deployment=NS(create_time="2026-11-23T07:53:19Z"), update_time=None,
                                           url="https://ais-campaign-studio.databricksapps.com"))

    def _pipeline(self, pipeline_id):
        self.calls += 1
        return NS(name="ais_offer_catalog_pipeline", latest_updates=[
            NS(update_id=LATEST, state=NS(value="COMPLETED"), creation_time="2026-11-23T04:17:28.630Z"),
            NS(update_id=OLDER, state=NS(value="FAILED"), creation_time="2026-11-23T04:16:15.331Z")])

    def _jobs(self, name, limit):
        return iter([NS(job_id=42, settings=NS(name=JOB))] if name == JOB else [])


def fake_sql(statement, params=None):
    if "information_schema" in statement:
        return [{"table_name": n, "table_type": t, "last_altered": "2026-11-23T07:34:07.766Z", "tags": tags}
                for n, t, tags in (("campaign_briefs", "MANAGED", ""), ("comm_plans", "MANAGED", ""), ("creatives", "MANAGED", ""),
                                   ("generation_log", "MANAGED", ""), ("content_activation", "VIEW", "layer=gold,contains_pii=false"))]
    return [{"t": n, "n": str(c)} for n, c in (("campaign_briefs", 11), ("comm_plans", 320), ("creatives", 210), ("generation_log", 784))]


@pytest.fixture()
def platform(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("OFFER_PIPELINE_ID", PIPELINE)
    monkeypatch.setenv("GENIE_SPACE_ID", "space-1")
    monkeypatch.setenv("MLFLOW_EXPERIMENT_ID", "1782")
    monkeypatch.delenv("BATCH_JOB_ID", raising=False)
    monkeypatch.delenv("DATABRICKS_APP_NAME", raising=False)
    lakebase.reset()
    lakebase.record_status("b1", "ready", "in_review", None, "a@b.c")
    for name, value in (("_ok_at", None), ("_error", None), ("_error_at", None), ("_error_count", 0)):
        monkeypatch.setattr(tracing_health, name, value)
    monkeypatch.setattr(tracing_health, "_enabled", lambda: True)
    tracing_health.record(False, ConnectionError("presigned upload refused"))
    w = FakeWorkspace()
    monkeypatch.setattr(routes_platform, "workspace", lambda: w)
    monkeypatch.setattr(routes_platform, "sql", fake_sql)
    monkeypatch.setattr(routes_platform, "_cache", None)
    app = FastAPI()
    app.include_router(routes_platform.router)
    yield TestClient(app), w
    lakebase.reset()


def cards(client, **params):
    r = client.get("/api/platform", params=params)
    assert r.status_code == 200, r.text
    return r.json(), {c["key"]: c for c in r.json()["components"]}


def test_every_component_reports_its_state_and_a_workspace_link(platform):
    client, _ = platform
    body, c = cards(client)
    assert body["host"] == HOST
    assert [x["key"] for x in body["components"]] == ["pipeline", "unity_catalog", "models", "lakebase", "genie", "tracing", "job", "app"]

    pipe = c["pipeline"]
    assert pipe["status"] == "warn" and pipe["state"] == "Completed · 2 expectations, 1 with failures"
    assert pipe["url"] == f"{HOST}/pipelines/{PIPELINE}/updates/{LATEST}"
    assert {i["name"]: i["detail"] for i in pipe["items"]}["ussd_present"] == "1,499 passed, 1 failed · silver_campaign_offers"

    uc = {i["name"]: i for i in c["unity_catalog"]["items"]}
    assert uc["comm_plans"]["detail"] == "Written · 320 rows"
    assert uc["content_activation"]["tags"] == ["contains_pii=false", "layer=gold"]
    assert uc["gold_campaign_offers"]["status"] == "error"
    assert c["unity_catalog"]["status"] == "error" and "gold_campaign_offers" in c["unity_catalog"]["state"]

    assert c["models"]["state"] == "4 of 5 endpoints ready" and c["models"]["status"] == "error"
    assert c["lakebase"]["status"] == "off"
    assert {i["name"]: i["detail"] for i in c["lakebase"]["items"]}["status_events"] == "Status events · 1 row"
    assert c["genie"]["url"] == f"{HOST}/genie/rooms/space-1"

    trace = c["tracing"]
    assert trace["status"] == "error" and trace["url"] == f"{HOST}/ml/experiments/1782/traces"
    assert any("presigned upload refused" in i["detail"] for i in trace["items"])

    assert c["job"]["name"] == JOB and c["job"]["status"] == "error" and c["job"]["state"] == "Failed"
    assert c["app"]["status"] == "ok" and c["app"]["url"] == f"{HOST}/apps/ais-campaign-studio"


def test_a_failing_component_marks_only_its_own_card(platform, monkeypatch):
    client, w = platform
    def boom(name):
        raise PermissionError("User does not have CAN_VIEW on the app")
    w.apps = NS(get=boom)
    _, c = cards(client)
    assert c["app"]["status"] == "error" and "CAN_VIEW" in c["app"]["error"]
    assert c["genie"]["status"] == "ok" and c["job"]["state"] == "Failed"


def test_a_slow_component_times_out_without_holding_the_page(platform, monkeypatch):
    client, w = platform
    monkeypatch.setattr(routes_platform, "SECTION_TIMEOUT_S", 0.3)
    w.genie = NS(get_space=lambda space_id: time.sleep(2))
    started = time.monotonic()
    _, c = cards(client)
    assert time.monotonic() - started < 1.5
    assert c["genie"]["status"] == "error" and "Timed out" in c["genie"]["error"]
    assert c["pipeline"]["status"] == "warn"


def test_answer_is_cached_until_refresh(platform):
    client, w = platform
    cards(client)
    cards(client)
    assert w.calls == 1
    cards(client, refresh="true")
    assert w.calls == 2


def test_unset_components_are_off_not_errors(platform, monkeypatch):
    client, w = platform
    monkeypatch.delenv("OFFER_PIPELINE_ID")
    monkeypatch.delenv("GENIE_SPACE_ID")
    w.jobs = NS(list=lambda name, limit: iter([]))
    _, c = cards(client)
    assert c["pipeline"]["status"] == "off" and c["pipeline"]["state"] == "OFFER_PIPELINE_ID is not set"
    assert c["genie"]["status"] == "off"
    assert c["job"]["status"] == "off" and c["job"]["state"] == "Not deployed (resources/job.yml)"
