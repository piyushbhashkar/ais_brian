import json
import importlib
import sys
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

import routes_genie  # noqa: E402

SPACE = "01f0genie0space0id0000000000000"


class FakeGenie:
    """Records calls and replays one Genie turn: a text attachment plus a query attachment with 60 rows."""

    def __init__(self, status="COMPLETED"):
        self.status = status
        self.calls = []

    def _message(self, conversation_id):
        return NS(
            message_id="m1", conversation_id=conversation_id, status=NS(value=self.status),
            error=NS(error="[TABLE_OR_VIEW_NOT_FOUND] gold_campaign_results") if self.status == "FAILED" else None,
            attachments=[
                NS(attachment_id="a0", text=NS(content="Two segments have offers ending this month."), query=None),
                NS(attachment_id="a1", text=None,
                   query=NS(query="SELECT segment_code FROM gold_campaign_offers", description="Segments by end date")),
            ])

    def start_conversation_and_wait(self, space_id, content, timeout=None):
        self.calls.append(("start", space_id, content))
        return self._message("c-new")

    def create_message_and_wait(self, space_id, conversation_id, content, timeout=None):
        self.calls.append(("follow_up", space_id, conversation_id, content))
        return self._message(conversation_id)

    def get_message_attachment_query_result(self, space_id, conversation_id, message_id, attachment_id):
        self.calls.append(("result", attachment_id))
        return NS(statement_response=NS(
            manifest=NS(schema=NS(columns=[NS(name="segment_code"), NS(name="offers")])),
            result=NS(data_array=[[f"seg{i}", str(i)] for i in range(60)])))


def fake_client(genie):
    return NS(genie=genie, config=NS(host="https://fevm-nbo.cloud.databricks.com"))


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("GENIE_SPACE_ID", SPACE)
    from campaign_core import storage

    storage.get_store.cache_clear()
    importlib.import_module("app").registry._runs.clear()
    genie = FakeGenie()
    monkeypatch.setattr(routes_genie, "_client", lambda: fake_client(genie))
    app = FastAPI()
    app.include_router(routes_genie.router)
    return TestClient(app), genie


def wait_run(run_id):
    registry = importlib.import_module("app").registry
    for _ in range(200):
        run = registry.get(run_id)
        if run.status in ("done", "error"):
            return run
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def test_ask_returns_answer_sql_and_first_50_rows(api):
    client, genie = api
    res = client.post("/api/genie/ask", json={"question": "Which segments have offers ending this month?"})
    assert res.status_code == 200
    run = wait_run(res.json()["run_id"])
    assert run.status == "done", run.error
    out = run.result
    assert out["answer_text"].startswith("Two segments have offers ending this month.")
    assert "Segments by end date" in out["answer_text"]
    assert out["sql"] == "SELECT segment_code FROM gold_campaign_offers"
    assert out["columns"] == ["segment_code", "offers"]
    assert len(out["rows"]) == 50 and out["rows"][0] == ["seg0", "0"]
    assert out["conversation_id"] == "c-new"
    assert genie.calls[0] == ("start", SPACE, "Which segments have offers ending this month?")


def test_follow_up_reuses_conversation(api):
    client, genie = api
    res = client.post("/api/genie/ask", json={"question": "Only postpaid", "conversation_id": "c-7"})
    run = wait_run(res.json()["run_id"])
    assert run.result["conversation_id"] == "c-7"
    assert genie.calls[0] == ("follow_up", SPACE, "c-7", "Only postpaid")


def test_failed_genie_message_surfaces_as_run_error(api):
    client, genie = api
    genie.status = "FAILED"
    run = wait_run(client.post("/api/genie/ask", json={"question": "Conversion by channel"}).json()["run_id"])
    assert run.status == "error"
    assert "TABLE_OR_VIEW_NOT_FOUND" in run.error


def test_blank_question_is_rejected(api):
    client, _ = api
    assert client.post("/api/genie/ask", json={"question": "   "}).status_code == 422


@pytest.mark.parametrize("value", [None, "", "none"])
def test_missing_space_id_is_503(api, monkeypatch, value):
    client, _ = api
    if value is None:
        monkeypatch.delenv("GENIE_SPACE_ID")
    else:
        monkeypatch.setenv("GENIE_SPACE_ID", value)
    assert client.post("/api/genie/ask", json={"question": "hi"}).status_code == 503
    assert client.get("/api/genie/space").status_code == 503


def test_space_returns_id_and_room_url(api):
    client, _ = api
    assert client.get("/api/genie/space").json() == {
        "space_id": SPACE, "url": f"https://fevm-nbo.cloud.databricks.com/genie/rooms/{SPACE}"}


def test_app_tables_are_read_through_current_views_on_lakebase(monkeypatch):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("setup_genie", Path(__file__).resolve().parents[1] / "scripts" / "setup_genie.py")
    genie = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(genie)
    monkeypatch.setattr(genie, "APP_TABLE_SUFFIX", "_current")
    cols = {n: {"brief_id", "payload", "status", "message_id", "report", "channel"} for n in genie.GOLD + genie.APP_TABLES}
    space = genie.build_space("cat.sch", [], cols)
    identifiers = {t["identifier"] for t in json.loads(space)["data_sources"]["tables"]}
    assert {f"cat.sch.{n}_current" for n in genie.APP_TABLES} <= identifiers
    assert "cat.sch.gold_campaign_offers" in identifiers
    assert "_current_current" not in space
    assert "cat.sch.campaign_briefs " not in space and "cat.sch.comm_plans " not in space
