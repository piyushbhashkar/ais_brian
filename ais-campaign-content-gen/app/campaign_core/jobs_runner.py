"""JobsRunner: the RunRegistry API (submit, get, history) with campaign runs executed by the campaign_run job.

A submit that carries a campaign_run RunRequest claims the run record keyed by its run_key, then starts the job with
`run_now(idempotency_token=...)` unless the record already names a job run. Two replicas racing on one run_key send
the same token, so Jobs starts one run. get() reads the record the tasks write and the job run's state, and returns
the same Run the in-process registry returns. Submits without a request run in the wrapped RunRegistry.
"""
from __future__ import annotations

import functools
import logging
import os
import threading
from typing import Any, Callable, Protocol

from . import campaign_run
from .campaign_run import RunLog, RunRecord, RunRequest
from .runs import Progress, Run, RunRegistry, RunStatus
from .storage import get_store, now_utc

log = logging.getLogger(__name__)

# Jobs RunLifeCycleState -> run status. TERMINATED is decided by the result state.
LIFECYCLE_STATUS: dict[str, RunStatus] = {
    "QUEUED": "queued", "PENDING": "queued", "BLOCKED": "queued",
    "RUNNING": "running", "TERMINATING": "running", "WAITING_FOR_RETRY": "running",
    "SKIPPED": "error", "INTERNAL_ERROR": "error",
}


class JobsClient(Protocol):
    """The two calls JobsRunner makes on WorkspaceClient().jobs."""

    def run_now(self, job_id: int, *, job_parameters: dict[str, str], idempotency_token: str) -> Any: ...

    def get_run(self, run_id: int) -> Any: ...


def _name(value: Any) -> str | None:
    return None if value is None else str(getattr(value, "value", value))


def job_status(job_run: Any) -> tuple[RunStatus, str | None]:
    """(status, state message) of a Jobs run from its life cycle and result states."""
    state = job_run.state
    life_cycle, message = _name(state.life_cycle_state), state.state_message or None
    if life_cycle == "TERMINATED":
        result = _name(state.result_state)
        return ("done", None) if result == "SUCCESS" else ("error", message or f"job run ended {result}")
    status = LIFECYCLE_STATUS.get(life_cycle or "", "running")
    if life_cycle == "WAITING_FOR_RETRY":
        return status, message or "a task failed; Jobs is retrying it"
    return status, message if status == "error" else None


class JobsRunner:
    def __init__(self, job_id: int, jobs: Callable[[], JobsClient], inner: RunRegistry,
                 store: Callable[[], Any] = get_store):
        self.job_id = job_id
        self._jobs = jobs
        self._inner = inner
        self._store = store
        self._brief_of: dict[str, str] = {}
        self._notified: set[str] = set()
        self._lock = threading.Lock()
        self.on_done: Callable[[Run], None] | None = None

    @classmethod
    def from_env(cls, inner: RunRegistry) -> "JobsRunner":
        job_id = os.getenv("CAMPAIGN_RUN_JOB_ID")
        if not job_id:
            raise RuntimeError("RUNNER=jobs needs CAMPAIGN_RUN_JOB_ID, the job id of the campaign_run job")

        @functools.lru_cache(maxsize=1)
        def jobs() -> JobsClient:
            from databricks.sdk import WorkspaceClient

            return WorkspaceClient().jobs

        return cls(int(job_id), jobs, inner)

    @property
    def jobs(self) -> JobsClient:
        return self._jobs()

    def submit(self, kind: str, brief_id: str | None, fn: Callable[[Progress], Any], model: str | None = None,
               target: str | None = None, job: RunRequest | None = None) -> str:
        if job is None:
            return self._inner.submit(kind, brief_id, fn, model=model, target=target)
        runs = RunLog(self._store())
        record = runs.find(job.run_key, job.brief_id)
        if record is None:
            record = RunRecord(request=job, created_at=now_utc(), progress="Queued")
            runs.save(record)
        elif record.job_run_id is not None and self._status(record)[0] == "error":
            record = record.requeued()
            runs.save(record)
        with self._lock:
            self._brief_of[job.run_key] = job.brief_id
            self._notified.discard(job.run_key)
        if record.job_run_id is None:
            self._start(runs, record)
        return job.run_key

    def _start(self, runs: RunLog, record: RunRecord) -> None:
        try:
            started = self.jobs.run_now(self.job_id, idempotency_token=record.token(), job_parameters={
                "run_key": record.run_key, "brief_id": record.request.brief_id})
        except Exception as exc:
            log.exception("run_now failed for campaign run %s", record.run_key)
            runs.save(record.model_copy(update={"state": "failed", "finished_at": now_utc(),
                                                "error": f"could not start the campaign_run job: {exc}"}))
            return
        latest = runs.find(record.run_key, record.request.brief_id) or record
        if latest.job_run_id is None:
            runs.save(latest.model_copy(update={"job_run_id": int(started.run_id)}))

    def _status(self, record: RunRecord) -> tuple[RunStatus, str, str | None]:
        """(status, progress, error): the record for progress, the job run for whether it is still going."""
        if record.state == "held":
            return "done", record.progress, None
        if record.job_run_id is None:
            return ("error", record.progress, record.error) if record.state == "failed" else ("queued", record.progress, None)
        status, message = job_status(self.jobs.get_run(record.job_run_id))
        if status == "running" and record.state == "failed":
            return status, f"Retrying after: {record.error}", None
        if status == "done" and record.state != "held":
            return "error", record.progress, record.error or "the job finished before the publish task recorded the run"
        return status, record.progress, (record.error or message) if status == "error" else None

    def get(self, run_id: str) -> Run | None:
        if not campaign_run.is_run_key(run_id):
            return self._inner.get(run_id)
        store = self._store()
        record = RunLog(store).find(run_id, self._brief_of.get(run_id))
        if record is None:
            return self._inner.get(run_id)
        status, progress, error = self._status(record)
        brief_id = record.request.brief_id
        run = Run(run_id=run_id, kind=campaign_run.KIND, brief_id=brief_id, status=status, progress=progress,
                  error=error, started_at=record.created_at, finished_at=record.finished_at,
                  model=record.request.model, usage=record.usage, target=campaign_run.TARGET)
        if status == "done":
            plan = store.load_plan(brief_id)
            run.result = plan.model_dump(mode="json") if plan else None
            with self._lock:
                first = run_id not in self._notified
                self._notified.add(run_id)
            if first and self.on_done is not None:
                self.on_done(run)
        return run

    def history(self, brief_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return self._inner.history(brief_id, limit)
