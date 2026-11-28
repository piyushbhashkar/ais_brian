"""Workflow routes against the SQLite fallback of campaign_core.lakebase (STORAGE=local)."""
import importlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402

BRIEF = "postpaid-seg3-399"
ME = {"X-Forwarded-Email": "reviewer@ais.co.th"}


@pytest.fixture()
def wf(tmp_path, monkeypatch, briefs, store_mode):
    from campaign_core import lakebase, storage

    storage.get_store.cache_clear()
    lakebase.reset()
    main = importlib.import_module("app")
    main._plans.clear()
    store = storage.get_store()
    store.upsert_brief(briefs[BRIEF])
    import routes_workflow

    api = FastAPI()
    api.include_router(routes_workflow.router)
    yield SimpleNamespace(client=TestClient(api), main=main, store=store, lakebase=lakebase, brief=briefs[BRIEF])
    lakebase.reset()


def move(wf, status, reason=None, headers=None):
    return wf.client.post(f"/api/campaigns/{BRIEF}/status", json={"status": status, "reason": reason},
                          headers=headers or {})


def test_comments_round_trip_with_the_forwarded_actor(wf):
    r = wf.client.post(f"/api/campaigns/{BRIEF}/comments", json={"target": "SMS-D0", "body": "Shorten the CTA"},
                       headers=ME)
    assert r.status_code == 200
    wf.client.post(f"/api/campaigns/{BRIEF}/comments", json={"body": "Looks fine"})
    rows = wf.client.get(f"/api/campaigns/{BRIEF}/comments").json()
    assert [(c["target"], c["author"], c["body"]) for c in rows] == [
        ("SMS-D0", "reviewer@ais.co.th", "Shorten the CTA"), ("plan", "local", "Looks fine")]
    assert rows[0]["created_at"]


def test_empty_comment_and_unknown_brief_are_rejected(wf):
    assert wf.client.post(f"/api/campaigns/{BRIEF}/comments", json={"body": "   "}).status_code == 400
    assert wf.client.post("/api/campaigns/nope/comments", json={"body": "x"}).status_code == 404


def test_status_follows_the_lifecycle_table(wf):
    r = move(wf, "approved")
    assert r.status_code == 409
    assert r.json()["detail"]["from"] == "ready"
    assert move(wf, "exported").status_code == 409
    assert move(wf, "in_review", headers=ME).status_code == 200
    assert wf.store.get_brief(BRIEF).status == "in_review"
    assert move(wf, "ready").status_code == 200


def test_approve_needs_zero_errors_or_an_override_reason(wf):
    wf.main._plans[BRIEF] = make_plan(wf.brief)
    assert move(wf, "in_review").status_code == 200
    blocked = move(wf, "approved", reason="  ")
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["errors"][0]["rule"] == "R5"
    ok = move(wf, "approved", reason="VAT line added in the final artwork", headers=ME)
    assert ok.status_code == 200
    assert ok.json()["actor"] == "reviewer@ais.co.th"
    assert ok.json()["reason"] == "VAT line added in the final artwork"
    events = wf.client.get(f"/api/campaigns/{BRIEF}/history").json()["status_changes"]
    assert [(e["from_status"], e["to_status"]) for e in events] == [("ready", "in_review"), ("in_review", "approved")]


def test_clean_plan_approves_without_a_reason(wf):
    plan = make_plan(wf.brief)
    clean = {k: r.model_copy(update={"issues": [], "passed": True}) for k, r in plan.reports.items()}
    wf.main._plans[BRIEF] = plan.model_copy(update={"reports": clean})
    move(wf, "in_review")
    assert move(wf, "approved").status_code == 200
    assert move(wf, "exported").status_code == 200


def test_approving_without_a_plan_is_refused(wf):
    move(wf, "in_review")
    assert move(wf, "approved", reason="ok").status_code == 409


def test_legacy_generated_status_counts_as_in_review(wf):
    wf.store.upsert_brief(wf.brief.model_copy(update={"status": "generated"}))
    wf.main._plans[BRIEF] = make_plan(wf.brief)
    r = move(wf, "approved", reason="override")
    assert r.status_code == 200
    assert r.json()["from_status"] == "in_review"


