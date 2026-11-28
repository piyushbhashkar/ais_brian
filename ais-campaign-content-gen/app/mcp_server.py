"""Campaign Studio as an MCP server (Streamable HTTP at /mcp) for planner agents.

Every tool calls the FastAPI handlers in app.py, so agents and the UI share one run registry and one store.
Briefs created by an agent stay unapproved until a person approves them in the Campaign Studio UI; no tool approves.
"""
from __future__ import annotations

import importlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from typing import Any

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from campaign_core.models import CampaignBrief, MessageCopy

mcp = MCPServer(
    "campaign-studio",
    instructions=(
        "AIS Campaign Studio writes fact-checked Thai/English SMS, MMS and PNS copy and creative backgrounds for one "
        "offer and one segment. Pass identifiers only (offering_id, brief_id, creative_id); never send prices, GB, "
        "dates or USSD codes, Campaign Studio reads them from the offer catalog. Long work returns a run_id: poll "
        "get_run until status is done or error. draft_brief creates a draft brief that a human must approve in the "
        "Campaign Studio UI before generate_comm_plan accepts it. generate_comm_plan refuses a brief that already has "
        "a plan unless replace=true; only pass replace when the user asked to overwrite the reviewed plan. "
        "For hand-off to CustomerLake Campaign Agents: list_catalog_offers, create_campaigns_from_offers, "
        "request_review to ask a person to review, then get_activation_pack once a person has approved the campaign."
    ),
)


def _studio():
    """app.py imports this module, so the handlers are looked up at call time."""
    return importlib.import_module("app")


def _call(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return fn(*args)
    except HTTPException as exc:
        detail = exc.detail
        raise ToolError(detail["message"] if isinstance(detail, dict) else str(detail)) from exc


def _brief_row(b: CampaignBrief) -> dict[str, Any]:
    return {"brief_id": b.brief_id, "campaign_name": b.campaign_name, "segment_name": b.segment_name,
            "offer_id": b.offer.offer_id, "plan_name_en": b.offer.plan_name_en,
            "product_line": b.offer.product_line, "launch_date": b.launch_date.isoformat(), "status": b.status}


def _plan_summary(plan: dict[str, Any]) -> dict[str, Any]:
    reports = plan["reports"]
    return {"brief_id": plan["brief_id"], "messages": len(plan["messages"]),
            "messages_passed": sum(1 for r in reports.values() if r["passed"]), "creatives": len(plan["creatives"]),
            "next": "call get_comm_plan(brief_id) for copy and creative_ids"}


SUMMARIES: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "generate_plan": _plan_summary,
    "draft_brief": lambda b: {"brief_id": b["brief_id"], "campaign_name": b["campaign_name"], "status": b["status"]},
    "background": lambda c: {"creative_id": c["creative_id"], "background_path": c["background_path"]},
}


@mcp.tool()
def list_briefs() -> list[dict[str, Any]]:
    """List campaign briefs with their status (draft, ready, generated)."""
    return [_brief_row(b) for b in _studio().list_briefs()]


@mcp.tool()
def draft_brief(offering_id: str, segment: str | None = None, launch_date: date | None = None) -> dict[str, str]:
    """Draft a campaign brief from an NBO offering_id and optional segment. Offer facts come from the catalog.

    Returns {run_id}. The finished brief is saved with status `draft`; a human approves it in the UI.
    """
    studio = _studio()
    return _call(studio.nbo_draft_brief, studio.DraftBriefRequest(offering_id=offering_id, segment=segment,
                                                                   launch_date=launch_date))


@mcp.tool()
def generate_comm_plan(brief_id: str, variants_per_message: int = 2,
                       audience_variants: list[str] | None = None, replace: bool = False) -> dict[str, str]:
    """Generate the validated comm plan (copy for every stage x channel, plus creative slots) for an approved brief.

    Returns {run_id}; poll get_run. Takes several minutes. Draft briefs are refused until a human approves them.
    A brief that already has a plan is refused unless replace=true, which overwrites its reviewed messages and
    creatives (the old plan is kept in plan history).
    """
    studio = _studio()
    brief = _call(studio._brief, brief_id)
    if brief.status in ("imported", "needs_facts"):
        raise ToolError(f"brief {brief_id} needs its facts confirmed; a human must approve it in Campaign Studio first")
    req = studio.GenerateRequest(brief_id=brief_id, variants_per_message=variants_per_message,
                                 audience_variants=audience_variants or ["core"], replace=replace)
    return _call(studio.generate_plan, req)


