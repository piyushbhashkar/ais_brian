import re
import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402
from test_mcp import call, run_session, studio  # noqa: E402,F401
from test_offers import GOOD  # noqa: E402

import routes_activation  # noqa: E402
from campaign_core.storage import volume_path  # noqa: E402
from routes_activation import send_date  # noqa: E402

BRIEF = "postpaid-seg3-399"


@pytest.fixture()
def app_module(studio):  # noqa: F811
    return studio


def approve(app_module, briefs, http, body_en="{{first_name}}, Body {mid}"):
    brief = briefs[BRIEF]
    plan = make_plan(brief)
    plan = plan.model_copy(update={"messages": [m.model_copy(update={"body_en": body_en.replace("{mid}", m.message_id)})
                                                for m in plan.messages]})
    store = app_module.get_store()
    app_module._store_plan(plan)
    creative = plan.creatives[0]
    store.set_rendered_path(creative, "th", f"/Volumes/x/{creative.creative_id}_TH.png")
    store.upsert_brief(brief.model_copy(update={"status": "in_review"}))
    res = http.post(f"/api/campaigns/{BRIEF}/status", json={"status": "approved", "reason": "VAT line checked by hand"},
                    headers={"X-Forwarded-Email": "reviewer@ais.co.th"})
    assert res.status_code == 200, res.text
    return plan, creative


@pytest.mark.parametrize("offset,days", [("D0", -1), ("D1", 0), ("D1+5", 5), ("D2+3", 4)])
def test_send_date_counts_from_launch_day_one(offset, days):
    assert (send_date(date(2026, 12, 1), offset) - date(2026, 12, 1)).days == days


def test_unapproved_brief_has_no_activation_pack(app_module):
    with TestClient(app_module.app) as http:
        res = http.get(f"/api/campaigns/{BRIEF}/activation")
    assert res.status_code == 409
    assert "approve" in res.json()["detail"]


def test_approved_brief_returns_one_row_per_message_creative_and_language(app_module, briefs):
    with TestClient(app_module.app) as http:
        plan, creative = approve(app_module, briefs, http, body_en="{{ first_name }}, Body {mid} {{points}}")
        pack = http.get(f"/api/campaigns/{BRIEF}/activation").json()
    rows = pack["rows"]
    assert pack["view"] == "ais_nbo_demo_catalog.campaign_studio.content_activation"
    assert pack["row_count"] == len(rows) == sum(2 * max(1, sum(c.message_id == m.message_id for c in plan.creatives))
                                                 for m in plan.messages)
    assert len({r["content_key"] for r in rows}) == len(rows)
    assert pack["merge_variables"] == ["first_name", "points"]
    assert pack["braze_tags"] == {"first_name": "{{${first_name}}}", "points": "{{custom_attribute.${points}}}"}

    sms = next(r for r in rows if r["channel"] == "SMS" and r["language"] == "en")
    assert sms["creative_slot"] == "text" and sms["variant"] is None and sms["creative_id"] is None
    assert sms["content_key"] == f"{BRIEF}:{sms['message_id']}:text:en"
    assert sms["body"] == f"{{{{first_name}}}}, Body {sms['message_id']} {{{{points}}}}"
    assert sms["body_braze"] == f"{{{{${{first_name}}}}}}, Body {sms['message_id']} {{{{custom_attribute.${{points}}}}}}"
    assert sms["approved_by"] == "reviewer@ais.co.th" and sms["approved_at"] and sms["status"] == "approved"
    assert sms["send_date"] == send_date(briefs[BRIEF].launch_date, sms["send_offset"]).isoformat()

    th = next(r for r in rows if r["creative_id"] == creative.creative_id and r["language"] == "th")
    assert th["content_key"] == f"{BRIEF}:{creative.message_id}:{creative.channel.lower()}_v{creative.variant}:th"
    assert th["creative_volume_path"] == f"/Volumes/x/{creative.creative_id}_TH.png"
    assert th["creative_asset_url"] is None
    assert pack["creatives_published"] == 0 and pack["creatives_total"] == sum(1 for r in rows if r["creative_id"])
    assert pack["mcp_call"] == {"tool": "get_activation_pack", "arguments": {"brief_id": BRIEF}}


def test_each_creative_variant_is_its_own_content_row(app_module, briefs):
    plan = make_plan(briefs[BRIEF])
    first = plan.creatives[0]
    second = first.model_copy(update={"creative_id": first.creative_id.replace("-V1", "-V2"), "variant": 2})
    rows = routes_activation.local_rows(briefs[BRIEF], plan.model_copy(update={"creatives": [first, second]}), {},
                                        {"approved_by": None, "approved_at": None})
    slots = sorted(r["creative_slot"] for r in rows if r["message_id"] == first.message_id and r["language"] == "th")
    assert slots == [f"{first.channel.lower()}_v1", f"{first.channel.lower()}_v2"]


SQL = (ROOT / "scripts" / "setup_activation.sql").read_text()


