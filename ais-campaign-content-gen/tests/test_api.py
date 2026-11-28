import base64
import importlib
import io
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


@pytest.fixture()
def api(tmp_path, monkeypatch, store_mode):
    from campaign_core import storage

    storage.get_store.cache_clear()
    app_module = importlib.import_module("app")
    app_module._plans.clear()
    app_module.registry._runs.clear()
    calls = {"generate": [], "regenerate": []}

    from campaign_core import validator as real_validator
    from campaign_core.models import ValidationReport, Issue, CreativeQAFinding, Usage

    def generate_comm_plan(brief, **kw):
        calls["generate"].append(kw)
        kw["progress"]("writing copy")
        plan = make_plan(brief, tag="v2" if kw.get("prior_plan") else "v1")
        return plan.model_copy(update={"usage": Usage(calls=3, prompt_tokens=30, completion_tokens=6)})

    def regenerate_message(brief, message_id, feedback, *, model=None, prior=None):
        calls["regenerate"].append((message_id, feedback, prior))
        return prior.model_copy(update={"body_en": f"rewritten: {feedback}"}), ValidationReport(passed=True, issues=[])

    def validate_message(brief, msg):
        issues = [] if "VAT" in msg.body_en else [Issue(severity="error", rule="R5", message="no VAT")]
        return ValidationReport(passed=not issues, issues=issues)

    def qa_creative(brief, data, file_name):
        return CreativeQAFinding(file_name=file_name, language="en", extracted_text=f"{len(data)} bytes",
                                 report=ValidationReport(passed=True, issues=[]))

    fakes = {
        "pipeline": SimpleNamespace(generate_comm_plan=generate_comm_plan, regenerate_message=regenerate_message),
        "validator": SimpleNamespace(validate_message=validate_message, validate_creative=real_validator.validate_creative,
                                     plan_report=real_validator.plan_report),
        "judge": SimpleNamespace(judge_message=lambda brief, msg: (7.5, "fine")),
        "art_direction": SimpleNamespace(scene_prompt=lambda brief, c, art_direction=None, **_kw: f"scene {art_direction}"),
        "image_gen": SimpleNamespace(generate_clean_background=lambda prompt, fast=False, **_kw: (PNG, {"fast": fast})),
        "creative_qa": SimpleNamespace(qa_creative=qa_creative),
    }
    real_core = app_module.core
    monkeypatch.setattr(app_module, "core", lambda name: fakes.get(name) or real_core(name))
    app_module._seed_briefs()
    with TestClient(app_module.app) as client:
        yield SimpleNamespace(client=client, calls=calls, app=app_module, store=storage.get_store())


def wait(client, run_id):
    for _ in range(200):
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] in ("done", "error"):
            assert run["error"] is None, run["error"]
            return run["result"]
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def test_health_and_seeded_briefs(api):
    health = api.client.get("/api/health").json()
    assert health["ok"] is True and health["models"]["copy"]
    assert set(health["tracing"]) >= {"enabled", "ok", "experiment_id", "destination", "last_export_ok_at",
                                      "last_export_error", "error_count"}
    briefs = api.client.get("/api/briefs").json()
    assert {b["brief_id"] for b in briefs} == {"postpaid-seg2-fixxy499", "postpaid-seg3-399", "prepaid-seg1-220"}
    assert api.client.get("/api/briefs/nope").status_code == 404


def test_brief_upsert(api):
    brief = api.client.get("/api/briefs/prepaid-seg1-220").json()
    brief["campaign_name"] = "Renamed"
    assert api.client.post("/api/briefs", json=brief).json()["campaign_name"] == "Renamed"
    assert api.client.get("/api/briefs/prepaid-seg1-220").json()["campaign_name"] == "Renamed"