@mcp.tool()
def get_run(run_id: str) -> dict[str, Any]:
    """Status of a background run: queued, running, done or error, with a short result summary when done."""
    run = _studio().registry.get(run_id)
    if run is None:
        raise ToolError(f"run {run_id} not found")
    summarize = SUMMARIES.get(run.kind)
    result = summarize(run.result) if summarize and run.status == "done" else run.result
    return {"run_id": run.run_id, "kind": run.kind, "brief_id": run.brief_id, "status": run.status,
            "progress": run.progress, "error": run.error, "result": result}


@mcp.tool()
def get_comm_plan(brief_id: str) -> dict[str, Any]:
    """The generated comm plan: each message with its copy and pass/fail, plus creative_ids for backgrounds."""
    plan = _call(_studio().get_plan, brief_id)
    messages = []
    for m in plan.messages:
        report = plan.reports.get(m.message_id)
        messages.append({
            **m.model_dump(mode="json"),
            "passed": report.passed if report else None,
            "judge_score": report.judge_score if report else None,
            "errors": [f"{i.rule}: {i.message}" for i in report.issues if i.severity == "error"] if report else [],
        })
    creatives = [{"creative_id": c.creative_id, "message_id": c.message_id, "channel": c.channel,
                  "variant": c.variant, "audience_variant": c.audience_variant, "template": c.template,
                  "background_path": c.background_path} for c in plan.creatives]
    return {"brief_id": plan.brief_id, "model": plan.model, "generated_at": plan.generated_at.isoformat(),
            "messages": messages, "creatives": creatives}


@mcp.tool()
def validate_message(brief_id: str, message_json: MessageCopy) -> dict[str, Any]:
    """Check one message against the brief's offer facts and the AIS copy rules. Returns a ValidationReport."""
    studio = _studio()
    report = _call(studio.validate, studio.ValidateRequest(brief_id=brief_id, message=message_json))
    return report.model_dump(mode="json")


@mcp.tool()
def generate_creative_background(creative_id: str, fast: bool = True) -> dict[str, str]:
    """Paint a text-free background for one creative (creative_id from get_comm_plan). Returns {run_id}.

    Text is composed over the background in the Campaign Studio UI, so the result is a background path.
    """
    studio = _studio()
    return _call(studio.generate_background, creative_id, studio.BackgroundRequest(fast=fast))


@mcp.tool()
def list_catalog_offers(segment_code: str | None = None, q: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
    """Offer catalog rows (one per offer x segment) from the gold table, filtered by segment_code or free text q.

    Pass {offer_code, segment_code} pairs from here to create_campaigns_from_offers.
    """
    import routes_offers

    return _call(routes_offers.list_catalog_offers, segment_code, q, None, max(1, min(limit, 2000)))


@mcp.tool()
def create_campaigns_from_offers(offer_keys: list[dict[str, str]]) -> dict[str, Any]:
    """Create one campaign brief per {offer_code, segment_code} pair from the catalog, with no model call.

    Briefs start as `imported` or `needs_facts`. A person locks the facts and approves the campaign in Campaign
    Studio; no tool can approve.
    """
    import routes_offers

    req = routes_offers.ToBriefsRequest(offer_keys=offer_keys)
    result = _call(routes_offers.offers_to_briefs, req)
    return {"created": [{"brief_id": b["brief_id"], "campaign_name": b["campaign_name"], "status": b["status"]}
                        for b in result["created"]], "skipped": result["skipped"]}


@mcp.tool()
def get_activation_pack(brief_id: str) -> dict[str, Any]:
    """Approved content for CustomerLake, Braze or reverse ETL: one row per message x creative x language from the
    Unity Catalog view campaign_studio.content_activation. Each row has a stable content_key (record outcomes against
    it), segment_code to join the audience, body with {{merge_tags}} and body_braze in Braze Liquid. Errors when the
    brief is not approved or exported.
    """
    import routes_activation

    return _call(routes_activation.activation_pack, brief_id)


@mcp.tool()
def request_review(brief_id: str, note: str) -> dict[str, Any]:
    """Ask the Campaign Studio reviewers to look at a brief by adding a comment on its plan. Does not change status."""
    import routes_workflow

    return _call(routes_workflow.add_comment, brief_id, routes_workflow.CommentIn(target="plan", body=note),
                 "mcp-agent")


class _Endpoint:
    """ASGI endpoint for the /mcp route. Delegates to the session manager of the current app lifespan."""

    async def __call__(self, scope, receive, send) -> None:
        await mcp.session_manager.handle_request(scope, receive, send)


endpoint = _Endpoint()


@asynccontextmanager
async def running() -> AsyncIterator[None]:
    """Start a fresh session manager per app lifespan (a manager can run only once)."""
    # The Databricks Apps proxy authenticates callers and sets a *.databricksapps.com Host header.
    mcp.streamable_http_app(stateless_http=True, json_response=True,
                            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    async with mcp.session_manager.run():
        yield
