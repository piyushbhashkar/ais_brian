"""One campaign run: a brief's comm plan through generate -> paint -> render -> qa -> publish, as the campaign_run job.

A run is keyed by `run_key`, a sha256 of what it is a generation of, so a double submit names the same run. Its
record is the generation_log row whose run_id is the run_key: the app writes it before starting the job, each task
updates its state and progress, and the app polls it. Each step reads what is already stored and does only the
missing work, so a retried task or a re-queued run converges on the same plan, PNGs and Brand QA verdicts.
"""
from __future__ import annotations

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from . import plan_history
from .models import CampaignBrief, CommPlan, Creative, CreativeLanguage, CreativeQA, StoredQAFinding
from .render import RENDER_INPUT_FIELDS, RenderSpec
from .storage import LANGUAGE_SUFFIX, RunRow, now_utc, volume_path

KIND = "generate_plan"
TARGET = "Campaign run"
Step = Literal["generate", "paint", "render", "qa", "publish"]
STEPS: tuple[Step, ...] = ("generate", "paint", "render", "qa", "publish")
RunState = Literal["queued", "generating", "painting", "rendering", "checking", "held", "failed"]
STEP_STATE: dict[Step, RunState] = {"generate": "generating", "paint": "painting", "render": "rendering",
                                    "qa": "checking", "publish": "checking"}
STEP_LABEL: dict[Step, str] = {"generate": "Writing copy", "paint": "Painting scenes", "render": "Rendering PNGs",
                               "qa": "Running Brand QA", "publish": "Handing off for review"}
# Run state as the UI's run poller knows it (runs.RunStatus). `held` is a finished run waiting for a human.
PUBLIC_STATUS: dict[str, str] = {"queued": "queued", "generating": "running", "painting": "running",
                                 "rendering": "running", "checking": "running", "held": "done", "failed": "error"}
SCAN_LIMIT = 500
PROGRESS_EVERY_S = 2.0


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def run_key(subject: str, version: str, fact_hash: str, scheduled_for: str) -> str:
    """sha256(binding_or_brief, version, fact_hash, scheduled_for): 64 hex characters, the Jobs idempotency limit."""
    return _digest([subject, version, fact_hash, scheduled_for])


def is_run_key(value: str) -> bool:
    return len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


class RunRequest(BaseModel):
    """What the app asked for. Until bindings and template versions exist, the subject is the brief and its version
    is the brief's content plus these generation settings, so editing either names a new run."""
    run_key: str
    brief_id: str
    scheduled_for: str
    model: str | None = None
    with_judge: bool = True
    variants_per_message: int = 2
    audience_variants: list[str] = ["core"]
    rerun: bool = False
    replace: bool = False


def request_for(brief: CampaignBrief, *, scheduled_for: datetime | None = None, **settings: Any) -> RunRequest:
    """A run of `brief` for `scheduled_for`, by default the current UTC minute, so a double submit is one run."""
    when = (scheduled_for or now_utc()).replace(second=0, microsecond=0).isoformat()
    probe = RunRequest(run_key="", brief_id=brief.brief_id, scheduled_for=when, **settings)
    version = _digest([brief.model_dump(mode="json", exclude={"status"}),
                       probe.model_dump(mode="json", exclude={"run_key", "brief_id", "scheduled_for"})])
    key = run_key(brief.brief_id, version, _digest(brief.offer.model_dump(mode="json")), when)
    return probe.model_copy(update={"run_key": key})


class StepOutcome(BaseModel):
    done: int = 0
    skipped: int = 0


class RunRecord(BaseModel):
    request: RunRequest
    created_at: datetime
    state: RunState = "queued"
    finished_at: datetime | None = None
    job_run_id: int | None = None
    attempt: int = Field(0, description="Bumped when a failed run is submitted again; part of the Jobs token")
    progress: str = ""
    error: str | None = None
    steps: dict[Step, StepOutcome] = Field(default_factory=dict)
    usage: dict[str, int] | None = None

    @property
    def run_key(self) -> str:
        return self.request.run_key

    def token(self) -> str:
        """The run_now idempotency token: the run_key, then a fresh one per re-queue of a failed run."""
        return self.run_key if self.attempt == 0 else _digest([self.run_key, self.attempt])

    def requeued(self) -> "RunRecord":
        return self.model_copy(update={"attempt": self.attempt + 1, "state": "queued", "job_run_id": None,
                                       "error": None, "finished_at": None, "progress": "Queued again"})

    def detail(self) -> dict[str, Any]:
        body = self.model_dump(mode="json", exclude={"state", "created_at", "finished_at"})
        return {**body, "run_key": self.run_key, "model": self.request.model, "target": TARGET}

    @classmethod
    def from_row(cls, row: RunRow) -> "RunRecord":
        return cls.model_validate({**row.detail, "state": row.status, "created_at": row.started_at,
                                   "finished_at": row.finished_at})