def test_generate_plan_persists_and_falls_back_to_storage(api):
    assert api.client.get("/api/plans/prepaid-seg1-220").status_code == 404
    run = api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220", "variants_per_message": 3,
                                                        "audience_variants": ["core", "gamer"]}).json()
    plan = wait(api.client, run["run_id"])
    assert api.client.get(f"/api/runs/{run['run_id']}").json()["progress"] == "Saving plan"
    assert plan["brief_id"] == "prepaid-seg1-220" and plan["messages"]
    kw = api.calls["generate"][0]
    assert kw["variants_per_message"] == 3 and kw["audience_variants"] == ["core", "gamer"]
    assert kw["prior_plan"] is None and kw["with_judge"] is True

    api.app._plans.clear()
    again = api.client.get("/api/plans/prepaid-seg1-220").json()
    assert again["messages"] == plan["messages"]

    rerun = api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220", "rerun": True,
                                                          "replace": True}).json()
    wait(api.client, rerun["run_id"])
    assert api.calls["generate"][1]["prior_plan"].brief_id == "prepaid-seg1-220"
    assert "v2" in api.client.get("/api/plans/prepaid-seg1-220").json()["messages"][0]["body_en"]

    xlsx = api.client.get("/api/plans/prepaid-seg1-220/export.xlsx")
    assert xlsx.status_code == 200
    assert "Validation" in load_workbook(io.BytesIO(xlsx.content)).sheetnames


def test_generate_over_an_existing_plan_needs_replace_and_snapshots_the_old_plan(api):
    url = "/api/plans/prepaid-seg1-220"
    assert api.client.get(f"{url}/history").json() == []
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220"}).json()["run_id"])
    before = api.client.get(url).json()

    refused = api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220", "rerun": True})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert "replace=true" in detail["message"]
    assert detail["replaces"] == {"messages": len(before["messages"]), "creatives": len(before["creatives"]),
                                  "painted": 0, "generated_at": detail["replaces"]["generated_at"]}
    assert len(api.calls["generate"]) == 1, "a refused generate starts no run"
    api.app._plans.clear()
    assert api.client.get(url).json() == before, "a refused generate leaves the plan unchanged"
    assert api.client.get(f"{url}/history").json() == []

    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220", "rerun": True,
                                                                  "replace": True}).json()["run_id"])
    assert "v2" in api.client.get(url).json()["messages"][0]["body_en"]
    [entry] = api.client.get(f"{url}/history").json()
    assert entry["messages"] == len(before["messages"]) and entry["creatives"] == len(before["creatives"])
    saved = api.client.get("/api/assets", params={"path": entry["path"]}).json()
    assert saved["plan"] == before, "the snapshot is the plan that was replaced"
    assert api.client.get("/api/plans/nope/history").status_code == 404


def test_snapshotting_the_same_plan_twice_writes_one_file(api, briefs):
    from campaign_core import plan_history

    plan = make_plan(briefs["postpaid-seg3-399"])
    assert plan_history.snapshot(api.store, plan) == plan_history.snapshot(api.store, plan)
    assert len(plan_history.history(api.store, "postpaid-seg3-399")) == 1
    edited = plan.model_copy(update={"messages": plan.messages[1:]})
    plan_history.snapshot(api.store, edited)
    assert len(plan_history.history(api.store, "postpaid-seg3-399")) == 2


def test_a_failed_snapshot_saves_nothing(api, monkeypatch):
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220"}).json()["run_id"])
    before = api.client.get("/api/plans/prepaid-seg1-220").json()
    real_write = api.store.write_file

    def write_file(path, data):
        if "/plan_history/" in path:
            raise OSError("volume unavailable")
        real_write(path, data)

    monkeypatch.setattr(api.store, "write_file", write_file)
    run_id = api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220", "replace": True}).json()["run_id"]
    for _ in range(200):
        run = api.client.get(f"/api/runs/{run_id}").json()
        if run["status"] in ("done", "error"):
            break
        time.sleep(0.02)
    assert run["status"] == "error" and "volume unavailable" in run["error"]
    api.app._plans.clear()
    assert api.client.get("/api/plans/prepaid-seg1-220").json() == before