def test_record_version_numbers_each_item_and_history_returns_them(wf):
    msg = make_plan(wf.brief).messages[0]
    assert wf.lakebase.record_version(BRIEF, msg.message_id, msg, "a@ais.co.th") == 1
    edited = msg.model_copy(update={"body_en": "edited"})
    assert wf.lakebase.record_version(BRIEF, msg.message_id, edited, "b@ais.co.th") == 2
    assert wf.lakebase.record_version(BRIEF, "creative-1", {"headline": "h"}, "local") == 1
    versions = wf.client.get(f"/api/campaigns/{BRIEF}/history").json()["versions"]
    mine = [v for v in versions if v["item_id"] == msg.message_id]
    assert [(v["version"], v["actor"], v["payload"]["body_en"]) for v in mine] == [
        (1, "a@ais.co.th", msg.body_en), (2, "b@ais.co.th", "edited")]


def test_guardrails_default_is_data_guardrails_json_unchanged(wf):
    from campaign_core.guardrails import DEFAULTS_PATH

    assert wf.client.get("/api/config/guardrails").json() == json.loads(DEFAULTS_PATH.read_text(encoding="utf-8"))


def test_guardrails_put_round_trips(wf):
    cfg = wf.client.get("/api/config/guardrails").json()
    cfg["prohibited_terms"].append({"term": "Unlimited", "reason": "fair-use applies", "severity": "warning",
                                    "when": "always", "case_sensitive": False})
    cfg["sms_length"]["th"]["max"] = 68
    saved = wf.client.put("/api/config/guardrails", json=cfg, headers=ME)
    assert saved.status_code == 200
    again = wf.client.get("/api/config/guardrails").json()
    assert again == saved.json()
    assert again["sms_length"]["th"]["max"] == 68
    assert again["prohibited_terms"][-1]["term"] == "Unlimited"
    assert set(again["channel_mandatory_facts"]["SMS"]) == {"price_vat", "key_benefit", "cta", "end_date"}


def test_guardrails_rejects_an_inverted_length_range_and_a_bad_severity(wf):
    cfg = wf.client.get("/api/config/guardrails").json()
    cfg["sms_length"]["en"] = {"min": 130, "max": 120}
    assert wf.client.put("/api/config/guardrails", json=cfg).status_code == 400
    cfg = wf.client.get("/api/config/guardrails").json()
    cfg["prohibited_terms"][0]["severity"] = "fatal"
    assert wf.client.put("/api/config/guardrails", json=cfg).status_code == 422


def test_seed_guardrails_writes_once_and_never_over_a_reviewer_edit(wf):
    assert wf.lakebase.seed_guardrails() is True
    assert wf.lakebase.seed_guardrails() is False
    cfg = wf.client.get("/api/config/guardrails").json()
    cfg["sms_length"]["en"]["max"] = 110
    wf.client.put("/api/config/guardrails", json=cfg, headers=ME)
    assert wf.lakebase.seed_guardrails() is False
    assert wf.client.get("/api/config/guardrails").json()["sms_length"]["en"]["max"] == 110


def test_style_kits_create_and_list(wf):
    r = wf.client.post("/api/style-kits", json={"name": "Songkran warm", "descriptors": {"palette": ["#0a8"]},
                                                "image_paths": ["/Volumes/x/a.png"]})
    assert r.status_code == 200
    kit = r.json()
    assert kit["id"].startswith("kit-")
    assert wf.client.get("/api/style-kits").json() == [kit]


def test_results_are_recorded_and_listed(wf):
    body = {"results": [{"channel": "SMS", "variant": "A", "sends": 1000, "opens": 0, "clicks": 52,
                         "conversions": 9, "revenue_thb": 3591.0},
                        {"channel": "MMS", "variant": "B", "sends": 800, "opens": 310, "clicks": 40,
                         "conversions": 6, "revenue_thb": 2394.0}]}
    assert wf.client.post(f"/api/campaigns/{BRIEF}/results", json=body).status_code == 200
    rows = wf.client.get(f"/api/campaigns/{BRIEF}/results").json()
    assert [(r["channel"], r["conversions"]) for r in rows] == [("SMS", 9), ("MMS", 6)]
    assert wf.client.post(f"/api/campaigns/{BRIEF}/results", json={"results": [{"channel": "SMS", "sends": -1}]}
                          ).status_code == 422
