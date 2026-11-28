"""Platform page: the live state of every Databricks component the app runs on, one card per component.

Each section reads its component with the app's WorkspaceClient on its own thread. A section that raises or runs past
SECTION_TIMEOUT_S becomes that card's error; the other cards still render. The whole answer is cached for CACHE_TTL_S.
"""
from __future__ import annotations

import concurrent.futures as cf
import functools
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from campaign_core import lakebase, tracing_health
from campaign_core.storage import CATALOG, SCHEMA, DeltaStore

router = APIRouter()

SECTION_TIMEOUT_S = 15
CACHE_TTL_S = 30
JOB_NAME = "ais_campaign_batch_generation"
APP_NAME = "ais-campaign-studio"
WRITTEN_TABLES = ("campaign_briefs", "comm_plans", "creatives", "generation_log")
# Governed tables the app reads (the pipeline's gold offers) and publishes (the activation view for downstream agents).
READ_TABLES = {"gold_campaign_offers": "Read", "content_activation": "Published"}
LAKEBASE_TABLES = (("status_events", "Status events"), ("asset_versions", "Versions"), ("comments", "Comments"))
MODEL_ROLES = {"copy": "Copy", "copy_fast": "Fast copy", "judge": "Judge", "image": "Image", "image_fast": "Fast image"}

Status = Literal["ok", "running", "warn", "error", "off"]


class Item(BaseModel):
    name: str
    detail: str = ""
    status: Status | None = None
    at: str | None = None
    url: str | None = None
    tags: list[str] = Field(default_factory=list)


class Component(BaseModel):
    key: str
    kind: str
    name: str
    status: Status
    state: str
    at: str | None = None
    at_label: str | None = None
    url: str | None = None
    items: list[Item] = Field(default_factory=list)
    error: str | None = None


class Platform(BaseModel):
    host: str | None
    checked_at: str
    components: list[Component]


@functools.cache
def workspace():
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient()


def sql(statement: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Runs on the app's SQL warehouse whatever STORAGE is, since Unity Catalog is what the card reports on."""
    return DeltaStore().query(statement, params)


def _host(w) -> str | None:
    host = (getattr(w.config, "host", None) or "").rstrip("/")
    return (host if host.startswith("http") else f"https://{host}") if host else None


def _iso(value: Any) -> str | None:
    """SDK times arrive as ISO strings, epoch milliseconds, protobuf Timestamps or datetimes."""
    if value in (None, ""):
        return None
    if hasattr(value, "seconds"):
        return datetime.fromtimestamp(value.seconds, timezone.utc).isoformat()
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        return datetime.fromtimestamp(int(value) / 1000, timezone.utc).isoformat()
    return str(value)


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value) or "")


def _words(value: str) -> str:
    return value.replace("_", " ").capitalize()


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


# ---- sections ---------------------------------------------------------------------------------------------------

UPDATE_STATUS = {"COMPLETED": "ok", "FAILED": "error", "CANCELED": "warn"}


def _expectations(w, pipeline_id: str, update_id: str) -> list[Item]:
    """The SDK's PipelineEvent drops `details`, where flow_progress carries data_quality, so this reads the raw events."""
    page = w.api_client.do("GET", f"/api/2.0/pipelines/{pipeline_id}/events",
                           query={"max_results": 250, "order_by": "timestamp desc"})
    totals: dict[tuple[str, str], list[int]] = {}
    for ev in page.get("events", []):
        if ev.get("event_type") != "flow_progress" or (ev.get("origin") or {}).get("update_id") != update_id:
            continue
        for e in (((ev.get("details") or {}).get("flow_progress") or {}).get("data_quality") or {}).get("expectations") or []:
            t = totals.setdefault((e["name"], e.get("dataset", "")), [0, 0])
            t[0] += e.get("passed_records", 0)
            t[1] += e.get("failed_records", 0)
    return [Item(name=name, detail=f"{passed:,} passed, {failed:,} failed · {dataset.rsplit('.', 1)[-1]}",
                 status="warn" if failed else "ok")
            for (name, dataset), (passed, failed) in sorted(totals.items())]


