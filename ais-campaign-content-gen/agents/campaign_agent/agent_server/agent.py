"""Campaign Agent: plans a campaign from UC analytics and drives Campaign Studio over MCP.

Served by mlflow.genai.agent_server (Responses API on /invocations). The loop is a plain chat-completions tool loop
against a Databricks Foundation Model endpoint, so it needs no agent framework.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import os
import uuid
from typing import Any, AsyncGenerator, Generator

import mlflow
from mlflow.genai.agent_server import invoke, stream
from mlflow.pyfunc import ResponsesAgent
from mlflow.types.responses import ResponsesAgentRequest, ResponsesAgentResponse, ResponsesAgentStreamEvent

from agent_server.guard import BriefGuard
from agent_server.tools import STUDIO_URL, Toolbox, all_tool_specs

LLM_ENDPOINT = os.environ.get("LLM_ENDPOINT", "databricks-claude-sonnet-5-5")
WAREHOUSE_ID = os.environ.get("DATABRICKS_WAREHOUSE_ID", "cd0a61e991771eba")
MCP_URL = os.environ.get("CAMPAIGN_STUDIO_MCP_URL", f"{STUDIO_URL}/mcp")
MAX_STEPS = int(os.environ.get("AGENT_MAX_STEPS", "30"))

SYSTEM_PROMPT = f"""You are the AIS Campaign Agent. You plan a campaign for the user's goal and build it in AIS
Campaign Studio through its tools. Campaign Studio owns every offer fact (prices, GB, dates, USSD codes); you pass
identifiers only and never write offer facts yourself.

Work in this order:
1. Read analytics: get_segment_overview, get_churn_risk_summary, get_channel_capacity, get_campaign_performance
   and get_offer_effectiveness. The demo data ends in February 2026: if get_campaign_performance(days=30) is empty,
   call it again with days=365; if get_offer_effectiveness is empty, call it again with min_conversions=0. Only
   describe calls you made.
2. Call list_briefs once so you know which briefs already exist.
3. Choose offers with list_catalog_offers (filter with q or segment_code). Pick ONE offer x segment pair that fits
   the goal and the analytics and has no brief yet. Say which analytics row and which catalog row drove the choice.
   The catalog has no city or region field; if the goal names a place, say so and use segment and product instead.
4. Create the brief with create_campaigns_from_offers (or draft_brief + wait_for_run if the catalog has no row).
5. request_review on the new brief with a short note: the goal, why this offer and segment, the analytics behind it,
   and that a reviewer must confirm the facts and set the brief to Ready.
6. wait_for_approval on the brief. If it is not approved, stop and answer. If it is approved: generate_comm_plan,
   wait_for_run, summarize_comm_plan, then request_review again with the plan summary (messages passed, error count,
   judge scores) and ask a reviewer to approve.

Hard rules: never call generate_comm_plan on a brief you did not create in this conversation, never pass replace,
and never try to approve or change a brief's status. No tool can approve; a human approves in Campaign Studio.