def test_local_rows_have_the_view_columns(briefs):
    view = re.search(r"VIEW \S+\.content_activation \((.*?)\)\nCOMMENT", SQL, re.S)[1]
    columns = re.findall(r"^  (\w+) COMMENT", view, re.M)
    brief = briefs[BRIEF]
    row = routes_activation.local_rows(brief, make_plan(brief), {}, {"approved_by": None, "approved_at": None})[0]
    assert list(row) == columns


def test_braze_tags_match_the_merge_variable_map_seed():
    seeded = dict(re.findall(r"'braze', '(\w+)', '([^']+)'", SQL))
    assert seeded == routes_activation.BRAZE_TAGS


def test_no_semicolon_inside_sql_strings():
    """The run line in the script header splits statements on every semicolon."""
    body = "\n".join(line for line in SQL.splitlines() if not line.startswith("--"))
    assert not [s for s in re.findall(r"'[^']*'", body) if ";" in s]


def test_results_with_a_content_key_reach_the_pipeline_feed(app_module, briefs):
    with TestClient(app_module.app) as http:
        approve(app_module, briefs, http)
        key = next(r for r in http.get(f"/api/campaigns/{BRIEF}/activation").json()["rows"]
                   if r["creative_id"] and r["language"] == "th")
        res = http.post(f"/api/campaigns/{BRIEF}/results", json={"results": [
            {"content_key": key["content_key"], "channel": "SMS", "sends": 100, "clicks": 7, "conversions": 2}]})
        unknown = http.post(f"/api/campaigns/{BRIEF}/results", json={"results": [
            {"content_key": f"{BRIEF}:NOPE:text:th", "channel": "SMS", "sends": 1}]})
    assert res.status_code == 200, res.text
    saved = res.json()[0]
    assert (saved["content_key"], saved["channel"], saved["variant"]) == (key["content_key"], key["channel"], f"V{key['variant']}")
    store = app_module.get_store()
    feed = store.list_files(volume_path("campaign_results"))
    assert len(feed) == 1
    lines = store.read_file(feed[0]).decode().splitlines()
    assert lines[0] == "brief_id,channel,variant,send_date,sends,opens,clicks,conversions,revenue_thb,content_key"
    assert lines[1] == f"{BRIEF},{key['channel']},V{key['variant']},{key['send_date']},100,0,7,2,0.0,{key['content_key']}"
    assert unknown.status_code == 422 and "NOPE" in unknown.json()["detail"]


def test_results_pipeline_reads_content_key_last_and_groups_by_it():
    pipelines = ROOT / "pipelines" / "transformations"
    schema = re.search(r"schema => '([^']+)'", (pipelines / "bronze_campaign_results.sql").read_text())[1]
    columns = [c.split()[0] for c in schema.split(", ")]
    from routes_workflow import RESULTS_FEED_COLUMNS

    assert tuple(columns) == RESULTS_FEED_COLUMNS
    assert "GROUP BY brief_id, content_key," in (pipelines / "gold_campaign_results.sql").read_text()


def test_mcp_hand_off_tools_and_no_approve_tool(app_module, briefs, monkeypatch):
    from campaign_core import offers

    monkeypatch.setattr(offers, "list_gold", lambda store, segment, q, granularity, limit, today=None:
                        [{**GOOD, "segment_code": segment}][:limit])
    monkeypatch.setattr(offers, "gold_rows", lambda store, keys, today: [])

    async def body(session, http):
        tools = {t.name for t in (await session.list_tools()).tools}
        listed = await call(session, "list_catalog_offers", segment_code="PO-SEG003", limit=5)
        created = await call(session, "create_campaigns_from_offers",
                             offer_keys=[{"offer_code": "NOPE", "segment_code": "PO-SEG003"}])
        blocked = await session.call_tool("get_activation_pack", {"brief_id": BRIEF})
        review = await call(session, "request_review", brief_id=BRIEF, note="Please check the S3 price line")
        comments = (await http.get(f"/api/campaigns/{BRIEF}/comments")).json()
        return tools, listed, created, blocked, review, comments

    tools, listed, created, blocked, review, comments = run_session(app_module, body)
    assert not any("approve" in t or "status" in t for t in tools)
    assert listed["result"][0]["segment_code"] == "PO-SEG003"
    assert created["created"] == [] and created["skipped"][0]["reason"] == "Not in the catalog"
    assert blocked.is_error and "approve" in blocked.content[0].text
    assert review["author"] == "mcp-agent"
    assert [c["body"] for c in comments] == ["Please check the S3 price line"]


def test_mcp_activation_pack_matches_the_route(app_module, briefs):
    async def body(session, http):
        res = await http.post(f"/api/campaigns/{BRIEF}/status",
                              json={"status": "approved", "reason": "VAT line checked by hand"})
        return res, await call(session, "get_activation_pack", brief_id=BRIEF), \
            (await http.get(f"/api/campaigns/{BRIEF}/activation")).json()

    plan = make_plan(briefs[BRIEF])
    app_module._store_plan(plan)
    app_module.get_store().upsert_brief(briefs[BRIEF].model_copy(update={"status": "in_review"}))
    res, tool_pack, route_pack = run_session(app_module, body)
    assert res.status_code == 200, res.text
    assert tool_pack == route_pack
    assert tool_pack["row_count"] == 2 * len(plan.messages)
    assert tool_pack["view"].endswith(".content_activation")