def test_regenerate_updates_plan(api):
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399"}).json()["run_id"])
    result = wait(api.client, api.client.post("/api/messages/regenerate", json={
        "brief_id": "postpaid-seg3-399", "message_id": "MMS-S2", "feedback": "shorter"}).json()["run_id"])
    assert result["message"]["body_en"] == "rewritten: shorter" and result["report"]["passed"] is True
    assert api.calls["regenerate"][0][2].message_id == "MMS-S2"
    api.app._plans.clear()
    plan = api.client.get("/api/plans/postpaid-seg3-399").json()
    assert next(m for m in plan["messages"] if m["message_id"] == "MMS-S2")["body_en"] == "rewritten: shorter"


def test_validate_with_and_without_judge(api):
    msg = {"message_id": "SMS-S1", "channel": "SMS", "stage_key": "S1", "send_offset": "D0", "tone": "t",
           "header_th": None, "body_th": "x", "header_en": None, "body_en": "THB 399 (excl. VAT)"}
    plain = api.client.post("/api/validate", json={"brief_id": "postpaid-seg3-399", "message": msg}).json()
    assert plain["passed"] is True and plain["judge_score"] is None
    judged = api.client.post("/api/validate", json={"brief_id": "postpaid-seg3-399", "message": msg,
                                                    "with_judge": True}).json()
    assert judged["judge_score"] == 7.5 and judged["judge_notes"] == "fine"


def test_creative_edit_background_render_and_assets(api):
    plan = wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220"}).json()["run_id"])
    creative = plan["creatives"][0]
    cid = creative["creative_id"]

    creative["theme"] = "lush"
    assert api.client.put(f"/api/creatives/{cid}", json=creative).json()["theme"] == "lush"
    assert api.client.put("/api/creatives/other", json=creative).status_code == 400

    updated = wait(api.client, api.client.post(f"/api/creatives/{cid}/background",
                                               json={"fast": True, "art_direction": "neon"}).json()["run_id"])
    assert updated["scene_prompt"] == "scene neon" and updated["theme"] == "lush"
    asset = api.client.get("/api/assets", params={"path": updated["background_path"]})
    assert asset.status_code == 200 and asset.content == PNG and asset.headers["content-type"] == "image/png"

    api.app._plans.clear()
    stored = next(c for c in api.client.get("/api/plans/prepaid-seg1-220").json()["creatives"] if c["creative_id"] == cid)
    assert stored["background_path"] == updated["background_path"]

    rendered = api.client.post(f"/api/creatives/{cid}/render", json={
        "language": "th", "png_base64": "data:image/png;base64," + base64.b64encode(PNG).decode()}).json()
    assert rendered["path"].endswith(f"{creative['file_stem']}_TH.png")
    assert api.client.get("/api/assets", params={"path": rendered["path"]}).content == PNG

    assert api.client.get("/api/assets", params={"path": "/etc/passwd"}).status_code == 400
    bad = rendered["path"].rsplit("/", 1)[0] + "/../../x.png"
    assert api.client.get("/api/assets", params={"path": bad}).status_code == 400
    missing = rendered["path"].replace("_TH.png", "_ZZ.png")
    assert api.client.get("/api/assets", params={"path": missing}).status_code == 404


def test_creative_qa_upload_and_samples(api):
    from campaign_core.storage import volume_path

    run = api.client.post("/api/qa/creative", data={"brief_id": "prepaid-seg1-220"},
                          files={"file": ("MMS_X_V1_EN.jpg", b"jpegbytes", "image/jpeg")}).json()
    finding = wait(api.client, run["run_id"])
    assert finding["file_name"] == "MMS_X_V1_EN.jpg" and finding["extracted_text"] == "9 bytes"

    for name in ("MMS/a_TH.jpg", "PNS/b_EN.jpg"):
        api.store.write_file(volume_path("samples", "Prepaid", name), b"img")
    api.store.write_file(volume_path("samples", "Postpaid", "MMS/c_TH.jpg"), b"img")
    findings = wait(api.client, api.client.post("/api/qa/samples", json={"brief_id": "prepaid-seg1-220"}).json()["run_id"])
    assert sorted(f["file_name"] for f in findings) == ["a_TH.jpg", "b_EN.jpg"]