def pipeline(w, host: str | None) -> Component:
    pid = os.getenv("OFFER_PIPELINE_ID", "").strip()
    base = dict(key="pipeline", kind="Lakeflow pipeline")
    if not pid:
        return Component(**base, name="ais_offer_catalog_pipeline", status="off", state="OFFER_PIPELINE_ID is not set")
    p = w.pipelines.get(pid)
    url = f"{host}/pipelines/{pid}"
    latest = (p.latest_updates or [None])[0]
    if latest is None:
        return Component(**base, name=p.name, status="off", state="No updates yet", url=url)
    state = _enum(latest.state)
    items = _expectations(w, pid, latest.update_id)
    failing = sum(1 for i in items if i.status == "warn")
    status = UPDATE_STATUS.get(state, "running")
    if status == "ok" and failing:
        status = "warn"
    quality = f" · {_plural(len(items), 'expectation')}, {failing} with failures" if items else ""
    return Component(**base, name=p.name, status=status, state=f"{_words(state)}{quality}",
                     at=_iso(latest.creation_time), at_label="Last update", url=f"{url}/updates/{latest.update_id}", items=items)


def unity_catalog(w, host: str | None) -> Component:
    schema_url = f"{host}/explore/data/{CATALOG}/{SCHEMA}"
    base = dict(key="unity_catalog", kind="Unity Catalog", name=f"{CATALOG}.{SCHEMA}", url=schema_url)
    names = (*WRITTEN_TABLES, *READ_TABLES)
    listed = ", ".join(f"'{n}'" for n in names)
    info = sql(f"""SELECT t.table_name, t.table_type, t.last_altered,
                          array_join(collect_list(concat(g.tag_name, '=', g.tag_value)), ',') AS tags
                   FROM {CATALOG}.information_schema.tables t
                   LEFT JOIN {CATALOG}.information_schema.table_tags g
                     ON g.schema_name = t.table_schema AND g.table_name = t.table_name
                   WHERE t.table_schema = :schema AND t.table_name IN ({listed})
                   GROUP BY t.table_name, t.table_type, t.last_altered""", {"schema": SCHEMA})
    counts = {r["t"]: int(r["n"]) for r in sql(" UNION ALL ".join(
        f"SELECT '{n}' AS t, count(*) AS n FROM {CATALOG}.{SCHEMA}.{n}" for n in WRITTEN_TABLES))}
    rows = {r["table_name"]: r for r in info}
    items = []
    for n in names:
        r = rows.get(n)
        tags = sorted(t for t in (r or {}).get("tags", "").split(",") if t) if r else []
        role = "Written" if n in WRITTEN_TABLES else READ_TABLES[n]
        detail = f"{role} · {_plural(counts[n], 'row')}" if n in counts else f"{role} · {_words(r['table_type']).lower()}" if r else "Missing"
        items.append(Item(name=n, detail=detail, status="ok" if r else "error", at=_iso(r and r.get("last_altered")),
                          url=f"{schema_url}/{n}", tags=tags))
    missing = [i.name for i in items if i.status == "error"]
    tagged = sum(len(i.tags) for i in items)
    local = os.getenv("STORAGE", "delta").lower() == "local"
    state = (f"{len(missing)} missing: {', '.join(missing)}" if missing else
             f"{len(WRITTEN_TABLES)} tables written, {len(READ_TABLES)} read · {_plural(tagged, 'governed tag')}")
    if local:
        state = f"STORAGE=local, the app writes local files · {state}"
    return Component(**base, status="error" if missing else "off" if local else "ok", state=state,
                     at=max((i.at for i in items if i.at and i.name in WRITTEN_TABLES), default=None), at_label="Last write",
                     items=items)


def lakebase_db(w, host: str | None) -> Component:
    base = dict(key="lakebase", kind="Lakebase", name=lakebase.PROJECT)
    b = lakebase.backend()
    started = time.monotonic()
    b.run("SELECT 1")
    ms = round((time.monotonic() - started) * 1000)
    counts = b.run("SELECT " + ", ".join(f"(SELECT count(*) FROM {t}) AS {t}" for t, _ in LAKEBASE_TABLES))[0]
    items = [Item(name=t, detail=f"{label} · {_plural(int(counts[t]), 'row')}", status="ok") for t, label in LAKEBASE_TABLES]
    if b.dialect != "postgres":
        return Component(**base, status="off", state=f"STORAGE=local, a SQLite file stands in · {ms} ms", items=items)
    project = w.postgres.get_project(name=f"projects/{lakebase.PROJECT}")
    endpoint = os.getenv("LAKEBASE_ENDPOINT") or f"{lakebase.BRANCH}/endpoints/primary"
    compute = _enum(getattr(w.postgres.get_endpoint(name=endpoint).status, "current_state", ""))
    pg = getattr(project.status, "pg_version", None)
    state = f"Connected in {ms} ms · compute {compute.lower() or 'unknown'}" + (f" · Postgres {pg}" if pg else "")
    return Component(**base, status="ok", state=state, at=_iso(getattr(project.status, "compute_last_active_time", None)), at_label="Compute last active",
                     url=f"{host}/lakebase/projects/{project.uid}", items=items)