class RunLog:
    """Run records in generation_log through the store's log_run/list_runs."""

    def __init__(self, store):
        self.store = store

    def save(self, record: RunRecord) -> None:
        self.store.log_run(record.run_key, KIND, record.request.brief_id, record.state, record.created_at,
                           record.finished_at, record.detail())

    def find(self, key: str, brief_id: str | None = None) -> RunRecord | None:
        for row in self.store.list_runs(brief_id, SCAN_LIMIT):
            if row.run_id == key and row.detail.get("run_key") == key:
                return RunRecord.from_row(row)
        return None


@dataclass
class Deps:
    """The model-backed work each step calls, swapped in tests."""
    generate_comm_plan: Callable[..., CommPlan]
    scene_prompt: Callable[[CampaignBrief, Creative], str]
    paint_background: Callable[[str], bytes]
    render: Callable[[RenderSpec], bytes]
    qa_creative: Callable[..., Any]

    @classmethod
    def default(cls) -> "Deps":
        from . import art_direction, creative_qa, image_gen, pipeline
        from . import render as server_render

        return cls(generate_comm_plan=pipeline.generate_comm_plan, scene_prompt=art_direction.scene_prompt,
                   paint_background=lambda prompt: image_gen.generate_clean_background(prompt)[0],
                   render=server_render.render, qa_creative=creative_qa.qa_creative)


class StepFailed(RuntimeError):
    pass


@dataclass
class Task:
    store: Any
    log: RunLog
    record: RunRecord
    brief: CampaignBrief
    deps: Deps
    _saved_at: float = field(default=0.0)

    def progress(self, message: str) -> None:
        self.record.progress = message
        if time.monotonic() - self._saved_at >= PROGRESS_EVERY_S:
            self.save()

    def save(self) -> None:
        self._saved_at = time.monotonic()
        self.log.save(self.record)

    def plan(self) -> CommPlan:
        plan = self.store.load_plan(self.brief.brief_id)
        if plan is None:
            raise StepFailed(f"no plan for {self.brief.brief_id}; the generate task has not finished")
        return plan


def render_targets(brief: CampaignBrief, creative: Creative) -> list[tuple[CreativeLanguage, str]]:
    """(language, PNG path) for each language the brief wants and the creative has copy for. The path carries a hash
    of every render input, so a PNG on disk is current by construction and an edit renders to a new path."""
    has_copy = {"th": creative.copy_th is not None, "en": creative.copy_en is not None}
    has_copy["bilingual"] = has_copy["th"] and has_copy["en"]
    inputs = creative.model_dump(mode="json", include=set(RENDER_INPUT_FIELDS))
    return [(lang, volume_path("creatives", brief.brief_id,
                               f"{creative.file_stem}_{LANGUAGE_SUFFIX[lang]}_{_digest([inputs, lang])[:12]}.png"))
            for lang in brief.creative_languages if has_copy[lang]]


def _pooled(fn: Callable[[Creative], None], creatives: list[Creative]) -> dict[str, str]:
    """Runs fn on each creative, four at a time, and returns {creative_id: error} for the ones that raised."""
    def guarded(c: Creative) -> tuple[str, str | None]:
        try:
            fn(c)
            return c.creative_id, None
        except Exception as exc:
            return c.creative_id, f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=4) as pool:
        return {cid: err for cid, err in pool.map(guarded, creatives) if err}


def _raise_on(errors: dict[str, str], total: int, what: str) -> None:
    if errors:
        first = next(iter(errors.items()))
        raise StepFailed(f"{len(errors)} of {total} {what} failed; first {first[0]}: {first[1]}")


def generate(t: Task) -> StepOutcome:
    req, store = t.record.request, t.store
    existing = store.load_plan(req.brief_id)
    if existing is not None and existing.generated_at >= t.record.created_at:
        return StepOutcome(skipped=1)
    plan_history.require_replace(existing, req.replace)
    plan = t.deps.generate_comm_plan(
        t.brief, model=req.model, with_judge=req.with_judge, progress=t.progress,
        variants_per_message=req.variants_per_message, audience_variants=req.audience_variants,
        prior_plan=existing if req.rerun else None)
    current = store.load_plan(req.brief_id)
    if current is not None:
        plan_history.snapshot(store, current)
    store.save_plan(plan)
    t.record.usage = plan.usage.model_dump() if plan.usage else None
    return StepOutcome(done=1)


