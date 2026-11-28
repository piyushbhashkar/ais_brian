"""AIS Campaign Studio API (FastAPI) and static frontend host. Routes follow docs/CONTRACT.md."""
from __future__ import annotations

import base64
import binascii
import importlib
import json
import logging
import mimetypes
import os
import threading
import uuid
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from campaign_core import campaign_run, plan_history, tracing_health
from campaign_core.models import CampaignBrief, CommPlan, Creative, CreativeCopy, CreativeQA, Judgement, MessageCopy, StoredQAFinding, ValidationReport
from campaign_core.render import RENDER_INPUT_FIELDS
from campaign_core.runs import registry
from campaign_core.storage import StaleWrite, get_store, is_volume_path, rendered_path, volume_path
import mcp_server

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("campaign_studio")

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
SEED_FILE = APP_DIR / "data" / "sample_briefs.json"
SAMPLES_DIR = volume_path("samples")
PRODUCT_LINE_FOLDER = {"prepaid": "Prepaid", "postpaid": "Postpaid"}
MODELS = {
    "copy": os.getenv("COPY_MODEL", "databricks-claude-opus-5-5"),
    "copy_fast": os.getenv("COPY_MODEL_FAST", "databricks-claude-sonnet-5-5"),
    "judge": os.getenv("JUDGE_MODEL", "databricks-gemini-3-8-flash"),
    "image": os.getenv("IMAGE_MODEL", "databricks-gemini-3-pro-image"),
    "image_fast": os.getenv("IMAGE_MODEL_FAST", "databricks-gemini-3-1-flash-image"),
}
CORE_MODULES = ("thai", "facts", "validator", "llm", "prompts", "copywriter", "judge", "pipeline",
                "art_direction", "image_gen", "creative_qa")



@asynccontextmanager
async def lifespan(_app: FastAPI):
    threading.Thread(target=_seed_briefs, name="seed", daemon=True).start()
    async with mcp_server.running():
        yield

_plans: dict[str, CommPlan] = {}
_plans_lock = threading.Lock()


def core(name: str):
    """Imported on first use so the app starts while sibling modules are still being built."""
    return importlib.import_module(f"campaign_core.{name}")


def _seed_briefs() -> None:
    try:
        store = get_store()
        if store.list_briefs() or not SEED_FILE.exists():
            return
        for raw in json.loads(SEED_FILE.read_text(encoding="utf-8")):
            store.upsert_brief(CampaignBrief.model_validate(raw))
        log.info("seeded campaign_briefs from %s", SEED_FILE)
    except Exception:
        log.exception("seeding campaign_briefs failed")


app = FastAPI(title="AIS Campaign Studio", lifespan=lifespan)
app.add_route("/mcp", mcp_server.endpoint, include_in_schema=False)


@app.exception_handler(StaleWrite)
def _stale_write(_request: Request, exc: StaleWrite) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=409)


def _brief(brief_id: str) -> CampaignBrief:
    brief = get_store().get_brief(brief_id)
    if brief is None:
        raise HTTPException(404, f"brief {brief_id} not found")
    return brief


def _cached_plan(brief_id: str) -> CommPlan | None:
    with _plans_lock:
        plan = _plans.get(brief_id)
    if plan is None:
        plan = get_store().load_plan(brief_id)
        if plan is not None:
            with _plans_lock:
                _plans.setdefault(brief_id, plan)
    return plan


def _store_plan(plan: CommPlan) -> None:
    with _plans_lock:
        _plans[plan.brief_id] = plan
    get_store().save_plan(plan)


_edit_locks: dict[str, threading.Lock] = {}


def _edit_lock(brief_id: str) -> threading.Lock:
    """One writer per brief's plan, so concurrent edits, rewrites, backgrounds and regenerations never save a
    plan built from a stale read."""
    with _plans_lock:
        return _edit_locks.setdefault(brief_id, threading.Lock())