def test_failed_run_reports_error(api, monkeypatch):
    def boom(brief, **kw):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(api.app.core("pipeline"), "generate_comm_plan", boom)
    run_id = api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220"}).json()["run_id"]
    for _ in range(200):
        run = api.client.get(f"/api/runs/{run_id}").json()
        if run["status"] == "error":
            break
        time.sleep(0.02)
    assert run["status"] == "error" and "model unavailable" in run["error"]
    assert api.client.get("/api/runs/missing").status_code == 404


def _cells(xlsx_bytes):
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    return {str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True) for v in row if v}


def test_saved_message_edit_is_revalidated_persisted_and_exported(api):
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399"}).json()["run_id"])
    plan = api.client.get("/api/plans/postpaid-seg3-399").json()
    msg = next(m for m in plan["messages"] if m["channel"] == "SMS")
    mid = msg["message_id"]
    edited = {**msg, "body_en": "Hand edited: THB 399 (excl. VAT)"}

    saved = api.client.put(f"/api/plans/postpaid-seg3-399/messages/{mid}", json=edited).json()
    assert saved["message"]["body_en"] == edited["body_en"] and saved["report"]["passed"] is True
    broken = api.client.put(f"/api/plans/postpaid-seg3-399/messages/{mid}", json={**edited, "body_en": "no tax"}).json()
    assert broken["report"]["passed"] is False and broken["report"]["issues"][0]["rule"] == "R5"
    api.client.put(f"/api/plans/postpaid-seg3-399/messages/{mid}", json=edited)

    assert api.client.put("/api/plans/postpaid-seg3-399/messages/SMS-S9", json={**edited, "message_id": "SMS-S9"}
                          ).status_code == 404
    assert api.client.put("/api/plans/postpaid-seg3-399/messages/MMS-S9", json=edited).status_code == 400

    api.app._plans.clear()
    stored = api.client.get("/api/plans/postpaid-seg3-399").json()
    assert next(m for m in stored["messages"] if m["message_id"] == mid)["body_en"] == edited["body_en"]
    assert stored["reports"][mid]["passed"] is True and "PLAN" in stored["reports"]
    assert edited["body_en"] in _cells(api.client.get("/api/plans/postpaid-seg3-399/export.xlsx").content)


def test_edit_then_revert_gets_the_judge_score_back(api):
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399"}).json()["run_id"])
    plan = api.client.get("/api/plans/postpaid-seg3-399").json()
    msg = next(m for m in plan["messages"] if m["channel"] == "SMS" and plan["reports"][m["message_id"]]["judge_score"])
    mid, score = msg["message_id"], plan["reports"][msg["message_id"]]["judge_score"]
    url = f"/api/plans/postpaid-seg3-399/messages/{mid}"

    edited = api.client.put(url, json={**msg, "body_en": msg["body_en"] + " Hand edited (excl. VAT)."}).json()["report"]
    assert edited["judge_score"] is None and edited["judged"]["score"] == score
    reverted = api.client.put(url, json=msg).json()["report"]
    assert reverted["judge_score"] == score and reverted["judge_notes"] == plan["reports"][mid]["judge_notes"]

    api.app._plans.clear()
    assert api.client.get("/api/plans/postpaid-seg3-399").json()["reports"][mid]["judge_score"] == score


def test_health_names_the_creatives_folder_of_this_deployment(api):
    assert api.client.get("/api/health").json()["creatives_dir"].endswith("/assets/creatives/")


def test_missing_nbo_tables_answer_503_with_the_variable_to_set(api, monkeypatch):
    def list_offers(limit):
        raise RuntimeError("SQL failed: [TABLE_OR_VIEW_NOT_FOUND] The table or view `c`.`curated`.`nbo_rankings` cannot be found.")

    real_core = api.app.core
    fake = SimpleNamespace(list_offers=list_offers, CURATED="c.curated")
    monkeypatch.setattr(api.app, "core", lambda name: fake if name == "nbo" else real_core(name))
    resp = api.client.get("/api/nbo/offers")
    assert resp.status_code == 503 and "nbo_schema" in resp.json()["detail"]


