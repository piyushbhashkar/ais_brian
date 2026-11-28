"""Workflow routes (docs/CONTRACT_V2.md): comments, lifecycle status changes, history, guardrails config, style kits
and campaign results. All state lives in Lakebase (campaign_core.lakebase)."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from campaign_core import lakebase

router = APIRouter()

CampaignStatus = Literal["imported", "needs_facts", "ready", "in_review", "approved", "exported"]
LEGACY_STATUS = {"draft": "needs_facts", "generated": "in_review"}

# from_status -> statuses a reviewer may move the campaign to.
TRANSITIONS: dict[str, frozenset[str]] = {
    "imported": frozenset({"needs_facts", "ready"}),
    "needs_facts": frozenset({"ready"}),
    "ready": frozenset({"needs_facts", "in_review"}),
    "in_review": frozenset({"ready", "needs_facts", "approved"}),
    "approved": frozenset({"in_review", "exported"}),
    "exported": frozenset({"in_review"}),
}


def actor_of(email: str | None) -> str:
    return email or "local"


def current_status(brief) -> str:
    return LEGACY_STATUS.get(brief.status, brief.status)


def _brief(brief_id: str):
    import app as main

    return main._brief(brief_id)


class CommentIn(BaseModel):
    target: str = "plan"
    body: str = Field(min_length=1)


@router.get("/api/campaigns/{brief_id}/comments")
def list_comments(brief_id: str):
    return lakebase.list_comments(brief_id)


@router.post("/api/campaigns/{brief_id}/comments")
def add_comment(brief_id: str, req: CommentIn, x_forwarded_email: str | None = Header(None)):
    _brief(brief_id)
    if not req.body.strip():
        raise HTTPException(400, "comment body is empty")
    return lakebase.add_comment(brief_id, req.target, actor_of(x_forwarded_email), req.body.strip())


class StatusIn(BaseModel):
    status: CampaignStatus
    reason: str | None = None


def plan_errors(brief_id: str) -> list[dict[str, str]]:
    """Every error-severity issue across the plan's reports, tagged with the report key."""
    import app as main

    plan = main._cached_plan(brief_id)
    if plan is None:
        raise HTTPException(409, f"{brief_id} has no plan to approve")
    return [{"key": key, "rule": i.rule, "message": i.message}
            for key, report in plan.reports.items() for i in report.issues if i.severity == "error"]


@router.post("/api/campaigns/{brief_id}/status")
def change_status(brief_id: str, req: StatusIn, x_forwarded_email: str | None = Header(None)):
    """Moves the brief along the lifecycle. Approving needs zero error issues in the plan's reports, or a non-empty
    override reason, which is stored with the event."""
    import app as main

    brief = _brief(brief_id)
    source = current_status(brief)
    if req.status not in TRANSITIONS.get(source, frozenset()):
        allowed = sorted(TRANSITIONS.get(source, frozenset()))
        raise HTTPException(409, {"message": f"cannot move from {source} to {req.status}", "from": source,
                                  "allowed": allowed})
    reason = (req.reason or "").strip() or None
    if req.status == "approved":
        errors = plan_errors(brief_id)
        if errors and not reason:
            raise HTTPException(409, {"message": f"{len(errors)} error(s) block approval; fix them or give an "
                                                 "override reason", "errors": errors})
    moved = brief.model_copy(update={"status": req.status})
    store = main.get_store()
    store.upsert_brief(moved)
    event = lakebase.record_status(brief_id, source, req.status, reason, actor_of(x_forwarded_email))
    if req.status in ACTIVATION_STATUSES:
        stamp_approval(store, moved, latest_approval(brief_id))
    return event


ACTIVATION_STATUSES = ("approved", "exported")


def latest_approval(brief_id: str) -> dict[str, str | None]:
    """Who approved the brief and when, from the last move into `approved`. Exporting keeps the approver."""
    approvals = [e for e in lakebase.list_status_events(brief_id) if e["to_status"] == "approved"]
    last = approvals[-1] if approvals else {}
    return {"approved_by": last.get("actor"), "approved_at": last.get("created_at")}


def stamp_approval(store, brief, approval: dict[str, str | None]) -> None:
    """Copies the approval into the Delta payload, where the content_activation view reads it. The keys are not
    CampaignBrief fields, so the next model save drops them; every later save of an approved brief goes through
    this route or moves the brief back to in_review."""
    from campaign_core.storage import FQ, DeltaStore

    if not isinstance(store, DeltaStore):
        return
    payload = json.dumps({**json.loads(brief.model_dump_json()), **approval}, ensure_ascii=False)
    store.query(f"UPDATE {FQ}.campaign_briefs SET payload = :payload WHERE brief_id = :id",
                {"payload": payload, "id": brief.brief_id})