ENDPOINT_STATUS = {"READY": "ok", "NOT_READY": "error"}


def models(w, host: str | None) -> Component:
    from app import MODELS

    roles: dict[str, list[str]] = {}
    for role, name in MODELS.items():
        roles.setdefault(name, []).append(MODEL_ROLES.get(role, role))
    items = []
    for name, used_as in roles.items():
        try:
            ep = w.serving_endpoints.get(name)
            ready, updating = _enum(ep.state.ready), _enum(ep.state.config_update)
            status = "running" if updating == "IN_PROGRESS" else ENDPOINT_STATUS.get(ready, "warn")
            detail = f"{', '.join(used_as)} · {_words(ready).lower() or 'unknown'}"
        except Exception as exc:
            status, detail = "error", f"{', '.join(used_as)} · {type(exc).__name__}: {exc}"[:200]
        items.append(Item(name=name, detail=detail, status=status, url=f"{host}/ml/endpoints/{name}"))
    ready = sum(1 for i in items if i.status == "ok")
    status = "ok" if ready == len(items) else "error" if any(i.status == "error" for i in items) else "warn"
    return Component(key="models", kind="Model Serving", name="Foundation Model APIs", status=status,
                     state=f"{ready} of {_plural(len(items), 'endpoint')} ready", url=f"{host}/ml/endpoints", items=items)


def genie(w, host: str | None) -> Component:
    from routes_genie import configured_space_id, space_url

    space_id = configured_space_id()
    base = dict(key="genie", kind="Genie space")
    if not space_id:
        return Component(**base, name="Genie space", status="off", state="GENIE_SPACE_ID is not set")
    space = w.genie.get_space(space_id)
    warehouse = getattr(space, "warehouse_id", None)
    return Component(**base, name=space.title or space_id, status="ok",
                     state="Answers the Ask page" + (f" · warehouse {warehouse}" if warehouse else ""),
                     url=space_url(host or "", space_id))


def tracing(w, host: str | None) -> Component:
    t = tracing_health.status()
    exp_id = t["experiment_id"]
    base = dict(key="tracing", kind="MLflow tracing")
    name, url = "MLflow traces", None
    if exp_id:
        name = w.experiments.get_experiment(exp_id).experiment.name or exp_id
        url = f"{host}/ml/experiments/{exp_id}/traces"
    dest = t["destination"]
    items = []
    if dest and dest != "mlflow_experiment":
        items.append(Item(name="Spans table", detail=dest, status="ok",
                          url=f"{host}/explore/data/{dest.replace('.', '/')}"))
    items.append(Item(name="Last good export", detail="" if t["last_export_ok_at"] else "None since the app started",
                      status="ok" if t["last_export_ok_at"] else None, at=t["last_export_ok_at"]))
    if t["last_export_error"]:
        items.append(Item(name=f"Last failed export, {_plural(t['error_count'], 'failure')}",
                          detail=t["last_export_error"], status="error", at=t["last_export_error_at"]))
    if not t["enabled"]:
        status, state = "off", "Tracing is off in this process"
    elif not t["ok"]:
        status, state = "error", f"Export failing · {_plural(t['error_count'], 'failure')}"
    elif t["last_export_ok_at"]:
        status, state = "ok", "Exporting"
    else:
        status, state = "warn", "No trace exported since the app started"
    failing = status == "error"
    return Component(**base, name=name, status=status, state=state, url=url, items=items,
                     at=t["last_export_error_at"] if failing else t["last_export_ok_at"],
                     at_label="Last failure" if failing else "Last export")


RUN_STATUS = {"SUCCESS": "ok", "FAILED": "error", "TIMEDOUT": "error", "CANCELED": "warn", "INTERNAL_ERROR": "error"}
RUN_WORDS = {"SUCCESS": "succeeded", "FAILED": "failed", "TIMEDOUT": "timed out", "CANCELED": "canceled"}


