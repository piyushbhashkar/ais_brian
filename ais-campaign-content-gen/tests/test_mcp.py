import importlib
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import anyio
import httpx2
import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402

TOOLS = {"list_briefs", "draft_brief", "generate_comm_plan", "get_run", "get_comm_plan", "validate_message",
         "generate_creative_background", "list_catalog_offers", "create_campaigns_from_offers", "get_activation_pack",
         "request_review"}


@pytest.fixture()
def studio(tmp_path, monkeypatch, briefs, store_mode):
    from campaign_core import storage

    storage.get_store.cache_clear()
    app_module = importlib.import_module("app")
    app_module._plans.clear()

    def draft_brief(offering_id, segment=None, *, progress):
        progress("drafting brief")
        seed = briefs["prepaid-seg1-220"]
        return seed.model_copy(update={"brief_id": f"nbo-{offering_id.lower()}", "status": "draft",
                                       "segment_name": segment or seed.segment_name})

    fakes = {
        "pipeline": SimpleNamespace(generate_comm_plan=lambda brief, **kw: make_plan(brief)),
        "nbo": SimpleNamespace(draft_brief=draft_brief),
    }
    real_core = app_module.core
    monkeypatch.setattr(app_module, "core", lambda name: fakes.get(name) or real_core(name))
    app_module._seed_briefs()
    return app_module


def run_session(app_module, body):
    """Drive the FastAPI app over Streamable HTTP in-process, the way a remote MCP client would."""
    async def main():
        transport = httpx2.ASGITransport(app=app_module.app)
        async with app_module.app.router.lifespan_context(app_module.app):
            async with httpx2.AsyncClient(transport=transport, base_url="http://testserver") as http:
                async with streamable_http_client("http://testserver/mcp", http_client=http) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        return await body(session, http)

    return anyio.run(main)


async def call(session, name, **args):
    result = await session.call_tool(name, args)
    assert not result.is_error, result.content
    return result.structured_content


async def poll(session, run_id):
    for _ in range(200):
        run = await call(session, "get_run", run_id=run_id)
        if run["status"] in ("done", "error"):
            assert run["error"] is None, run["error"]
            return run
        await anyio.sleep(0.02)
    raise AssertionError("run did not finish")


def test_lists_tools_and_briefs(studio, briefs):
    async def body(session, _http):
        tools = {t.name for t in (await session.list_tools()).tools}
        return tools, await call(session, "list_briefs")

    tools, listed = run_session(studio, body)
    assert tools == TOOLS
    rows = listed["result"]
    assert {r["brief_id"] for r in rows} == set(briefs)
    assert all(r["status"] == "ready" and r["offer_id"] for r in rows)


def test_validate_message_passes_golden_and_flags_wrong_price(studio, golden_message):
    msg = golden_message("postpaid-seg2-fixxy499", "PNS-S1")
    wrong = msg.model_copy(update={"body_en": msg.body_en.replace("499", "199")})

    async def body(session, _http):
        good = await call(session, "validate_message", brief_id="postpaid-seg2-fixxy499",
                          message_json=msg.model_dump(mode="json"))
        bad = await call(session, "validate_message", brief_id="postpaid-seg2-fixxy499",
                         message_json=wrong.model_dump(mode="json"))
        missing = await session.call_tool("validate_message", {"brief_id": "nope",
                                                               "message_json": msg.model_dump(mode="json")})
        return good, bad, missing

    good, bad, missing = run_session(studio, body)
    assert good["passed"] is True, good["issues"]
    assert bad["passed"] is False
    assert any(i["severity"] == "error" for i in bad["issues"])
    assert missing.is_error and "brief nope not found" in missing.content[0].text


def test_draft_brief_stays_draft_and_blocks_generation(studio, briefs):
    seed_end = briefs["prepaid-seg1-220"].offer.offer_end_date

    async def body(session, _http):
        started = await call(session, "draft_brief", offering_id="OFF-9", segment="Casual", launch_date="2026-12-01")
        run = await poll(session, started["run_id"])
        refused = await session.call_tool("generate_comm_plan", {"brief_id": run["result"]["brief_id"]})
        return run, refused

    run, refused = run_session(studio, body)
    assert run["result"] == {"brief_id": "nbo-off-9", "campaign_name": run["result"]["campaign_name"],
                             "status": "needs_facts"}
    saved = studio.get_store().get_brief("nbo-off-9")
    assert saved.status == "needs_facts" and saved.launch_date == date(2026, 12, 1) and saved.segment_name == "Casual"
    assert refused.is_error and "human must approve" in refused.content[0].text
    assert saved.offer.offer_end_date != seed_end
    assert briefs["prepaid-seg1-220"].offer.offer_end_date == seed_end, "draft_brief must not mutate its source brief"


def test_generate_plan_then_compact_plan(studio, briefs):
    async def body(session, _http):
        started = await call(session, "generate_comm_plan", brief_id="postpaid-seg3-399")
        run = await poll(session, started["run_id"])
        return run, await call(session, "get_comm_plan", brief_id="postpaid-seg3-399")

    run, plan = run_session(studio, body)
    expected = sum(len(s.channels) for s in briefs["postpaid-seg3-399"].stages)
    assert run["result"]["messages"] == expected and run["result"]["messages_passed"] == expected - 1
    first, *rest = plan["messages"]
    assert len(plan["messages"]) == expected and all(m["passed"] for m in rest)
    assert first["passed"] is False and first["errors"] == ["R5: VAT phrase missing beside price"]
    assert plan["creatives"] and all(c["creative_id"] for c in plan["creatives"])


def test_rest_routes_and_ui_still_served(studio):
    async def body(_session, http):
        return [await http.get(p) for p in ("/", "/api/health", "/api/briefs", "/openapi.json")]

    index, health, listed, openapi = run_session(studio, body)
    assert index.status_code == 200 and "text/html" in index.headers["content-type"]
    assert health.json()["ok"] is True
    assert len(listed.json()) == 3
    assert "/mcp" not in openapi.json()["paths"]


def test_generate_over_an_existing_plan_needs_replace(studio):
    async def body(session, _http):
        await poll(session, (await call(session, "generate_comm_plan", brief_id="postpaid-seg3-399"))["run_id"])
        before = await call(session, "get_comm_plan", brief_id="postpaid-seg3-399")
        refused = await session.call_tool("generate_comm_plan", {"brief_id": "postpaid-seg3-399"})
        unchanged = await call(session, "get_comm_plan", brief_id="postpaid-seg3-399")
        replaced = await call(session, "generate_comm_plan", brief_id="postpaid-seg3-399", replace=True)
        await poll(session, replaced["run_id"])
        return before, refused, unchanged

    before, refused, unchanged = run_session(studio, body)
    assert refused.is_error and "already has a plan" in refused.content[0].text
    assert "replace=true" in refused.content[0].text
    assert unchanged == before
    assert len(studio.plan_history.history(studio.get_store(), "postpaid-seg3-399")) == 1
