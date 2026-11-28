"""Template, binding, run and approval routes on LakebaseStore over the SQLite stand-in for Postgres."""
import importlib
import re
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402

BRIEF = "postpaid-seg3-399"
ME = {"X-Forwarded-Email": "reviewer@ais.co.th"}


@pytest.fixture()
def env(tmp_path, monkeypatch, briefs):
    monkeypatch.setenv("STORAGE", "lakebase")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("LAKEBASE_SQLITE_PATH", str(tmp_path / "store" / "lakebase.sqlite"))
    monkeypatch.delenv("AUTO_RELEASE", raising=False)
    from campaign_core import domain_store, lakebase, segments, storage, validator
    from campaign_core.models import CatalogSource, CreativeQA, QALanguage, ValidationReport

    storage.get_store.cache_clear()
    lakebase.reset()
    main = importlib.import_module("app")
    main._plans.clear()
    store = storage.get_store()
    brief = briefs[BRIEF].model_copy(update={"catalog": CatalogSource(offer_code="OFF-399", segment_code="PO-SEG003")})
    store.upsert_brief(brief)
    qa = CreativeQA(verdict="checked", checked_at=make_plan(brief).generated_at, errors=0, warnings=0,
                    languages={"th": QALanguage(verdict="checked", errors=0, warnings=0)})
    plan = make_plan(brief)
    store.save_plan(plan.model_copy(update={"creatives": [c.model_copy(update={"qa": qa}) for c in plan.creatives]}))
    clean = ValidationReport(passed=True, issues=[])
    monkeypatch.setattr(validator, "validate_message", lambda b, m, g=None: clean)
    monkeypatch.setattr(validator, "validate_creative", lambda b, c, *a, **k: clean)
    monkeypatch.setattr(validator, "plan_report", lambda b, ms, cs, *a, **k: clean)
    monkeypatch.setattr(segments, "member_count", lambda store, code: 300 if code == "PO-SEG003" else 0)
    imported = domain_store.import_brief(brief, store.load_plan(BRIEF), domain_store.Service("migration"),
                                         catalog_codes=segments.catalog_codes(store))
    with TestClient(main.app) as http:
        yield SimpleNamespace(http=http, store=store, ds=domain_store, imported=imported, brief=brief, lakebase=lakebase)
    storage.get_store.cache_clear()
    lakebase.reset()
    main._plans.clear()


def version_url(env, v=1):
    return f"/api/templates/{env.imported['template_id']}/versions/{v}"


def approve(env, headers=ME, languages=("th", "en", "both")):
    row_version = env.http.get(version_url(env)).json()["row_version"]
    return env.http.post(f"{version_url(env)}/approve", headers=headers,
                         json={"row_version": row_version, "languages": list(languages), "note": "copy and facts read"})


def check(env):
    return env.http.post(f"/api/campaign-runs/{env.imported['run_key']}/check")


def test_a_brief_maps_to_a_template_an_in_review_v1_a_binding_and_a_queued_run(env):
    assert env.imported["version_state"] == "in_review" and env.imported["needs_segment"] is False
    [t] = env.http.get("/api/templates").json()
    assert (t["template_id"], t["needs_segment"], t["bindings"]) == (f"tpl-{BRIEF}", False, [f"bind-{BRIEF}"])
    [binding] = env.http.get("/api/bindings", params={"template_id": t["template_id"]}).json()
    assert (binding["segment_code"], binding["language_mode"]) == ("PO-SEG003", "both")
    run = env.http.get(f"/api/campaign-runs/{env.imported['run_key']}").json()
    assert (run["state"], run["brief_id"], [e["to_state"] for e in run["events"]]) == ("queued", BRIEF, ["queued"])
    again = env.ds.import_brief(env.brief, env.store.load_plan(BRIEF), env.ds.Service("migration"), catalog_codes=set())
    assert again == env.imported, "importing twice changes nothing"


def test_the_from_brief_route_returns_the_same_template_version_binding_and_run(env):
    res = env.http.post(f"/api/templates/from-brief/{BRIEF}")
    assert res.status_code == 200 and res.json() == env.imported
    assert env.http.post("/api/templates/from-brief/no-such-brief").status_code == 404


