"""Offline tests for agents/campaign_agent: tool routing, the brief guard and the agent loop with fakes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agents" / "campaign_agent"))

from agent_server.guard import BriefGuard, GuardError, brief_id_for  # noqa: E402
from agent_server.tools import Toolbox, all_tool_specs, route, uc_sql  # noqa: E402

EXISTING = {"brief_id": "postpaid-seg2-fixxy499", "status": "ready"}
NEW_KEY = {"offer_code": "5G 220B", "segment_code": "DLT-PR-SEG001"}
NEW_ID = brief_id_for(NEW_KEY["offer_code"], NEW_KEY["segment_code"])


class FakeStudio:
    """Stands in for the Campaign Studio MCP server. Records every call."""

    def __init__(self):
        self.briefs = {EXISTING["brief_id"]: dict(EXISTING)}
        self.plans: dict[str, dict] = {EXISTING["brief_id"]: {"brief_id": EXISTING["brief_id"], "messages": []}}
        self.calls: list[tuple[str, dict]] = []
        self.comments: list[tuple[str, str]] = []

    def __call__(self, name, args):
        self.calls.append((name, args))
        if name == "list_briefs":
            return False, json.dumps({"result": list(self.briefs.values())})
        if name == "create_campaigns_from_offers":
            created = []
            for k in args["offer_keys"]:
                bid = brief_id_for(k["offer_code"], k["segment_code"])
                self.briefs[bid] = {"brief_id": bid, "status": "imported"}
                created.append({"brief_id": bid, "campaign_name": "x", "status": "imported"})
            return False, json.dumps({"created": created, "skipped": []})
        if name == "get_comm_plan":
            plan = self.plans.get(args["brief_id"])
            return (True, f"no plan for {args['brief_id']}") if plan is None else (False, json.dumps(plan))
        if name == "generate_comm_plan":
            if self.briefs[args["brief_id"]]["status"] in ("imported", "needs_facts"):
                return True, "a human must approve it in Campaign Studio first"
            self.plans[args["brief_id"]] = {"brief_id": args["brief_id"], "creatives": [], "messages": [
                {"message_id": "SMS-S1", "channel": "SMS", "passed": True, "judge_score": 4.5, "errors": []},
                {"message_id": "MMS-S1", "channel": "MMS", "passed": True, "judge_score": 4.0, "errors": []}]}
            return False, json.dumps({"run_id": "run-1"})
        if name == "get_run":
            return False, json.dumps({"run_id": args["run_id"], "status": "done", "result": {}})
        if name == "request_review":
            self.comments.append((args["brief_id"], args["note"]))
            return False, json.dumps({"comment_id": "c1"})
        return True, f"unexpected tool {name}"


def toolbox(studio=None, **kw):
    return Toolbox(studio or FakeStudio(), sql=lambda s: [{"sql": s}], sleep=lambda _: None, max_approval_wait=0, **kw)


def test_every_tool_spec_routes():
    names = [t["function"]["name"] for t in all_tool_specs()]
    assert len(names) == len(set(names))
    kinds = {n: route(n) for n in names}
    assert {n for n, k in kinds.items() if k == "uc"} == {
        "get_segment_overview", "get_campaign_performance", "get_offer_effectiveness", "get_churn_risk_summary",
        "get_channel_capacity"}
    assert kinds["create_campaigns_from_offers"] == "mcp" and kinds["wait_for_run"] == "local"
    for hidden in ("generate_creative_background", "get_activation_pack"):
        assert hidden not in names
    with pytest.raises(KeyError):
        route("approve_brief")


def test_uc_sql_casts_arguments():
    assert uc_sql("get_campaign_performance", {"days": 90}).endswith("get_campaign_performance(90) LIMIT 50")
    assert "get_segment_overview() LIMIT" in uc_sql("get_segment_overview", {})
    with pytest.raises(ValueError):
        uc_sql("get_offer_effectiveness", {"min_conversions": "1); DROP TABLE x; --"})
    out = toolbox().call("get_offer_effectiveness", {"min_conversions": "1); DROP"})
    assert out.startswith("Error")


def test_brief_id_matches_campaign_studio():
    from campaign_core.offers import brief_id_for as studio_brief_id_for

    for oc, sc in [("5G 220B 5GB 15M50GB UL ALL SWifi Mly_PE", "DLT-PR-SEG001"), ("a", "b")]:
        assert brief_id_for(oc, sc) == studio_brief_id_for(oc, sc)


def test_create_needs_list_briefs_first():
    tb = toolbox()
    assert tb.call("create_campaigns_from_offers", {"offer_keys": [NEW_KEY]}).startswith("Refused by guard")


def test_create_drops_pairs_that_already_have_a_brief():
    studio = FakeStudio()
    taken = {"offer_code": "OLD", "segment_code": "SEG"}
    studio.briefs[brief_id_for("OLD", "SEG")] = {"brief_id": brief_id_for("OLD", "SEG"), "status": "imported"}
    tb = toolbox(studio)
    tb.call("list_briefs", {})
    assert tb.call("create_campaigns_from_offers", {"offer_keys": [taken]}).startswith("Refused by guard")
    tb.call("create_campaigns_from_offers", {"offer_keys": [taken, NEW_KEY]})
    sent = [a for n, a in studio.calls if n == "create_campaigns_from_offers"]
    assert sent == [{"offer_keys": [NEW_KEY]}]
    assert tb.guard.created == {NEW_ID}


@pytest.mark.parametrize("args", [{"brief_id": EXISTING["brief_id"]},
                                  {"brief_id": EXISTING["brief_id"], "replace": True}])
def test_generate_refused_on_existing_brief(args):
    studio = FakeStudio()
    tb = toolbox(studio)
    tb.call("list_briefs", {})
    assert tb.call("generate_comm_plan", args).startswith("Refused by guard")
    assert not [n for n, _ in studio.calls if n == "generate_comm_plan"]


def test_generate_refused_with_replace_even_on_own_brief():
    tb = toolbox()
    tb.call("list_briefs", {})
    tb.call("create_campaigns_from_offers", {"offer_keys": [NEW_KEY]})
    assert "replace" in tb.call("generate_comm_plan", {"brief_id": NEW_ID, "replace": True})


def test_carried_brief_with_a_plan_is_not_regenerated():
    studio = FakeStudio()
    tb = toolbox(studio, guard=BriefGuard(carried={EXISTING["brief_id"]}))
    out = tb.call("generate_comm_plan", {"brief_id": EXISTING["brief_id"]})
    assert "already has a comm plan" in out
    assert not [n for n, _ in studio.calls if n == "generate_comm_plan"]


def test_review_only_on_own_briefs():
    tb = toolbox()
    tb.call("list_briefs", {})
    assert tb.call("request_review", {"brief_id": EXISTING["brief_id"], "note": "hi"}).startswith("Refused")


def test_full_flow_on_own_brief_after_approval():
    studio = FakeStudio()
    tb = toolbox(studio)
    tb.call("list_briefs", {})
    tb.call("create_campaigns_from_offers", {"offer_keys": [NEW_KEY]})
    assert "human must approve" in tb.call("generate_comm_plan", {"brief_id": NEW_ID})
    assert json.loads(tb.call("wait_for_approval", {"brief_id": NEW_ID}))["approved"] is False
    studio.briefs[NEW_ID]["status"] = "ready"  # a reviewer approves the facts in Campaign Studio
    assert json.loads(tb.call("wait_for_approval", {"brief_id": NEW_ID}))["approved"] is True
    run = json.loads(tb.call("generate_comm_plan", {"brief_id": NEW_ID}))
    assert json.loads(tb.call("wait_for_run", {"run_id": run["run_id"]}))["status"] == "done"
    summary = json.loads(tb.call("summarize_comm_plan", {"brief_id": NEW_ID}))
    assert summary["messages"] == 2 and summary["messages_passed"] == 2 and summary["error_count"] == 0
    assert summary["judge_score_min"] == 4.0 and summary["link"].endswith(f"/#/c/{NEW_ID}/journey")
    [(_, gen_args)] = [(n, a) for n, a in studio.calls if n == "generate_comm_plan"][1:]
    assert gen_args["replace"] is False


class ScriptedLLM:
    """Returns tool calls from a script, then a final answer."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **_):
        calls = self.steps.pop(0) if self.steps else []
        tool_calls = [SimpleNamespace(id=f"t{i}", function=SimpleNamespace(name=n, arguments=json.dumps(a)))
                      for i, (n, a) in enumerate(calls)]
        content = None if tool_calls else "Plan ready. A human must approve it in Campaign Studio."
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content,
                                                                                tool_calls=tool_calls))])


def test_agent_loop_emits_responses_items_and_blocks_existing_brief():
    from mlflow.types.responses import ResponsesAgentRequest

    from agent_server.agent import custom_outputs, run_agent

    studio = FakeStudio()
    tb = toolbox(studio)
    llm = ScriptedLLM([
        [("get_segment_overview", {}), ("list_briefs", {})],
        [("create_campaigns_from_offers", {"offer_keys": [NEW_KEY]})],
        [("generate_comm_plan", {"brief_id": EXISTING["brief_id"], "replace": True})],
        [("request_review", {"brief_id": NEW_ID, "note": "Please confirm facts and set Ready."})],
    ])
    req = ResponsesAgentRequest(input=[{"role": "user", "content": "Design a 5G upsell campaign for Bangkok metro"}])
    items = list(run_agent(req, tb, llm))
    types = [i["type"] for i in items]
    assert types.count("function_call") == types.count("function_call_output") == 5
    assert items[-1]["type"] == "message"
    outputs = [i["output"] for i in items if i["type"] == "function_call_output"]
    assert outputs[3].startswith("Refused by guard")
    assert studio.comments == [(NEW_ID, "Please confirm facts and set Ready.")]
    assert custom_outputs(tb)["created_brief_ids"] == [NEW_ID]