Final answer, in short markdown: the plan (segment, offer, channels, timing, KPIs, risks) grounded in the numbers you
read; the brief id(s) with the link {STUDIO_URL}/#/c/<brief_id>/journey; the comm plan summary if one was generated;
and a plain statement that a human must review and approve the campaign in Campaign Studio before anything is sent."""


def workspace_client():
    from databricks.sdk import WorkspaceClient

    profile = os.environ.get("DATABRICKS_CONFIG_PROFILE")
    return WorkspaceClient(profile=profile) if profile else WorkspaceClient()


def make_mcp_caller(ws):
    from databricks_mcp import DatabricksMCPClient

    client = DatabricksMCPClient(server_url=MCP_URL, workspace_client=ws)

    def call(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        with mlflow.start_span(name=f"mcp.{name}", span_type="TOOL") as span:
            span.set_inputs(args)
            res = client.call_tool(name, args)
            structured = getattr(res, "structured_content", None)
            text = (json.dumps(structured, ensure_ascii=False) if structured is not None
                    else "\n".join(getattr(c, "text", "") for c in res.content or []))
            span.set_outputs({"is_error": bool(res.is_error), "text": text[:2000]})
            return bool(res.is_error), text

    return call


def make_sql_runner(ws):
    def run(statement: str) -> list[dict[str, Any]]:
        with mlflow.start_span(name="uc_function", span_type="TOOL") as span:
            span.set_inputs({"statement": statement})
            res = ws.statement_execution.execute_statement(warehouse_id=WAREHOUSE_ID, statement=statement,
                                                           wait_timeout="50s")
            if res.status.error:
                raise RuntimeError(res.status.error.message)
            cols = [c.name for c in res.manifest.schema.columns]
            rows = [dict(zip(cols, r)) for r in (res.result.data_array or [])] if res.result else []
            span.set_outputs({"rows": len(rows)})
            return rows

    return run


def default_runtime(request: ResponsesAgentRequest) -> tuple[Toolbox, Any]:
    """Toolbox and LLM client for one request. Brief ids from earlier turns arrive in custom_inputs."""
    carried = set((request.custom_inputs or {}).get("created_brief_ids") or [])
    ws = workspace_client()
    toolbox = Toolbox(make_mcp_caller(ws), make_sql_runner(ws), BriefGuard(carried=carried))
    return toolbox, ws.serving_endpoints.get_open_ai_client()


def message_text(content: Any) -> str:
    """Claude endpoints can return content as a list of blocks (reasoning and text). Keep the text blocks."""
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return content or ""


def run_agent(request: ResponsesAgentRequest, toolbox: Toolbox, llm) -> Generator[dict[str, Any], None, None]:
    """Yields Responses output items (function calls, their outputs, the final text)."""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += ResponsesAgent.prep_msgs_for_cc_llm([i.model_dump() if hasattr(i, "model_dump") else i
                                                     for i in request.input])
    tools = all_tool_specs()
    for _ in range(MAX_STEPS):
        resp = llm.chat.completions.create(model=LLM_ENDPOINT, messages=messages, tools=tools, max_tokens=4000)
        msg = resp.choices[0].message
        calls = msg.tool_calls or []
        if not calls:
            yield ResponsesAgent.create_text_output_item(message_text(msg.content), str(uuid.uuid4()))
            break
        messages.append({"role": "assistant", "content": message_text(msg.content), "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
            for c in calls]})
        for c in calls:
            yield ResponsesAgent.create_function_call_item(str(uuid.uuid4()), c.id, c.function.name,
                                                           c.function.arguments)
            try:
                args = json.loads(c.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            output = toolbox.call(c.function.name, args)
            messages.append({"role": "tool", "tool_call_id": c.id, "content": output})
            yield ResponsesAgent.create_function_call_output_item(c.id, output)
    else:
        yield ResponsesAgent.create_text_output_item(
            f"Stopped after {MAX_STEPS} steps. Briefs created: {sorted(toolbox.guard.created)}.", str(uuid.uuid4()))


def custom_outputs(toolbox: Toolbox) -> dict[str, Any]:
    owned = sorted(toolbox.guard.owned())
    return {"created_brief_ids": owned, "links": {b: f"{STUDIO_URL}/#/c/{b}/journey" for b in owned}}


# AgentServer calls handlers on its event loop. The loop below blocks for minutes and DatabricksMCPClient runs its own
# asyncio loop per call, so the work runs in a worker thread. asyncio.to_thread and ctx.run keep the MLflow span
# context, so tool spans nest under the request span.

@invoke()
async def invoke_handler(request: ResponsesAgentRequest) -> ResponsesAgentResponse:
    def work():
        toolbox, llm = default_runtime(request)
        return list(run_agent(request, toolbox, llm)), custom_outputs(toolbox)

    items, outputs = await asyncio.to_thread(work)
    return ResponsesAgentResponse(output=items, custom_outputs=outputs)


@stream()
async def stream_handler(request: ResponsesAgentRequest) -> AsyncGenerator[ResponsesAgentStreamEvent, None]:
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()
    done = object()

    def work():
        try:
            toolbox, llm = default_runtime(request)
            for item in run_agent(request, toolbox, llm):
                loop.call_soon_threadsafe(queue.put_nowait, ("item", item))
            loop.call_soon_threadsafe(queue.put_nowait, ("outputs", custom_outputs(toolbox)))
        except Exception as exc:  # noqa: BLE001
            loop.call_soon_threadsafe(queue.put_nowait, ("error", exc))
        finally:
            loop.call_soon_threadsafe(queue.put_nowait, (done, None))

    ctx = contextvars.copy_context()
    future = loop.run_in_executor(None, ctx.run, work)
    held = None
    while True:
        kind, value = await queue.get()
        if kind is done:
            break
        if kind == "error":
            raise value
        if kind == "item":
            if held is not None:
                yield ResponsesAgentStreamEvent(type="response.output_item.done", item=held)
            held = value
        elif kind == "outputs" and held is not None:
            # The final text item carries the created brief ids, so a client can send them back next turn.
            yield ResponsesAgentStreamEvent(type="response.output_item.done", item=held, custom_outputs=value)
            held = None
    await future