def _update_plan(brief_id: str, change: Callable[[CommPlan], CommPlan]) -> CommPlan | None:
    with _edit_lock(brief_id):
        plan = _cached_plan(brief_id)
        if plan is None:
            return None
        plan = change(plan)
        try:
            _store_plan(plan)
        except StaleWrite:
            with _plans_lock:
                _plans.pop(brief_id, None)
            raise
        return plan


def _with_plan_report(brief: CampaignBrief, plan: CommPlan, **update) -> CommPlan:
    plan = plan.model_copy(update=update)
    report = core("validator").plan_report(brief, plan.messages, plan.creatives)
    return plan.model_copy(update={"reports": {**plan.reports, "PLAN": report}})


def _find_creative(creative_id: str) -> Creative:
    with _plans_lock:
        for plan in _plans.values():
            for c in plan.creatives:
                if c.creative_id == creative_id:
                    return c
    creative = get_store().get_creative(creative_id)
    if creative is None:
        raise HTTPException(404, f"creative {creative_id} not found")
    return creative


def _carry_qa(incoming: Creative, stored: Creative | None) -> Creative:
    """Brand QA is server state: a save keeps the stored verdict only while every QA input is unchanged, and ignores
    whatever qa the browser sent."""
    keep = stored is not None and stored.qa is not None and all(getattr(stored, f) == getattr(incoming, f) for f in RENDER_INPUT_FIELDS)
    return incoming.model_copy(update={"qa": stored.qa if keep else None})


def _put_creative(creative: Creative) -> None:
    """Store the creative in its plan, revalidating its copy (report keyed by creative_id) and the plan checks."""
    brief = _brief(creative.brief_id)
    validator = core("validator")

    def change(plan: CommPlan) -> CommPlan:
        stored = next((c for c in plan.creatives if c.creative_id == creative.creative_id), None)
        saved = _carry_qa(creative, stored)
        creatives = [saved if c.creative_id == creative.creative_id else c for c in plan.creatives]
        if stored is None:
            creatives.append(saved)
        report = validator.validate_creative(brief, saved)
        plan = plan.model_copy(update={"reports": {**plan.reports, creative.creative_id: report}})
        return _with_plan_report(brief, plan, creatives=creatives)

    if _update_plan(creative.brief_id, change) is None:
        get_store().upsert_creative(_carry_qa(creative, get_store().get_creative(creative.creative_id)))


def _save_creative(creative: Creative) -> None:
    """Writes one creative into its cached plan under the plan's edit lock, or to the store when no plan is cached."""
    def change(plan: CommPlan) -> CommPlan:
        return plan.model_copy(update={"creatives": [creative if c.creative_id == creative.creative_id else c for c in plan.creatives]})

    if _update_plan(creative.brief_id, change) is None:
        get_store().upsert_creative(creative)


def _forget_plan(run) -> None:
    """A plan written outside this process (the campaign_run job) replaces the cached copy on the next read."""
    if run.kind == "generate_plan" and run.brief_id:
        with _plans_lock:
            _plans.pop(run.brief_id, None)


registry.on_done = _forget_plan


def _started(run_id: str) -> dict[str, str]:
    return {"run_id": run_id}


@app.get("/api/health")
def health():
    modules = {}
    for name in CORE_MODULES:
        try:
            core(name)
            modules[name] = True
        except Exception:
            modules[name] = False
    return {"ok": True, "models": MODELS, "storage": os.getenv("STORAGE", "delta"), "modules": modules,
            "tracing": tracing_health.status(), "creatives_dir": volume_path("creatives") + "/"}


@app.get("/api/runs")
def list_runs(brief_id: str | None = None, limit: int = Query(50, ge=1, le=500)):
    return registry.history(brief_id or None, limit)


@app.get("/api/runs/{run_id}")
def get_run(run_id: str):
    run = registry.get(run_id)
    if run is None:
        raise HTTPException(404, f"run {run_id} not found")
    return run.public()