@router.get("/api/campaigns/{brief_id}/history")
def history(brief_id: str):
    return {"brief_id": brief_id, "versions": lakebase.list_versions(brief_id),
            "status_changes": lakebase.list_status_events(brief_id)}


@router.get("/api/config/guardrails")
def get_guardrails():
    """The stored config row exactly as saved, or data/guardrails.json when none is saved yet."""
    return lakebase.get_guardrails()


@router.put("/api/config/guardrails")
def put_guardrails(config: dict[str, Any], x_forwarded_email: str | None = Header(None)):
    """Validates with campaign_core.guardrails.Guardrails (the one schema) and stores its JSON dump."""
    from pydantic import ValidationError

    from campaign_core.guardrails import Guardrails

    try:
        parsed = Guardrails.model_validate(config)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False))
    for lang, r in parsed.sms_length.items():
        if r.min > r.max:
            raise HTTPException(400, f"sms_length.{lang}: min {r.min} exceeds max {r.max}")
    return lakebase.put_guardrails(parsed.model_dump(mode="json"), actor_of(x_forwarded_email))


class StyleKitIn(BaseModel):
    name: str = Field(min_length=1)
    descriptors: dict[str, Any] = {}
    image_paths: list[str] = []


@router.get("/api/style-kits")
def list_style_kits():
    return lakebase.list_style_kits()


@router.post("/api/style-kits")
def create_style_kit(req: StyleKitIn):
    return lakebase.create_style_kit(req.name.strip(), req.descriptors, req.image_paths)


class ResultIn(BaseModel):
    content_key: str | None = None
    channel: str
    variant: str = "A"
    sends: int = Field(ge=0)
    opens: int = Field(0, ge=0)
    clicks: int = Field(0, ge=0)
    conversions: int = Field(0, ge=0)
    revenue_thb: float = Field(0, ge=0)
    recorded_at: datetime | None = None


class ResultsIn(BaseModel):
    results: list[ResultIn] = Field(min_length=1)


# Header of the CSV files in assets/campaign_results/, in the column order of pipelines/transformations/bronze_campaign_results.sql.
RESULTS_FEED_COLUMNS = ("brief_id", "channel", "variant", "send_date", "sends", "opens", "clicks", "conversions",
                        "revenue_thb", "content_key")


def _keyed_content(brief_id: str, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """content_activation rows by content_key for the keys these results name; 422 on a key the brief does not have."""
    keys = {r["content_key"] for r in rows if r["content_key"]}
    if not keys:
        return {}
    import routes_activation

    content = {c["content_key"]: c for c in routes_activation.activation_pack(brief_id)["rows"]}
    unknown = sorted(keys - content.keys())
    if unknown:
        raise HTTPException(422, f"content_key not in {routes_activation.VIEW} for {brief_id}: {', '.join(unknown)}")
    return content


def _write_results_feed(brief_id: str, saved: list[dict[str, Any]], content: dict[str, dict[str, Any]]) -> None:
    """One CSV per POST into the volume folder the pipeline reads, named by the first Lakebase id so it is unique."""
    import csv
    import io

    import app as main
    from campaign_core.storage import volume_path

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(RESULTS_FEED_COLUMNS)
    for r in saved:
        row = content.get(r["content_key"]) or {}
        writer.writerow([brief_id, r["channel"], r["variant"], row.get("send_date") or r["recorded_at"][:10],
                         *(r[k] for k in ("sends", "opens", "clicks", "conversions", "revenue_thb")),
                         r["content_key"] or ""])
    path = volume_path("campaign_results", f"studio_{brief_id}_{saved[0]['id']}.csv")
    try:
        main.get_store().write_file(path, out.getvalue().encode())
    except Exception as exc:
        raise HTTPException(502, f"Saved in Campaign Studio, but {path} was not written, so the results pipeline "
                                 f"will not see these rows: {exc}")


@router.post("/api/campaigns/{brief_id}/results")
def add_results(brief_id: str, req: ResultsIn):
    """Records results in Lakebase and drops the same rows as a CSV into assets/campaign_results/, which
    bronze_campaign_results reads. A row with a content_key takes its channel, variant and send_date from
    content_activation."""
    _brief(brief_id)
    rows = [r.model_dump() for r in req.results]
    content = _keyed_content(brief_id, rows)
    for r in rows:
        if c := content.get(r["content_key"]):
            r["channel"], r["variant"] = c["channel"], f"V{c['variant']}" if c["variant"] else "TEXT"
    saved = [{**s, "content_key": r["content_key"]} for s, r in zip(lakebase.add_results(brief_id, rows), rows)]
    _write_results_feed(brief_id, saved, content)
    return saved


@router.get("/api/campaigns/{brief_id}/results")
def list_results(brief_id: str):
    return lakebase.list_results(brief_id)