def test_a_brief_without_a_segment_code_gets_no_binding_and_shows_needs_segment(env, briefs):
    other = briefs["prepaid-seg1-220"]
    env.store.upsert_brief(other)
    result = env.ds.import_brief(other, None, env.ds.Service("migration"), catalog_codes=set())
    assert (result["needs_segment"], result["binding_id"], result["version_state"]) == (True, None, "draft")
    view = env.http.get(f"/api/templates/tpl-{other.brief_id}").json()
    assert view["needs_segment"] is True and view["bindings"] == []


def test_a_binding_needs_a_segment_code_from_the_catalog(env):
    body = {"template_id": env.imported["template_id"], "language_mode": "th",
            "schedule": {"kind": "weekly", "start_date": "2026-12-01", "weekday": 0}}
    assert env.http.post("/api/bindings", json={**body, "segment_code": "NOT-IN-CATALOG"}).status_code == 422
    assert env.http.post("/api/bindings", json={**body, "segment_code": ""}).status_code == 422
    assert env.http.post("/api/bindings", json=body).status_code == 422
    ok = env.http.post("/api/bindings", json={**body, "segment_code": "PO-SEG003"})
    assert ok.status_code == 200 and ok.json()["segment_code"] == "PO-SEG003"
    with pytest.raises(sqlite3.IntegrityError):
        env.lakebase.backend().run("INSERT INTO segment_bindings (binding_id, template_id, segment_code, language_mode, "
                                   "schedule, created_by, created_at, updated_at) VALUES ('x', %s, NULL, 'th', '{}', 'a', "
                                   "'t', 't')", (env.imported["template_id"],))


def test_approving_needs_a_person_and_never_comes_from_an_agent(env):
    assert approve(env, headers={}).status_code == 403, "no user identity, no approval"
    sp_identity = {"X-Forwarded-Email": "37c7bc3b-ceba-4203-a572-0a5caf594e1c"}
    assert approve(env, headers=sp_identity).status_code == 403, "a service principal id is not a person"
    import routes_domain
    from fastapi import HTTPException
    from starlette.requests import Request

    mcp_request = Request({"type": "http", "method": "POST", "path": "/mcp", "headers": [
        (b"x-forwarded-email", b"reviewer@ais.co.th")], "query_string": b""})
    with pytest.raises(HTTPException) as refused:
        routes_domain.human_actor(mcp_request)
    assert refused.value.status_code == 403
    with pytest.raises(sqlite3.IntegrityError):
        env.lakebase.backend().run("INSERT INTO approvals (template_id, version, actor, actor_kind, approved_languages, "
                                   "created_at) VALUES (%s, 1, 'campaign-agent', 'service', '[\"th\"]', 't')",
                                   (env.imported["template_id"],))
    assert env.http.get(version_url(env)).json()["approval"] is None
    res = approve(env)
    assert res.status_code == 200, res.text
    assert (res.json()["version"]["state"], res.json()["approval"]["actor"]) == ("approved", "reviewer@ais.co.th")


def test_agent_paths_never_reach_approval_or_release_code():
    """The MCP server, the batch job and the Campaign Agent must not call into approval or release."""
    pattern = re.compile(r"approve_version|release_run|human_release|_insert_approval|routes_domain|\bHuman\(")
    sources = [ROOT / "app" / "mcp_server.py", *(ROOT / "jobs").rglob("*.py"), *(ROOT / "agents").rglob("*.py")]
    offenders = [str(p.relative_to(ROOT)) for p in sources if pattern.search(p.read_text(encoding="utf-8"))]
    assert offenders == []