@app.get("/api/briefs", response_model=list[CampaignBrief])
def list_briefs():
    return get_store().list_briefs()


@app.get("/api/briefs/{brief_id}", response_model=CampaignBrief)
def get_brief(brief_id: str):
    return _brief(brief_id)


@app.post("/api/briefs", response_model=CampaignBrief)
def upsert_brief(brief: CampaignBrief):
    get_store().upsert_brief(brief)
    return brief


@app.get("/api/nbo/offers")
def nbo_offers(limit: int = Query(50, ge=1, le=500)):
    nbo = core("nbo")
    try:
        return nbo.list_offers(limit)
    except Exception as exc:
        if "TABLE_OR_VIEW_NOT_FOUND" in str(exc) or "SCHEMA_NOT_FOUND" in str(exc):
            raise HTTPException(503, f"No NBO engine tables in {nbo.CURATED}. Set the bundle variable nbo_schema to the "
                                     "schema with curated_product_offering, nbo_rankings and segment_analytics, or start "
                                     "from the offer catalog.") from exc
        raise


class DraftBriefRequest(BaseModel):
    offering_id: str
    segment: str | None = None
    launch_date: date | None = None


@app.post("/api/nbo/draft-brief")
def nbo_draft_brief(req: DraftBriefRequest):
    """Drafts a brief from the NBO offer row and saves it with status `draft`, so a refresh or another replica
    finds it. A human approves it by locking the facts in the UI."""
    def work(progress):
        brief = core("nbo").draft_brief(req.offering_id, req.segment, progress=progress)
        if req.launch_date is not None:
            end = brief.offer.offer_end_date + (req.launch_date - brief.launch_date)
            offer = brief.offer.model_copy(update={"offer_end_date": end})
            brief = brief.model_copy(update={"launch_date": req.launch_date, "offer": offer})
        brief = brief.model_copy(update={"status": "needs_facts"})
        progress("saving draft brief")
        get_store().upsert_brief(brief)
        return brief

    return _started(registry.submit("draft_brief", None, work, target=req.offering_id))


class DraftFromTextRequest(BaseModel):
    text: str
    launch_date: date | None = None


@app.post("/api/briefs/draft-from-text")
def briefs_draft_from_text(req: DraftFromTextRequest):
    """Drafts a brief from any free-form or structured description and saves it with status `draft`. Facts the
    description does not state stay blank, and the Facts step blocks composing until a human fills them in."""
    if not req.text.strip():
        raise HTTPException(400, "Describe the campaign first.")

    def work(progress):
        brief = core("nbo").draft_from_text(req.text, launch_date=req.launch_date, progress=progress)
        progress("saving draft brief")
        get_store().upsert_brief(brief)
        return brief

    return _started(registry.submit("draft_brief", None, work, target="From a description"))


class GenerateRequest(BaseModel):
    brief_id: str
    model: str | None = None
    with_judge: bool = True
    variants_per_message: int = 2
    audience_variants: list[str] = ["core"]
    rerun: bool = False
    replace: bool = False


@app.post("/api/plans/generate")
def generate_plan(req: GenerateRequest):
    """409 when the brief already has a plan and the body lacks replace=true. On replace, the old plan is snapshotted to
    plan_history before the new one is saved."""
    brief = _brief(req.brief_id)
    existing = _cached_plan(req.brief_id)
    try:
        plan_history.require_replace(existing, req.replace)
    except plan_history.PlanExists as exc:
        raise HTTPException(409, {"message": str(exc), "replaces": exc.summary})
    prior = existing if req.rerun else None

    def work(progress):
        plan = core("pipeline").generate_comm_plan(
            brief, model=req.model, with_judge=req.with_judge, progress=progress,
            variants_per_message=req.variants_per_message, audience_variants=req.audience_variants, prior_plan=prior)
        progress("Saving plan")
        with _edit_lock(plan.brief_id):
            old = _cached_plan(plan.brief_id)
            if old is not None:
                plan_history.snapshot(get_store(), old)
            _store_plan(plan)
        return plan

    job = campaign_run.request_for(
        brief, model=req.model, with_judge=req.with_judge, variants_per_message=req.variants_per_message,
        audience_variants=req.audience_variants, rerun=req.rerun, replace=req.replace)
    return _started(registry.submit("generate_plan", brief.brief_id, work, model=req.model or MODELS["copy"], job=job))