def test_draft_brief_is_saved_as_a_draft(api, briefs, monkeypatch):
    def draft_brief(offering_id, segment=None, *, progress):
        return briefs["postpaid-seg3-399"].model_copy(update={"brief_id": f"nbo-{offering_id.lower()}-abc123", "status": "ready"})

    real_core = api.app.core
    monkeypatch.setattr(api.app, "core", lambda name: SimpleNamespace(draft_brief=draft_brief) if name == "nbo" else real_core(name))
    run = api.client.post("/api/nbo/draft-brief", json={"offering_id": "OFF-0005"}).json()["run_id"]
    assert wait(api.client, run)["brief_id"] == "nbo-off-0005-abc123"

    api.app._plans.clear()
    saved = api.client.get("/api/briefs/nbo-off-0005-abc123")
    assert saved.status_code == 200 and saved.json()["status"] == "needs_facts"
    assert "nbo-off-0005-abc123" in {b["brief_id"] for b in api.client.get("/api/briefs").json()}


def test_creative_copy_edit_updates_its_report_and_the_plan_checks(api):
    plan = wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399"}).json()["run_id"])
    first, second = plan["creatives"][:2]
    assert plan["creatives"][0]["copy_th"]["headline"] == second["copy_th"]["headline"]

    for i, c in enumerate(plan["creatives"]):
        c["copy_th"]["headline"] = f"หัวข้อ {'กขคงจฉชซฌญฎฏ'[i]}"
        api.client.put(f"/api/creatives/{c['creative_id']}", json=c)
    api.app._plans.clear()
    stored = api.client.get("/api/plans/postpaid-seg3-399").json()
    assert not [i for i in stored["reports"]["PLAN"]["issues"] if i["field"] == "headline"]
    assert first["creative_id"] in stored["reports"]

    second["copy_th"]["headline"] = stored["creatives"][0]["copy_th"]["headline"]
    api.client.put(f"/api/creatives/{second['creative_id']}", json=second)
    plan_issues = api.client.get("/api/plans/postpaid-seg3-399").json()["reports"]["PLAN"]["issues"]
    assert [i["severity"] for i in plan_issues if i["field"] == "headline"] == ["error"]


def test_run_history_merges_live_runs_with_the_generation_log(api):
    run_id = api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399", "model": "m-fast"}).json()["run_id"]
    wait(api.client, run_id)
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "prepaid-seg1-220"}).json()["run_id"])
    api.store.log_run("job-old", "batch_generate", "postpaid-seg3-399", "done",
                      datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 1, 1, 0, 2, tzinfo=timezone.utc),
                      {"model": "databricks-claude-opus-5-5",
                       "usage": {"calls": 18, "prompt_tokens": 120000, "completion_tokens": 14000}})

    rows = api.client.get("/api/runs", params={"brief_id": "postpaid-seg3-399"}).json()
    assert [r["run_id"] for r in rows] == [run_id, "job-old"]
    live, old = rows
    assert live["kind"] == "generate_plan" and live["status"] == "done" and live["model"] == "fake-model"
    assert live["duration_s"] is not None and live["usage"] == {"calls": 3, "prompt_tokens": 30, "completion_tokens": 6}
    assert old["duration_s"] == 120.0 and old["usage"]["calls"] == 18
    assert len(api.client.get("/api/runs", params={"limit": 2}).json()) == 2

    api.app.registry._runs.clear()
    logged = api.client.get("/api/runs", params={"brief_id": "postpaid-seg3-399"}).json()
    assert logged[0]["run_id"] == run_id and logged[0]["usage"] == live["usage"], "generation_log keeps the usage"


def _rewrite_with(api, monkeypatch, score, passed=True):
    from campaign_core.models import ValidationReport

    fakes_pipeline = api.app.core("pipeline")

    def regenerate_message(brief, message_id, feedback, *, model=None, prior=None):
        api.calls["regenerate"].append((message_id, feedback, prior))
        return (prior.model_copy(update={"body_en": f"rewrite {score}"}),
                ValidationReport(passed=passed, issues=[], judge_score=score))

    monkeypatch.setattr(fakes_pipeline, "regenerate_message", regenerate_message)