def _find_job(w):
    job_id = os.getenv("BATCH_JOB_ID", "").strip()
    if job_id:
        return w.jobs.get(int(job_id))
    me = (w.current_user.me().user_name or "").split("@")[0].replace(".", "_")
    for name in (JOB_NAME, f"[dev {me}] {JOB_NAME}"):
        found = next(iter(w.jobs.list(name=name, limit=1)), None)
        if found is not None:
            return found
    return None


def batch_job(w, host: str | None) -> Component:
    base = dict(key="job", kind="Lakeflow Job")
    job = _find_job(w)
    if job is None:
        return Component(**base, name=JOB_NAME, status="off", state="Not deployed (resources/job.yml)")
    url = f"{host}/jobs/{job.job_id}"
    run = next(iter(w.jobs.list_runs(job_id=job.job_id, limit=1)), None)
    name = job.settings.name
    if run is None:
        return Component(**base, name=name, status="off", state="Deployed, never run", url=url)
    life, result = _enum(run.state.life_cycle_state), _enum(run.state.result_state)
    status = RUN_STATUS.get(result, "warn") if result else "running"
    state = (RUN_WORDS.get(result) or _words(result or life).lower()).capitalize()
    return Component(**base, name=name, status=status, state=state, at=_iso(run.start_time), at_label="Last run",
                     url=run.run_page_url or url)


APP_STATUS = {"RUNNING": "ok", "DEPLOYING": "running", "STARTING": "running", "CRASHED": "error", "UNAVAILABLE": "error"}


def databricks_app(w, host: str | None) -> Component:
    name = os.getenv("DATABRICKS_APP_NAME") or APP_NAME
    a = w.apps.get(name)
    state = _enum(getattr(a.app_status, "state", ""))
    compute = _enum(getattr(a.compute_status, "state", ""))
    deployed = getattr(a.active_deployment, "create_time", None) if a.active_deployment else None
    return Component(key="app", kind="Databricks App", name=name, status=APP_STATUS.get(state, "warn"),
                     state=f"{_words(state) or 'Unknown'} · compute {compute.lower() or 'unknown'}",
                     at=_iso(deployed or a.update_time), at_label="Deployed", url=f"{host}/apps/{name}",
                     items=[Item(name="App URL", detail=a.url, url=a.url)] if a.url else [])


# Journey order: offers land through Lakeflow into Unity Catalog, models write the copy, Lakebase holds the review,
# Genie answers questions, MLflow records every model call, the job batches it, and the App serves it all.
SECTIONS: tuple[tuple[str, str, Callable[[Any, str | None], Component]], ...] = (
    ("pipeline", "Lakeflow pipeline", pipeline),
    ("unity_catalog", "Unity Catalog", unity_catalog),
    ("models", "Model Serving", models),
    ("lakebase", "Lakebase", lakebase_db),
    ("genie", "Genie space", genie),
    ("tracing", "MLflow tracing", tracing),
    ("job", "Lakeflow Job", batch_job),
    ("app", "Databricks App", databricks_app),
)

_pool = cf.ThreadPoolExecutor(max_workers=len(SECTIONS), thread_name_prefix="platform")
_lock = threading.Lock()
_cache: tuple[float, Platform] | None = None


def _failed(key: str, kind: str, state: str, error: str) -> Component:
    return Component(key=key, kind=kind, name=kind, status="error", state=state, error=error[:500])


def gather() -> Platform:
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        w = workspace()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        return Platform(host=None, checked_at=checked_at,
                        components=[_failed(key, kind, "No workspace client", error) for key, kind, _ in SECTIONS])
    host = _host(w)
    futures = [(key, kind, _pool.submit(fn, w, host)) for key, kind, fn in SECTIONS]
    cf.wait([f for _, _, f in futures], timeout=SECTION_TIMEOUT_S)
    out = []
    for key, kind, f in futures:
        if not f.done():
            out.append(_failed(key, kind, f"No answer within {SECTION_TIMEOUT_S} s", f"Timed out after {SECTION_TIMEOUT_S} s"))
        elif f.exception() is not None:
            exc = f.exception()
            out.append(_failed(key, kind, "Could not read this component", f"{type(exc).__name__}: {exc}"))
        else:
            out.append(f.result())
    return Platform(host=host, checked_at=checked_at, components=out)


@router.get("/api/platform", response_model=Platform)
def get_platform(refresh: bool = False) -> Platform:
    global _cache
    with _lock:
        if refresh or _cache is None or time.monotonic() - _cache[0] > CACHE_TTL_S:
            _cache = (time.monotonic(), gather())
        return _cache[1]