def test_with_auto_release_off_a_passing_run_is_held_with_the_inherited_approval_prefilled(env):
    approve(env)
    held = check(env)
    assert held.status_code == 200, held.text
    run = held.json()
    assert run["state"] == "held"
    assert [r["code"] for r in run["decision"]["reasons"]] == ["auto_release_off"]
    assert run["decision"]["label"].startswith("inherits approval from v1 by reviewer@ais.co.th at ")
    events = env.http.get(f"/api/campaign-runs/{run['run_key']}").json()["events"]
    assert [e["to_state"] for e in events] == ["queued", "generating", "rendering", "checking", "held"]
    assert env.http.post(f"/api/campaign-runs/{run['run_key']}/release",
                         json={"row_version": run["row_version"]}).status_code == 403
    released = env.http.post(f"/api/campaign-runs/{run['run_key']}/release", headers=ME,
                             json={"row_version": run["row_version"]})
    assert released.status_code == 200, released.text
    assert (released.json()["state"], released.json()["released_by"], released.json()["release_reason"]) == (
        "released", "reviewer@ais.co.th", run["decision"]["label"])


def test_with_auto_release_on_a_passing_run_releases_itself(env, monkeypatch):
    monkeypatch.setenv("AUTO_RELEASE", "true")
    approve(env)
    run = check(env).json()
    assert (run["state"], run["released_by"]) == ("released", "release-rule")
    assert run["release_reason"].startswith("inherits approval from v1")


def test_an_unapproved_version_holds_and_releasing_it_needs_an_override_reason(env, monkeypatch):
    monkeypatch.setenv("AUTO_RELEASE", "true")
    run = check(env).json()
    assert run["state"] == "held" and [r["code"] for r in run["decision"]["reasons"]] == ["first_version"]
    url = f"/api/campaign-runs/{run['run_key']}/release"
    assert env.http.post(url, headers=ME, json={"row_version": run["row_version"]}).status_code == 422
    ok = env.http.post(url, headers=ME, json={"row_version": run["row_version"], "reason": "Launch call with legal"})
    assert ok.status_code == 200 and ok.json()["release_reason"] == "Launch call with legal"


def test_versions_are_immutable_once_submitted_and_edits_are_versioned(env):
    v1 = env.http.get(version_url(env)).json()
    assert env.http.put(version_url(env), json={"row_version": v1["row_version"], "languages": ["th"]}).status_code == 409
    v2 = env.http.post(f"/api/templates/{env.imported['template_id']}/versions",
                       json={"body": v1["body"], "languages": ["th"], "reference_facts": v1["reference_facts"]}).json()
    assert (v2["version"], v2["state"], v2["body_hash"]) == (2, "draft", v1["body_hash"])
    edit = env.http.put(version_url(env, 2), json={"row_version": v2["row_version"], "languages": ["th", "en"]})
    assert edit.status_code == 200
    stale = env.http.put(version_url(env, 2), json={"row_version": v2["row_version"], "languages": ["en"]})
    assert stale.status_code == 409, "a save from a stale read is refused"
    submit = env.http.post(f"{version_url(env, 2)}/submit", json={"row_version": edit.json()["row_version"]})
    assert submit.json()["state"] == "in_review"


def test_approving_a_newer_version_retires_the_older_one(env):
    approve(env)
    v1 = env.http.get(version_url(env)).json()
    v2 = env.http.post(f"/api/templates/{env.imported['template_id']}/versions",
                       json={"body": v1["body"], "languages": ["th"], "reference_facts": v1["reference_facts"]}).json()
    v2 = env.http.post(f"{version_url(env, 2)}/submit", json={"row_version": v2["row_version"]}).json()
    res = env.http.post(f"{version_url(env, 2)}/approve", headers=ME,
                        json={"row_version": v2["row_version"], "languages": ["th"]})
    assert res.status_code == 200
    assert env.http.get(version_url(env)).json()["state"] == "retired"


def test_creating_a_run_twice_makes_one_run(env):
    body = {"scheduled_for": "2026-12-01", "brief_id": BRIEF}
    url = f"/api/bindings/{env.imported['binding_id']}/runs"
    first, second = env.http.post(url, json=body).json(), env.http.post(url, json=body).json()
    assert first["run_key"] == second["run_key"]
    assert len(env.http.get("/api/campaign-runs", params={"binding_id": env.imported["binding_id"]}).json()) == 2, \
        "the imported run plus this one"