def _regenerate(api, **body):
    return wait(api.client, api.client.post("/api/messages/regenerate", json={
        "brief_id": "postpaid-seg3-399", "message_id": "MMS-S2", **body}).json()["run_id"])


def _stored(api, message_id="MMS-S2"):
    api.app._plans.clear()
    plan = api.client.get("/api/plans/postpaid-seg3-399").json()
    return next(m for m in plan["messages"] if m["message_id"] == message_id), plan["reports"][message_id]


def test_keep_if_better_saves_only_a_passing_rewrite_that_scores_at_least_as_well(api, monkeypatch):
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399"}).json()["run_id"])
    original, report = _stored(api)
    assert report["judge_score"] == 8.5

    _rewrite_with(api, monkeypatch, 8.0)
    lower = _regenerate(api, keep_if_better=True)
    assert lower["saved"] is False and lower["current_score"] == 8.5 and "below" in lower["reason"]
    assert lower["message"]["body_en"] == "rewrite 8.0", "the rejected rewrite is still returned"
    assert _stored(api) == (original, report)

    _rewrite_with(api, monkeypatch, 9.5, passed=False)
    failing = _regenerate(api, keep_if_better=True)
    assert failing["saved"] is False and "validation" in failing["reason"]
    assert _stored(api)[0] == original

    _rewrite_with(api, monkeypatch, 8.5)
    tie = _regenerate(api, keep_if_better=True)
    assert tie["saved"] is True
    assert _stored(api)[0]["body_en"] == "rewrite 8.5" and _stored(api)[1]["judge_score"] == 8.5

    _rewrite_with(api, monkeypatch, 3.0)
    assert _regenerate(api)["saved"] is True, "without the flag the rewrite is saved whatever its score"
    assert _stored(api)[1]["judge_score"] == 3.0


def test_extra_judges_must_also_score_the_rewrite_at_least_as_high(api, monkeypatch):
    wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": "postpaid-seg3-399"}).json()["run_id"])
    original, _ = _stored(api)
    judge = api.app.core("judge")
    scores = {"rewrite": 7.0, "current": 8.0}
    monkeypatch.setattr(judge, "judge_message", lambda brief, msg, *, model=None:
                        (scores["rewrite"] if msg.body_en.startswith("rewrite") else scores["current"], "n"))

    _rewrite_with(api, monkeypatch, 9.0)
    rejected = _regenerate(api, keep_if_better=True, extra_judges=["other-family-judge"])
    assert rejected["saved"] is False and "other-family-judge" in rejected["reason"]
    assert rejected["extra_judges"]["other-family-judge"] == {"current": 8.0, "rewrite": 7.0}
    assert _stored(api)[0] == original, "a rewrite the second judge scores lower is not saved"

    scores["rewrite"] = 8.4
    kept = _regenerate(api, keep_if_better=True, extra_judges=["other-family-judge"])
    assert kept["saved"] is True and _stored(api)[0]["body_en"] == "rewrite 9.0"


# ---------- Brand QA verdicts saved on the creative ----------

QA_PASS_TH = {"file_name": "MMS_x_V1_TH.png", "language": "th", "extracted_text": "ok",
              "report": {"passed": True, "issues": []}, "repair": []}
QA_FAIL_EN = {"file_name": "MMS_x_V1_EN.png", "language": "en", "extracted_text": "399 THB",
              "report": {"passed": False, "issues": [{"severity": "error", "rule": "F1", "message": "Price 499 is not in the offer"}]},
              "repair": [{"kind": "copy_mismatch", "field": "price_main"}]}


def _first_creative(api, brief_id="postpaid-seg3-399"):
    plan = wait(api.client, api.client.post("/api/plans/generate", json={"brief_id": brief_id}).json()["run_id"])
    return plan["creatives"][0]


def _qa_body(c, findings):
    return {"findings": findings, "background_path": c["background_path"], "copy_th": c["copy_th"], "copy_en": c["copy_en"]}


def _stored_creative(api, creative_id, brief_id="postpaid-seg3-399"):
    api.app._plans.clear()  # read back from storage, as after a reload
    plan = api.client.get(f"/api/plans/{brief_id}").json()
    return next(c for c in plan["creatives"] if c["creative_id"] == creative_id)