def paint(t: Task) -> StepOutcome:
    creatives = t.plan().creatives
    todo = [c for c in creatives if not c.background_path]

    def one(c: Creative) -> None:
        prompt = t.deps.scene_prompt(t.brief, c)
        path = volume_path("backgrounds", t.brief.brief_id, f"{c.creative_id}.png")
        t.store.write_file(path, t.deps.paint_background(prompt))
        t.store.upsert_creative(c.model_copy(update={"background_path": path, "scene_prompt": prompt}))
        t.progress(f"Painted {c.creative_id}")

    _raise_on(_pooled(one, todo), len(todo), "backgrounds")
    return StepOutcome(done=len(todo), skipped=len(creatives) - len(todo))


def render(t: Task) -> StepOutcome:
    creatives = t.plan().creatives
    on_disk = set(t.store.list_files(volume_path("creatives", t.brief.brief_id)))
    outcome = StepOutcome()
    for c in creatives:
        for lang, path in render_targets(t.brief, c):
            if path in on_disk:
                outcome.skipped += 1
            else:
                t.store.write_file(path, t.deps.render(RenderSpec(t.brief.brief_id, c, lang)))
                outcome.done += 1
                t.progress(f"Rendered {c.creative_id} ({lang})")
            t.store.set_rendered_path(c, lang, path)
    return outcome


def qa(t: Task) -> StepOutcome:
    creatives = t.plan().creatives
    todo = [c for c in creatives if c.qa is None and render_targets(t.brief, c)]

    def one(c: Creative) -> None:
        findings = []
        for lang, path in render_targets(t.brief, c):
            finding = t.deps.qa_creative(t.brief, t.store.read_file(path), f"{c.file_stem}_{LANGUAGE_SUFFIX[lang]}.png",
                                         creative=c)
            findings.append(StoredQAFinding.model_validate(finding.model_dump()))
        t.store.upsert_creative(c.model_copy(update={"qa": CreativeQA.from_findings(findings, now_utc())}))
        t.progress(f"Checked {c.creative_id}")

    _raise_on(_pooled(one, todo), len(todo), "Brand QA read-backs")
    return StepOutcome(done=len(todo), skipped=len(creatives) - len(todo))


def publish(t: Task) -> StepOutcome:
    """Hands the plan to a human: the brief moves from ready to in_review and the run ends `held`. Nothing here
    approves; release without a person waits for approved template versions (migration phase 5)."""
    creatives = t.plan().creatives
    flagged = [c.creative_id for c in creatives if c.qa is None or c.qa.verdict != "checked"]
    brief = t.store.get_brief(t.brief.brief_id)
    moved = brief is not None and brief.status == "ready"
    if moved:
        t.store.upsert_brief(brief.model_copy(update={"status": "in_review"}))
    t.record.progress = (f"Brand QA flagged {len(flagged)} of {len(creatives)} creatives; waiting for review"
                         if flagged else f"Brand QA passed on {len(creatives)} creatives; waiting for review")
    return StepOutcome(done=int(moved), skipped=int(not moved))


STEP_WORK: dict[Step, Callable[[Task], StepOutcome]] = {
    "generate": generate, "paint": paint, "render": render, "qa": qa, "publish": publish}


def run_task(step: Step, key: str, brief_id: str, *, store=None, deps: Deps | None = None,
             job_run_id: int | None = None) -> StepOutcome:
    """Runs one job task against the run record. Raises after recording `failed`, so Jobs retries the task."""
    from .llm import trace_run
    from .storage import get_store

    store = store or get_store()
    log = RunLog(store)
    record = log.find(key, brief_id)
    if record is None:
        raise LookupError(f"no campaign run {key} for brief {brief_id} in generation_log")
    brief = store.get_brief(brief_id)
    if brief is None:
        raise LookupError(f"brief {brief_id} not found")
    record.state, record.error, record.finished_at = STEP_STATE[step], None, None
    record.progress = STEP_LABEL[step]
    record.job_run_id = record.job_run_id or job_run_id
    task = Task(store=store, log=log, record=record, brief=brief, deps=deps or Deps.default())
    task.save()
    try:
        with trace_run(f"campaign_run.{step}", brief_id=brief_id, run_id=key):
            outcome = STEP_WORK[step](task)
    except Exception as exc:
        record.state, record.error, record.finished_at = "failed", f"{step}: {type(exc).__name__}: {exc}", now_utc()
        task.save()
        raise
    record.steps[step] = outcome
    if step == STEPS[-1]:
        record.state, record.finished_at = "held", now_utc()
    else:
        record.progress = f"{STEP_LABEL[step]}: {outcome.done} done, {outcome.skipped} already done"
    task.save()
    return outcome