@app.get("/api/plans/{brief_id}", response_model=CommPlan)
def get_plan(brief_id: str):
    plan = _cached_plan(brief_id)
    if plan is None:
        raise HTTPException(404, f"no plan for {brief_id}")
    return plan


@app.get("/api/plans/{brief_id}/history")
def get_plan_history(brief_id: str):
    _brief(brief_id)
    return plan_history.history(get_store(), brief_id)


class RegenerateRequest(BaseModel):
    brief_id: str
    message_id: str
    feedback: str = ""
    model: str | None = None
    keep_if_better: bool = False
    extra_judges: list[str] = []


def _rewrite_wins(current: ValidationReport | None, report: ValidationReport) -> tuple[bool, str]:
    if not report.passed:
        return False, "the rewrite fails validation"
    if report.judge_score is None:
        return False, "the rewrite has no judge score to compare"
    if current is None or current.judge_score is None:
        return True, "the current message has no judge score"
    if report.judge_score < current.judge_score:
        return False, f"judge score {report.judge_score} is below the current {current.judge_score}"
    return True, f"judge score {report.judge_score} >= current {current.judge_score}"


@app.post("/api/messages/regenerate")
def regenerate_message(req: RegenerateRequest):
    """Saves the rewrite. With keep_if_better, saves it only when it passes validation and its judge score is at
    least the current one; the comparison reads the plan under the edit lock, right before the save."""
    brief = _brief(req.brief_id)

    def work(progress):
        plan = _cached_plan(req.brief_id)
        prior = next((m for m in plan.messages if m.message_id == req.message_id), None) if plan else None
        progress("rewriting message")
        msg, report = core("pipeline").regenerate_message(brief, req.message_id, req.feedback, model=req.model,
                                                          prior=prior)
        if not req.keep_if_better:
            saved = _update_plan(req.brief_id, lambda p: _with_message(brief, p, msg, report)) is not None
            return {"saved": saved, "message": msg, "report": report}
        with _edit_lock(req.brief_id):
            current = _cached_plan(req.brief_id)
            kept = current.reports.get(req.message_id) if current else None
            saved, reason = _rewrite_wins(kept, report) if current else (False, f"{req.brief_id} has no plan")
            extra = {}
            if saved and req.extra_judges:
                old_msg = next(m for m in current.messages if m.message_id == req.message_id)
                for j in req.extra_judges:
                    before = core("judge").judge_message(brief, old_msg, model=j)[0]
                    after = core("judge").judge_message(brief, msg, model=j)[0]
                    extra[j] = {"current": before, "rewrite": after}
                    if after < before:
                        saved, reason = False, f"{j} scores the rewrite {after}, below the current {before}"
                        break
            if saved:
                _store_plan(_with_message(brief, current, msg, report))
        return {"saved": saved, "reason": reason, "current_score": kept.judge_score if kept else None,
                "extra_judges": extra, "message": msg, "report": report}

    return _started(registry.submit("regenerate_message", brief.brief_id, work, model=req.model or MODELS["copy"],
                                     target=req.message_id))


def _with_message(brief: CampaignBrief, plan: CommPlan, msg: MessageCopy, report: ValidationReport) -> CommPlan:
    messages = [msg if m.message_id == msg.message_id else m for m in plan.messages]
    if msg.message_id not in {m.message_id for m in plan.messages}:
        messages.append(msg)
    plan = plan.model_copy(update={"reports": {**plan.reports, msg.message_id: report}})
    return _with_plan_report(brief, plan, messages=messages)