def test_brand_qa_verdict_is_saved_on_the_creative_and_survives_a_reload(api):
    c = _first_creative(api)
    assert c["qa"] is None
    saved = api.client.put(f"/api/creatives/{c['creative_id']}/qa", json=_qa_body(c, [QA_PASS_TH, QA_FAIL_EN])).json()
    assert saved["verdict"] == "issues" and saved["errors"] == 1 and saved["warnings"] == 0
    assert saved["languages"] == {"th": {"verdict": "checked", "errors": 0, "warnings": 0},
                                  "en": {"verdict": "issues", "errors": 1, "warnings": 0}}

    stored = _stored_creative(api, c["creative_id"])["qa"]
    assert stored["verdict"] == "issues" and stored["checked_at"]
    assert stored["findings"][1]["repair"] == [{"kind": "copy_mismatch", "field": "price_main"}]


def test_editing_the_copy_or_repainting_clears_the_verdict_and_the_browser_cannot_set_it(api):
    c = _first_creative(api)
    cid = c["creative_id"]
    api.client.put(f"/api/creatives/{cid}/qa", json=_qa_body(c, [QA_PASS_TH]))

    # A save that arrives without the qa field (or with a stale one) keeps the verdict while the copy is unchanged.
    current = _stored_creative(api, cid)
    current["qa"] = None
    api.client.put(f"/api/creatives/{cid}", json=current)
    assert _stored_creative(api, cid)["qa"]["verdict"] == "checked"

    current["copy_th"]["headline"] = "หัวข้อใหม่ที่ยังไม่ได้ตรวจ"
    api.client.put(f"/api/creatives/{cid}", json=current)
    assert _stored_creative(api, cid)["qa"] is None

    api.client.put(f"/api/creatives/{cid}/qa", json=_qa_body(_stored_creative(api, cid), [QA_PASS_TH]))
    wait(api.client, api.client.post(f"/api/creatives/{cid}/background", json={"fast": True}).json()["run_id"])
    assert _stored_creative(api, cid)["qa"] is None, "a repaint makes the old read-back describe a different image"


def test_a_verdict_for_copy_that_changed_mid_check_is_refused(api):
    c = _first_creative(api)
    cid = c["creative_id"]
    edited = _stored_creative(api, cid)
    edited["copy_th"]["headline"] = "หัวข้อที่แก้ระหว่างตรวจ"
    api.client.put(f"/api/creatives/{cid}", json=edited)

    refused = api.client.put(f"/api/creatives/{cid}/qa", json=_qa_body(c, [QA_PASS_TH]))
    assert refused.status_code == 409
    assert _stored_creative(api, cid)["qa"] is None

    assert api.client.put(f"/api/creatives/{cid}/qa", json=_qa_body(c, [])).status_code == 422
    assert api.client.put("/api/creatives/nope/qa", json=_qa_body(c, [QA_PASS_TH])).status_code == 404


def test_creatives_saved_before_brand_qa_load_without_a_verdict(briefs):
    from campaign_core.models import Creative

    payload = make_plan(briefs["prepaid-seg1-220"]).creatives[0].model_dump(mode="json")
    payload.pop("qa")
    assert Creative.model_validate(payload).qa is None


def test_verdict_counts_errors_and_warnings_per_language(briefs):
    from datetime import datetime, timezone
    from campaign_core.models import CreativeQA, StoredQAFinding

    now = datetime.now(timezone.utc)
    passing = StoredQAFinding.model_validate(QA_PASS_TH)
    warn = StoredQAFinding.model_validate({**QA_PASS_TH, "report": {"passed": True, "issues": [
        {"severity": "warning", "rule": "L1", "message": "line break"}]}})
    noted = CreativeQA.from_findings([passing, warn], now)
    assert noted.verdict == "checked" and noted.warnings == 1 and noted.errors == 0
    failed = CreativeQA.from_findings([passing, StoredQAFinding.model_validate(QA_FAIL_EN)], now)
    assert failed.verdict == "issues" and failed.errors == 1 and failed.languages["en"].verdict == "issues"
