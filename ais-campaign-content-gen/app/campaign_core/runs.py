"""Background runs (LLM and image work) polled by the UI via GET /api/runs/{run_id}.

RunRegistry runs them on a thread pool in the app process. With RUNNER=jobs, `registry` is a JobsRunner instead: a
submit that carries a campaign_run request starts the campaign_run job, and every other kind still runs here."""
from __future__ import annotations

import logging
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal

from pydantic import BaseModel

from .campaign_run import PUBLIC_STATUS, RunRequest
from .llm import trace_run
from .storage import get_store, now_utc

log = logging.getLogger(__name__)

RunStatus = Literal["queued", "running", "done", "error"]
Progress = Callable[[str], None]


@dataclass
class Run:
    run_id: str
    kind: str
    brief_id: str | None
    status: RunStatus = "queued"
    progress: str = ""
    result: Any = None
    error: str | None = None
    started_at: datetime = field(default_factory=now_utc)
    finished_at: datetime | None = None
    model: str | None = None
    usage: dict[str, int] | None = None
    target: str | None = None  # what the run worked on, e.g. a message id or creative id, shown in the run log

    def public(self) -> dict[str, Any]:
        return {"run_id": self.run_id, "status": self.status, "progress": self.progress,
                "result": self.result, "error": self.error}

    def detail(self) -> dict[str, Any]:
        return {"progress": self.progress[-2000:], "error": self.error, "model": self.model, "usage": self.usage,
                "target": self.target}


def history_row(run_id: str, kind: str, brief_id: str | None, status: str, started_at: datetime,
                finished_at: datetime | None, detail: dict[str, Any]) -> dict[str, Any]:
    return {"run_id": run_id, "kind": kind, "brief_id": brief_id, "status": PUBLIC_STATUS.get(status, status),
            "started_at": started_at.isoformat(), "finished_at": finished_at.isoformat() if finished_at else None,
            "duration_s": round((finished_at - started_at).total_seconds(), 1) if finished_at else None,
            "model": detail.get("model"), "usage": detail.get("usage"), "target": detail.get("target"),
            "error": detail.get("error")}


def _jsonable(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


class RunRegistry:
    def __init__(self, max_workers: int = 4):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="run")
        self._runs: dict[str, Run] = {}
        self._lock = threading.Lock()
        self.on_done: Callable[[Run], None] | None = None

    def submit(self, kind: str, brief_id: str | None, fn: Callable[[Progress], Any], model: str | None = None,
               target: str | None = None, job: RunRequest | None = None) -> str:
        """Runs fn here. `job` names the same work as a campaign_run request for a JobsRunner; this registry ignores it."""
        run = Run(run_id=uuid.uuid4().hex[:12], kind=kind, brief_id=brief_id, model=model, target=target)
        with self._lock:
            self._runs[run.run_id] = run
        self._pool.submit(self._execute, run, fn)
        return run.run_id

    def get(self, run_id: str) -> Run | None:
        with self._lock:
            return self._runs.get(run_id)

    def history(self, brief_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """Runs of this process merged with generation_log rows (other replicas, restarts, batch jobs), newest first."""
        rows: dict[str, dict[str, Any]] = {}
        try:
            for r in get_store().list_runs(brief_id, limit):
                rows[r.run_id] = history_row(r.run_id, r.kind, r.brief_id, r.status, r.started_at, r.finished_at, r.detail)
        except Exception:
            log.warning("generation_log read failed", exc_info=True)
        with self._lock:
            live = [r for r in self._runs.values() if brief_id is None or r.brief_id == brief_id]
        for r in live:
            rows[r.run_id] = history_row(r.run_id, r.kind, r.brief_id, r.status, r.started_at, r.finished_at, r.detail())
        return sorted(rows.values(), key=lambda r: datetime.fromisoformat(r["started_at"]), reverse=True)[:limit]

    def _execute(self, run: Run, fn: Callable[[Progress], Any]) -> None:
        def progress(msg: str) -> None:
            run.progress = msg

        run.status = "running"
        self._log(run)
        try:
            with trace_run(run.kind, brief_id=run.brief_id, run_id=run.run_id):
                run.result = _jsonable(fn(progress))
            if isinstance(run.result, dict):
                run.model = run.result.get("model") or run.model
                run.usage = run.result.get("usage") or run.usage
            run.status = "done"
            if self.on_done is not None:
                self.on_done(run)
        except Exception as exc:  # surfaced to the UI through the run record
            log.exception("run %s (%s) failed", run.run_id, run.kind)
            run.error = f"{type(exc).__name__}: {exc}"
            run.status = "error"
        run.finished_at = now_utc()
        self._log(run)

    def _log(self, run: Run) -> None:
        try:
            get_store().log_run(run.run_id, run.kind, run.brief_id, run.status, run.started_at, run.finished_at,
                                run.detail())
        except Exception:
            log.warning("generation_log write failed for run %s", run.run_id, exc_info=True)


def _make_registry():
    if os.getenv("RUNNER", "inprocess").lower() == "jobs":
        from .jobs_runner import JobsRunner

        return JobsRunner.from_env(RunRegistry())
    return RunRegistry()


registry = _make_registry()