@app.put("/api/plans/{brief_id}/messages/{message_id}")
def save_message(brief_id: str, message_id: str, msg: MessageCopy, request: Request):
    """Save a hand-edited message: deterministic revalidation, then the message and its report go into the plan."""
    if msg.message_id != message_id:
        raise HTTPException(400, "message_id in path and body differ")
    brief = _brief(brief_id)
    plan = _cached_plan(brief_id)
    if plan is None or message_id not in {m.message_id for m in plan.messages}:
        raise HTTPException(404, f"no message {message_id} in the plan for {brief_id}")
    stored = next(m for m in plan.messages if m.message_id == message_id)
    report = _carry_judgement(plan.reports.get(message_id), stored, msg, core("validator").validate_message(brief, msg))
    _update_plan(brief_id, lambda p: _with_message(brief, p, msg, report))
    _record_version(brief_id, message_id, msg, request)
    return {"message": msg, "report": report}


def _judged_text(msg: MessageCopy) -> str:
    return "\n".join(t or "" for t in (msg.header_th, msg.body_th, msg.header_en, msg.body_en))


def _carry_judgement(prev: ValidationReport | None, stored: MessageCopy, msg: MessageCopy,
                     report: ValidationReport) -> ValidationReport:
    """Hand edits are revalidated without the judge. The last verdict travels with the report, and a save whose
    text equals the judged text (an edit reverted) gets that score back."""
    from campaign_core.judge import with_judgement

    judged = prev.judged if prev else None
    if judged is None and prev is not None and prev.judge_score is not None:
        judged = Judgement(text=_judged_text(stored), score=prev.judge_score, notes=prev.judge_notes)
    if judged is None:
        return report
    if judged.text == _judged_text(msg):
        report = with_judgement(report, judged.score, judged.notes)
    return report.model_copy(update={"judged": judged})


class ValidateRequest(BaseModel):
    brief_id: str
    message: MessageCopy
    with_judge: bool = False


@app.post("/api/validate", response_model=ValidationReport)
def validate(req: ValidateRequest):
    brief = _brief(req.brief_id)
    report = core("validator").validate_message(brief, req.message)
    if req.with_judge:
        score, notes = core("judge").judge_message(brief, req.message)
        report = report.model_copy(update={"judge_score": score, "judge_notes": notes})
    return report


@app.put("/api/creatives/{creative_id}", response_model=Creative)
def put_creative(creative_id: str, creative: Creative, request: Request):
    if creative.creative_id != creative_id:
        raise HTTPException(400, "creative_id in path and body differ")
    _put_creative(creative)
    _record_version(creative.brief_id, creative_id, creative, request)
    return creative


class CreativeQAIn(BaseModel):
    """The read-back of one creative and the copy and scene it was run on. The verdict is refused if either changed."""
    findings: list[StoredQAFinding] = Field(min_length=1)
    background_path: str | None = None
    copy_th: CreativeCopy | None = None
    copy_en: CreativeCopy | None = None


@app.put("/api/creatives/{creative_id}/qa", response_model=CreativeQA)
def put_creative_qa(creative_id: str, body: CreativeQAIn):
    """Saves the Brand QA verdict once the creative's read-back has finished for every language. 409 when the copy or
    the scene changed while the read-back ran; the browser then runs the check again."""
    creative = _find_creative(creative_id)
    if (body.background_path, body.copy_th, body.copy_en) != (creative.background_path, creative.copy_th, creative.copy_en):
        raise HTTPException(409, f"{creative_id} changed while Brand QA read it. Run the check again.")
    qa = CreativeQA.from_findings(body.findings, datetime.now(timezone.utc))
    _save_creative(creative.model_copy(update={"qa": qa}))
    return qa


