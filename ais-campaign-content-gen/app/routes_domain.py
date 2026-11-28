"""Templates, versions, segment bindings, campaign runs and approvals (docs/PRODUCTION_ARCHITECTURE.md, phase 3).

Approving a version and releasing a held run need a person: the request must carry X-Forwarded-Email (the Databricks
Apps user identity) and must not come through /mcp. No MCP tool or job calls these routes.
"""
from __future__ import annotations

import re

from datetime import date

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from campaign_core import domain_store as ds
from campaign_core import segments
from campaign_core.domain import (
    Actor,
    FactSnapshot,
    Human,
    IllegalTransition,
    LanguageMode,
    NotPermitted,
    Schedule,
    Service,
    TemplateSpec,
    VersionBody,
)

router = APIRouter()
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def human_actor(request: Request) -> Human:
    email = (request.headers.get("X-Forwarded-Email") or "").strip()
    if request.url.path.startswith("/mcp"):
        raise HTTPException(403, "agents cannot approve or release; a person does this in Campaign Studio")
    if not email:
        raise HTTPException(403, "approving and releasing need a signed-in person (X-Forwarded-Email)")
    # A service principal's identity is its application id (a UUID), never an email address.
    if not EMAIL.fullmatch(email):
        raise HTTPException(403, "approving and releasing need a signed-in person, not a service principal")
    return Human(email)


def any_actor(x_forwarded_email: str | None) -> Actor:
    return Human(x_forwarded_email) if x_forwarded_email else Service("api")


def _call(fn, *args, **kw):
    """Domain errors as HTTP: missing 404, illegal or stale 409, not permitted 403, bad input 422."""
    from campaign_core.storage import StaleWrite

    try:
        return fn(*args, **kw)
    except ds.NotFound as exc:
        raise HTTPException(404, str(exc))
    except NotPermitted as exc:
        raise HTTPException(403, str(exc))
    except (IllegalTransition, ds.Conflict, StaleWrite) as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


def _store():
    import app as main

    return main.get_store()


class TemplateIn(BaseModel):
    name: str = Field(min_length=1)
    spec: TemplateSpec


class VersionIn(BaseModel):
    body: VersionBody
    languages: list[LanguageMode] = Field(min_length=1)
    reference_facts: FactSnapshot


class VersionEdit(BaseModel):
    row_version: int
    body: VersionBody | None = None
    languages: list[LanguageMode] | None = None
    reference_facts: FactSnapshot | None = None


class VersionMove(BaseModel):
    row_version: int


class ApprovalIn(BaseModel):
    row_version: int
    languages: list[LanguageMode] = Field(min_length=1)
    note: str | None = None


class BindingIn(BaseModel):
    template_id: str
    segment_code: str = Field(min_length=1)
    language_mode: LanguageMode
    schedule: Schedule
    offer_code: str | None = None


class RunIn(BaseModel):
    scheduled_for: date
    version: int | None = None
    brief_id: str | None = Field(default=None, description="Brief whose plan is the run's output; its offer gives the facts")
    facts: FactSnapshot | None = None


class ReleaseIn(BaseModel):
    row_version: int
    reason: str | None = None


def _template_view(t):
    bindings = ds.list_bindings(t.template_id)
    versions = ds.list_versions(t.template_id)
    return {**t.model_dump(mode="json"), "needs_segment": not bindings,
            "versions": [{"version": v.version, "state": v.state, "body_hash": v.body_hash} for v in versions],
            "bindings": [b.binding_id for b in bindings]}


@router.get("/api/templates")
def list_templates():
    return [_template_view(t) for t in ds.list_templates()]


@router.post("/api/templates")
def create_template(req: TemplateIn, x_forwarded_email: str | None = Header(None)):
    return _call(ds.create_template, req.name, req.spec, any_actor(x_forwarded_email))


@router.post("/api/templates/from-brief/{brief_id}")
def template_from_brief(brief_id: str, x_forwarded_email: str | None = Header(None)):
    """Freezes a brief's saved plan as template v1 (in_review, waiting for a person), with a binding and a first run
    when the brief has a catalog segment_code. A second call returns the same ids."""
    store = _store()
    brief = store.get_brief(brief_id)
    if brief is None:
        raise HTTPException(404, f"brief {brief_id} not found")
    plan = store.load_plan(brief_id)
    if plan is None:
        raise HTTPException(409, f"brief {brief_id} has no saved plan; compose it first")
    return _call(ds.import_brief, brief, plan, any_actor(x_forwarded_email), catalog_codes=segments.catalog_codes(store))


