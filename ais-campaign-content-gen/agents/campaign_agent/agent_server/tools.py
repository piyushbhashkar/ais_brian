"""Tools the Campaign Agent can call, and where each call goes.

Three kinds:
- UC analytics: the five read-only table functions in ais_nbo_demo_catalog.ai, run on a SQL warehouse.
- Campaign Studio MCP: tools on the ais-campaign-studio app at /mcp. Write tools pass through BriefGuard.
- Local helpers: wait_for_run, wait_for_approval, summarize_comm_plan. They call MCP tools in a loop so the model
  does not spend turns polling or read a full comm plan.

MCP and SQL access are injected (McpCaller, SqlRunner), so tests run with fakes and no network.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any, Callable, Protocol

from agent_server.guard import BriefGuard, GuardError

CATALOG_SCHEMA = os.environ.get("UC_FUNCTION_SCHEMA", "ais_nbo_demo_catalog.ai")
STUDIO_URL = os.environ.get("CAMPAIGN_STUDIO_URL", "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com")
MAX_ROWS = 50


class McpCaller(Protocol):
    def __call__(self, name: str, args: dict[str, Any]) -> tuple[bool, str]:
        """Returns (is_error, text)."""


SqlRunner = Callable[[str], list[dict[str, Any]]]


def journey_link(brief_id: str) -> str:
    return f"{STUDIO_URL}/#/c/{brief_id}/journey"


def _fn(name: str, description: str, properties: dict[str, Any] | None = None,
        required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties or {}, "required": required or []}}}


UC_FUNCTIONS: dict[str, dict[str, Any]] = {
    "get_segment_overview": {"params": [], "doc": "Customers, ARPU and lifecycle-stage counts per Serenade tier."},
    "get_campaign_performance": {"params": [("days", 30)],
                                 "doc": "Daily impressions, clicks, orders, CTR and conversion over the last N days."},
    "get_offer_effectiveness": {"params": [("min_conversions", 5)],
                                "doc": "Offers with at least N orders: impressions, orders, conversion rate, revenue."},
    "get_churn_risk_summary": {"params": [], "doc": "Customers at churn risk per segment with risk scores."},
    "get_channel_capacity": {"params": [], "doc": "Impressions, clicks, CTR, orders and revenue per channel."},
}

MCP_TOOLS: list[dict[str, Any]] = [
    _fn("list_briefs", "List every Campaign Studio brief with its status. Call this before creating anything."),
    _fn("list_catalog_offers", "Offer catalog rows, one per offer x segment, with prices, data tiers and segment size. "
        "Filter by segment_code or free text q (for example '5G').",
        {"segment_code": {"type": "string"}, "q": {"type": "string"}, "limit": {"type": "integer", "default": 50}}),
    _fn("create_campaigns_from_offers", "Create one brief per {offer_code, segment_code} pair taken from "
        "list_catalog_offers. Facts come from the catalog. Pairs that already have a brief are dropped.",
        {"offer_keys": {"type": "array", "items": {"type": "object", "properties": {
            "offer_code": {"type": "string"}, "segment_code": {"type": "string"}},
            "required": ["offer_code", "segment_code"]}}}, ["offer_keys"]),
    _fn("draft_brief", "Draft a brief from an NBO offering_id when the catalog has no matching row. Returns {run_id}; "
        "call wait_for_run.",
        {"offering_id": {"type": "string"}, "segment": {"type": "string"},
         "launch_date": {"type": "string", "description": "ISO date"}}, ["offering_id"]),
    _fn("generate_comm_plan", "Generate the validated comm plan for a brief this agent created. Only works once a "
        "human has set the brief to Ready. Returns {run_id}; call wait_for_run.",
        {"brief_id": {"type": "string"}, "variants_per_message": {"type": "integer", "default": 2}}, ["brief_id"]),
    _fn("get_run", "Status of a background run.", {"run_id": {"type": "string"}}, ["run_id"]),
    _fn("request_review", "Add a comment on a brief this agent created, asking reviewers to check it. Does not "
        "change status.", {"brief_id": {"type": "string"}, "note": {"type": "string"}}, ["brief_id", "note"]),
]

LOCAL_TOOLS: list[dict[str, Any]] = [
    _fn("wait_for_run", "Poll get_run until the run is done or errors, up to timeout_seconds.",
        {"run_id": {"type": "string"}, "timeout_seconds": {"type": "integer", "default": 900}}, ["run_id"]),
    _fn("wait_for_approval", "Check whether a human has set the brief to Ready (or later) in Campaign Studio, polling "
        "for up to timeout_seconds. The server caps the wait.",
        {"brief_id": {"type": "string"}, "timeout_seconds": {"type": "integer", "default": 0}}, ["brief_id"]),
    _fn("summarize_comm_plan", "Counts from get_comm_plan: messages, messages passed, judge scores, error count and "
        "the first errors. Use this instead of reading the full plan.", {"brief_id": {"type": "string"}},
        ["brief_id"]),
]


def uc_tool_specs() -> list[dict[str, Any]]:
    specs = []
    for name, meta in UC_FUNCTIONS.items():
        props = {p: {"type": "integer", "default": d} for p, d in meta["params"]}
        specs.append(_fn(name, f"Unity Catalog analytics ({CATALOG_SCHEMA}.{name}). {meta['doc']}", props))
    return specs


def all_tool_specs() -> list[dict[str, Any]]:
    return uc_tool_specs() + MCP_TOOLS + LOCAL_TOOLS


def route(name: str) -> str:
    """Which backend serves a tool: 'uc', 'mcp' or 'local'."""
    if name in UC_FUNCTIONS:
        return "uc"
    if name in {t["function"]["name"] for t in MCP_TOOLS}:
        return "mcp"
    if name in {t["function"]["name"] for t in LOCAL_TOOLS}:
        return "local"
    raise KeyError(name)


def uc_sql(name: str, args: dict[str, Any]) -> str:
    """SELECT over the table function. Arguments are cast to int, so no text reaches the SQL."""
    values = [str(int(args.get(p, d))) for p, d in UC_FUNCTIONS[name]["params"]]
    return f"SELECT * FROM {CATALOG_SCHEMA}.{name}({', '.join(values)}) LIMIT {MAX_ROWS}"


def summarize_plan(plan: dict[str, Any]) -> dict[str, Any]:
    messages = plan.get("messages") or []
    scores = [m["judge_score"] for m in messages if m.get("judge_score") is not None]
    errors = [f"{m.get('message_id')}: {e}" for m in messages for e in (m.get("errors") or [])]
    return {
        "brief_id": plan.get("brief_id"),
        "messages": len(messages),
        "messages_passed": sum(1 for m in messages if m.get("passed")),
        "error_count": len(errors),
        "errors": errors[:10],
        "judge_score_min": min(scores) if scores else None,
        "judge_score_avg": round(sum(scores) / len(scores), 2) if scores else None,
        "creatives": len(plan.get("creatives") or []),
        "channels": sorted({m.get("channel") for m in messages if m.get("channel")}),
        "link": journey_link(plan.get("brief_id", "")),
    }


def _parse(text: str) -> Any:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text
    if isinstance(data, dict) and set(data) == {"result"}:
        return data["result"]
    return data


APPROVED = {"ready", "in_review", "approved", "exported"}


class Toolbox:
    """Executes tool calls for one agent run and keeps the guard state for that run."""

    def __init__(self, mcp: McpCaller, sql: SqlRunner, guard: BriefGuard | None = None,
                 sleep: Callable[[float], None] = time.sleep, poll_seconds: float = 15.0,
                 max_approval_wait: int | None = None):
        self.mcp = mcp
        self.sql = sql
        self.guard = guard or BriefGuard()
        self.sleep = sleep
        self.poll_seconds = poll_seconds
        self.max_approval_wait = (int(os.environ.get("APPROVAL_WAIT_MAX_SECONDS", "0"))
                                  if max_approval_wait is None else max_approval_wait)
        self.log: list[dict[str, Any]] = []

    def call(self, name: str, args: dict[str, Any]) -> str:
        """Runs one tool and returns text for the model. Guard refusals and tool errors come back as text."""
        try:
            kind = route(name)
        except KeyError:
            return f"Error: unknown tool {name}"
        try:
            if kind == "uc":
                result: Any = self.sql(uc_sql(name, args))
            elif kind == "local":
                result = getattr(self, f"_local_{name}")(**args)
            else:
                result = self._mcp(name, args)
        except GuardError as exc:
            self.log.append({"tool": name, "args": args, "refused": str(exc)})
            return f"Refused by guard: {exc}"
        except Exception as exc:  # noqa: BLE001  tool errors go back to the model as text
            self.log.append({"tool": name, "args": args, "error": str(exc)})
            return f"Error: {exc}"
        self.log.append({"tool": name, "args": args, "ok": True})
        return result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)[:12000]

    def _mcp(self, name: str, args: dict[str, Any]) -> Any:
        if name == "generate_comm_plan":
            args = self.guard.check(name, args)
            is_error, _ = self.mcp("get_comm_plan", {"brief_id": args["brief_id"]})
            self.guard.check_no_plan(args["brief_id"], plan_exists=not is_error)
        else:
            args = self.guard.check(name, args)
        is_error, text = self.mcp(name, args)
        if is_error:
            raise ToolFailed(text)
        result = _parse(text)
        self.guard.record(name, args, result)
        return result

    def _local_wait_for_run(self, run_id: str, timeout_seconds: int = 900) -> Any:
        deadline = time.monotonic() + min(int(timeout_seconds), 1800)
        while True:
            run = self._mcp("get_run", {"run_id": run_id})
            if run.get("status") in ("done", "error") or time.monotonic() >= deadline:
                return run
            self.sleep(self.poll_seconds)

    def _local_wait_for_approval(self, brief_id: str, timeout_seconds: int = 0) -> Any:
        deadline = time.monotonic() + max(0, min(int(timeout_seconds), self.max_approval_wait))
        while True:
            briefs = self._mcp("list_briefs", {})
            status = next((b["status"] for b in briefs if b["brief_id"] == brief_id), None)
            if status is None:
                return {"brief_id": brief_id, "status": "not found"}
            if status in APPROVED or time.monotonic() >= deadline:
                return {"brief_id": brief_id, "status": status, "approved": status in APPROVED,
                        "link": journey_link(brief_id)}
            self.sleep(self.poll_seconds)

    def _local_summarize_comm_plan(self, brief_id: str) -> Any:
        is_error, text = self.mcp("get_comm_plan", {"brief_id": brief_id})
        if is_error:
            raise ToolFailed(text)
        return summarize_plan(json.loads(text))


class ToolFailed(Exception):
    pass