def _record_version(brief_id: str, item_id: str, payload, request: Request) -> None:
    """Every human edit is versioned in Lakebase for the review history; a Lakebase outage must not lose the edit itself."""
    try:
        core("lakebase").record_version(brief_id, item_id, payload, request.headers.get("X-Forwarded-Email") or "local")
    except Exception:
        log.exception("could not record a version for %s/%s", brief_id, item_id)


@app.get("/api/assets")
def get_asset(path: str):
    if not is_volume_path(path):
        raise HTTPException(400, "path must be inside the assets volume")
    try:
        data = get_store().read_file(path)
    except FileNotFoundError:
        raise HTTPException(404, f"{path} not found")
    media = mimetypes.guess_type(path)[0] or "application/octet-stream"
    return Response(data, media_type=media, headers={"Cache-Control": "private, max-age=3600"})


class RenderRequest(BaseModel):
    language: Literal["th", "en", "bilingual"]
    png_base64: str


@app.post("/api/creatives/{creative_id}/render")
def render_creative(creative_id: str, req: RenderRequest):
    creative = _find_creative(creative_id)
    payload = req.png_base64.split(",", 1)[1] if req.png_base64.startswith("data:") else req.png_base64
    try:
        png = base64.b64decode(payload, validate=True)
    except binascii.Error:
        raise HTTPException(400, "png_base64 is not valid base64")
    path = rendered_path(creative, req.language)
    store = get_store()
    store.write_file(path, png)
    store.set_rendered_path(creative, req.language, path)
    return {"path": path}


@app.get("/api/plans/{brief_id}/export.xlsx")
def export_plan(brief_id: str):
    brief = _brief(brief_id)
    plan = _cached_plan(brief_id)
    if plan is None:
        raise HTTPException(404, f"no plan for {brief_id}")
    data = core("export_xlsx").build_workbook(brief, plan)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{brief_id}_comm_plan.xlsx"'},
    )


@app.post("/api/qa/creative")
def qa_creative(brief_id: str = Form(...), file: UploadFile = File(...)):
    brief = _brief(brief_id)
    data = file.file.read()
    name = file.filename or "upload.png"
    return _started(registry.submit("qa_creative", brief_id,
                                    lambda progress: core("creative_qa").qa_creative(brief, data, name), target=name))


class QASamplesRequest(BaseModel):
    brief_id: str


@app.post("/api/qa/samples")
def qa_samples(req: QASamplesRequest):
    brief = _brief(req.brief_id)
    folder = volume_path("samples", PRODUCT_LINE_FOLDER[brief.offer.product_line])

    def work(progress):
        store = get_store()
        paths = store.list_files(folder)
        if not paths:
            raise FileNotFoundError(f"no sample creatives under {folder}; run scripts/upload_samples.sh")
        done = 0
        lock = threading.Lock()

        def one(path: str):
            nonlocal done
            finding = core("creative_qa").qa_creative(brief, store.read_file(path), path.rsplit("/", 1)[-1])
            with lock:
                done += 1
                progress(f"checked {done}/{len(paths)} samples")
            return finding

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(one, paths))

    return _started(registry.submit("qa_samples", brief.brief_id, work, target="Sample creatives"))


if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
def index():
    page = STATIC_DIR / "index.html"
    if page.exists():
        return FileResponse(page)
    return JSONResponse({"ok": True, "detail": "frontend not built yet; see /docs"})


import routes_genie  # noqa: E402

app.include_router(routes_genie.router)

import routes_copy  # noqa: E402

app.include_router(routes_copy.router)

import routes_offers  # noqa: E402
import routes_workflow  # noqa: E402

app.include_router(routes_offers.router)
app.include_router(routes_workflow.router)
import routes_creative  # noqa: E402

app.include_router(routes_creative.router)

import routes_activation  # noqa: E402

app.include_router(routes_activation.router)

import routes_platform  # noqa: E402

app.include_router(routes_platform.router)

import routes_domain  # noqa: E402

app.include_router(routes_domain.router)