@router.get("/api/templates/{template_id}")
def get_template(template_id: str):
    return _template_view(_call(ds.get_template, template_id))


@router.get("/api/templates/{template_id}/versions")
def list_versions(template_id: str):
    _call(ds.get_template, template_id)
    return ds.list_versions(template_id)


@router.post("/api/templates/{template_id}/versions")
def create_version(template_id: str, req: VersionIn, x_forwarded_email: str | None = Header(None)):
    return _call(ds.create_version, template_id, req.body, req.languages, req.reference_facts, any_actor(x_forwarded_email))


@router.get("/api/templates/{template_id}/versions/{version}")
def get_version(template_id: str, version: int):
    v = _call(ds.get_version, template_id, version)
    return {**v.model_dump(mode="json"), "approval": ds.get_approval(template_id, version)}


@router.put("/api/templates/{template_id}/versions/{version}")
def edit_version(template_id: str, version: int, req: VersionEdit):
    return _call(ds.edit_version, template_id, version, req.row_version, body=req.body, languages=req.languages,
                 reference_facts=req.reference_facts)


@router.post("/api/templates/{template_id}/versions/{version}/submit")
def submit_version(template_id: str, version: int, req: VersionMove, x_forwarded_email: str | None = Header(None)):
    return _call(ds.move_version_state, template_id, version, req.row_version, "in_review", any_actor(x_forwarded_email))


@router.post("/api/templates/{template_id}/versions/{version}/send-back")
def send_back_version(template_id: str, version: int, req: VersionMove, request: Request):
    return _call(ds.move_version_state, template_id, version, req.row_version, "draft", human_actor(request))


@router.post("/api/templates/{template_id}/versions/{version}/approve")
def approve_version(template_id: str, version: int, req: ApprovalIn, request: Request):
    actor = human_actor(request)
    saved, approval = _call(ds.approve_version, template_id, version, req.row_version, actor, req.languages, req.note)
    return {"version": saved, "approval": approval}


@router.get("/api/bindings")
def list_bindings(template_id: str | None = None):
    return ds.list_bindings(template_id)


@router.post("/api/bindings")
def create_binding(req: BindingIn, x_forwarded_email: str | None = Header(None)):
    codes = segments.catalog_codes(_store())
    return _call(ds.create_binding, req.template_id, req.segment_code, req.language_mode, req.schedule,
                 any_actor(x_forwarded_email), catalog_codes=codes, offer_code=req.offer_code)


@router.post("/api/bindings/{binding_id}/runs")
def create_run(binding_id: str, req: RunIn, x_forwarded_email: str | None = Header(None)):
    facts = req.facts
    if facts is None:
        if req.brief_id is None:
            raise HTTPException(422, "give facts or a brief_id whose offer supplies them")
        brief = _store().get_brief(req.brief_id)
        if brief is None:
            raise HTTPException(404, f"brief {req.brief_id} not found")
        facts = FactSnapshot.from_offer(brief.offer)
    return _call(ds.create_run, binding_id, req.scheduled_for.isoformat(), facts, any_actor(x_forwarded_email),
                 version=req.version, brief_id=req.brief_id)


@router.get("/api/campaign-runs")
def list_runs(binding_id: str | None = None):
    return ds.list_runs(binding_id)


@router.get("/api/campaign-runs/{run_key}")
def get_run(run_key: str):
    run = _call(ds.get_run, run_key)
    return {**run.model_dump(mode="json"), "events": ds.list_run_events(run_key),
            "needs_override_reason": bool(run.decision and run.decision.needs_override_reason)}


@router.post("/api/campaign-runs/{run_key}/check")
def check_run(run_key: str):
    store = _store()
    return _call(ds.check_run, run_key, store, lambda code: segments.member_count(store, code))


@router.post("/api/campaign-runs/{run_key}/release")
def release_run(run_key: str, req: ReleaseIn, request: Request):
    return _call(ds.release_run, run_key, req.row_version, human_actor(request), req.reason)
