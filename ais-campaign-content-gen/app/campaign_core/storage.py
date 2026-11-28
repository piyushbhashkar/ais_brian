"""Persistence for briefs, comm plans, creatives, run logs and volume files.

Two backends share one interface. `DeltaStore` writes Unity Catalog Delta tables through the SQL Statement
Execution API and the volume through the Files API. `LocalStore` keeps the same data as JSON files on disk and
is selected with STORAGE=local (tests, offline dev).
"""
from __future__ import annotations

import functools
import io
import json
import os
import random
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import CampaignBrief, CommPlan, Creative, MessageCopy, ValidationReport

CATALOG = os.getenv("CATALOG", "ais_nbo_demo_catalog")
SCHEMA = os.getenv("SCHEMA", "campaign_studio")
FQ = f"{CATALOG}.{SCHEMA}"
VOLUME_ROOT = f"/Volumes/{CATALOG}/{SCHEMA}/assets"
CHANNEL_ORDER = {"SMS": 0, "MMS": 1, "PNS": 2}
LANGUAGE_SUFFIX = {"th": "TH", "en": "EN", "bilingual": "BI"}


class StorageError(RuntimeError):
    pass


class StaleWrite(StorageError):
    """A versioned save lost a race: the row changed after this writer read it. The API answers 409; reload, retry."""


# Delta optimistic-concurrency failures: the statement committed nothing, so running it again is safe. Every write
# here is a keyed MERGE, UPDATE or DELETE that sets absolute values, so a retry converges to the same rows.
CONFLICT = re.compile(r"DELTA_CONCURRENT_\w+|Concurrent\w*Exception|DELTA_METADATA_CHANGED|DELTA_PROTOCOL_CHANGED")
CONFLICT_ATTEMPTS = 6


def _backoff(attempt: int) -> float:
    """Full jitter over 0.25 s doubling per attempt, capped at 8 s."""
    return random.uniform(0, min(8.0, 0.25 * 2 ** attempt))


@dataclass(frozen=True)
class RunRow:
    """One generation_log row; `detail` carries progress, error, model and usage."""

    run_id: str
    kind: str
    brief_id: str | None
    status: str
    started_at: datetime
    finished_at: datetime | None
    detail: dict[str, Any]


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def volume_path(*parts: str) -> str:
    return "/".join([VOLUME_ROOT, *(p.strip("/") for p in parts)])


def is_volume_path(path: str) -> bool:
    return path.startswith(VOLUME_ROOT + "/") and ".." not in path.split("/")


def rendered_path(creative: Creative, language: str) -> str:
    return volume_path("creatives", creative.brief_id, f"{creative.file_stem}_{LANGUAGE_SUFFIX[language]}.png")


def message_sort_key(m: MessageCopy) -> tuple:
    digits = "".join(ch for ch in m.stage_key if ch.isdigit())
    return (int(digits) if digits else 0, m.stage_key, CHANNEL_ORDER.get(m.channel, 9))


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _ts(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


class DeltaStore:
    def __init__(self, warehouse_id: str | None = None):
        self.warehouse_id = warehouse_id or os.getenv("DATABRICKS_WAREHOUSE_ID", "cd0a61e991771eba")
        self._client = None
        self._lock = threading.Lock()

    @property
    def w(self):
        with self._lock:
            if self._client is None:
                from databricks.sdk import WorkspaceClient

                self._client = WorkspaceClient()
            return self._client

    def query(self, statement: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Runs one statement, retrying Delta concurrency conflicts (CONFLICT) with jittered backoff."""
        from databricks.sdk.service.sql import StatementParameterListItem, StatementState

        items = []
        for name, value in (params or {}).items():
            if isinstance(value, datetime):
                items.append(StatementParameterListItem(name=name, value=_ts(value), type="TIMESTAMP"))
            elif isinstance(value, int) and not isinstance(value, bool):
                items.append(StatementParameterListItem(name=name, value=str(value), type="INT"))
            else:
                items.append(StatementParameterListItem(name=name, value=None if value is None else str(value)))
        for attempt in range(CONFLICT_ATTEMPTS):
            resp = self._run(statement, items)
            if resp.status.state == StatementState.SUCCEEDED:
                break
            err = resp.status.error.message if resp.status.error else str(resp.status.state)
            if not CONFLICT.search(err) or attempt == CONFLICT_ATTEMPTS - 1:
                raise StorageError(f"SQL failed: {err}")
            time.sleep(_backoff(attempt))
        if not resp.manifest or not resp.manifest.schema or not resp.manifest.schema.columns:
            return []
        cols = [c.name for c in resp.manifest.schema.columns]
        rows = list((resp.result.data_array if resp.result else None) or [])
        chunk = resp.result.next_chunk_index if resp.result else None
        while chunk is not None:
            part = self.w.statement_execution.get_statement_result_chunk_n(resp.statement_id, chunk)
            rows.extend(part.data_array or [])
            chunk = part.next_chunk_index
        return [dict(zip(cols, r)) for r in rows]

    def _run(self, statement: str, items: list) -> Any:
        from databricks.sdk.service.sql import (
            Disposition,
            ExecuteStatementRequestOnWaitTimeout,
            Format,
            StatementState,
        )

        resp = self.w.statement_execution.execute_statement(
            statement=statement,
            warehouse_id=self.warehouse_id,
            parameters=items or None,
            wait_timeout="30s",
            on_wait_timeout=ExecuteStatementRequestOnWaitTimeout.CONTINUE,
            format=Format.JSON_ARRAY,
            disposition=Disposition.INLINE,
        )
        deadline = time.monotonic() + 600
        while resp.status.state in (StatementState.PENDING, StatementState.RUNNING):
            if time.monotonic() > deadline:
                self.w.statement_execution.cancel_execution(resp.statement_id)
                raise StorageError(f"statement {resp.statement_id} timed out")
            time.sleep(1)
            resp = self.w.statement_execution.get_statement(resp.statement_id)
        return resp

    def list_briefs(self) -> list[CampaignBrief]:
        rows = self.query(f"SELECT payload FROM {FQ}.campaign_briefs ORDER BY brief_id")
        return [CampaignBrief.model_validate_json(r["payload"]) for r in rows]

    def get_brief(self, brief_id: str) -> CampaignBrief | None:
        rows = self.query(f"SELECT payload FROM {FQ}.campaign_briefs WHERE brief_id = :id", {"id": brief_id})
        return CampaignBrief.model_validate_json(rows[0]["payload"]) if rows else None

    def upsert_brief(self, brief: CampaignBrief) -> None:
        self.query(
            f"""MERGE INTO {FQ}.campaign_briefs t
            USING (SELECT :id AS brief_id, :payload AS payload, :status AS status, :ts AS updated_at) s
            ON t.brief_id = s.brief_id
            WHEN MATCHED THEN UPDATE SET payload = s.payload, status = s.status, updated_at = s.updated_at
            WHEN NOT MATCHED THEN INSERT (brief_id, payload, status, updated_at)
              VALUES (s.brief_id, s.payload, s.status, s.updated_at)""",
            {"id": brief.brief_id, "payload": brief.model_dump_json(), "status": brief.status, "ts": now_utc()},
        )

    def save_plan(self, plan: CommPlan) -> None:
        """One comm_plans row per message, plus one payload-less row per other report key (PLAN, creative ids)."""
        params: dict[str, Any] = {"brief_id": plan.brief_id, "ts": plan.generated_at, "model": plan.model}
        messages = {m.message_id: m for m in plan.messages}
        keys = [*messages, *(k for k in plan.reports if k not in messages)]
        if keys:
            values = []
            for i, key in enumerate(keys):
                values.append(f"(:m{i}, :c{i}, :s{i}, :p{i}, :r{i})")
                m, report = messages.get(key), plan.reports.get(key)
                params.update({
                    f"m{i}": key, f"c{i}": m.channel if m else None, f"s{i}": m.stage_key if m else None,
                    f"p{i}": m.model_dump_json() if m else None, f"r{i}": report.model_dump_json() if report else None,
                })
            self.query(
                f"""MERGE INTO {FQ}.comm_plans t
                USING (SELECT :brief_id AS brief_id, v.*, :ts AS generated_at, :model AS model
                       FROM VALUES {", ".join(values)} AS v(message_id, channel, stage_key, payload, report)) s
                ON t.brief_id = s.brief_id AND t.message_id = s.message_id
                WHEN MATCHED THEN UPDATE SET *
                WHEN NOT MATCHED THEN INSERT *
                WHEN NOT MATCHED BY SOURCE AND t.brief_id = :brief_id THEN DELETE""",
                params,
            )
        else:
            self.query(f"DELETE FROM {FQ}.comm_plans WHERE brief_id = :brief_id", {"brief_id": plan.brief_id})
        self._sync_creatives(plan.brief_id, plan.creatives)

    def _sync_creatives(self, brief_id: str, creatives: list[Creative]) -> None:
        if not creatives:
            self.query(f"DELETE FROM {FQ}.creatives WHERE brief_id = :b", {"b": brief_id})
            return
        params: dict[str, Any] = {"b": brief_id, "ts": now_utc()}
        values = []
        for i, c in enumerate(creatives):
            values.append(f"(:id{i}, :msg{i}, :p{i}, :bg{i})")
            params.update({f"id{i}": c.creative_id, f"msg{i}": c.message_id, f"p{i}": c.model_dump_json(),
                           f"bg{i}": c.background_path})
        self.query(
            f"""MERGE INTO {FQ}.creatives t
            USING (SELECT v.creative_id, :b AS brief_id, v.message_id, v.payload, v.background_path, :ts AS updated_at
                   FROM VALUES {", ".join(values)} AS v(creative_id, message_id, payload, background_path)) s
            ON t.creative_id = s.creative_id
            WHEN MATCHED THEN UPDATE SET brief_id = s.brief_id, message_id = s.message_id, payload = s.payload,
              background_path = s.background_path, updated_at = s.updated_at
            WHEN NOT MATCHED THEN INSERT (creative_id, brief_id, message_id, payload, background_path, rendered_paths, updated_at)
              VALUES (s.creative_id, s.brief_id, s.message_id, s.payload, s.background_path, '{{}}', s.updated_at)
            WHEN NOT MATCHED BY SOURCE AND t.brief_id = :b THEN DELETE""",
            params,
        )

    def load_plan(self, brief_id: str) -> CommPlan | None:
        rows = self.query(
            f"SELECT message_id, payload, report, generated_at, model FROM {FQ}.comm_plans WHERE brief_id = :b",
            {"b": brief_id},
        )
        if not rows:
            return None
        messages = [MessageCopy.model_validate_json(r["payload"]) for r in rows if r["payload"]]
        reports = {r["message_id"]: ValidationReport.model_validate_json(r["report"]) for r in rows if r["report"]}
        latest = max(rows, key=lambda r: r["generated_at"] or "")
        creatives = [
            Creative.model_validate_json(r["payload"])
            for r in self.query(f"SELECT payload FROM {FQ}.creatives WHERE brief_id = :b", {"b": brief_id})
        ]
        return CommPlan(
            brief_id=brief_id,
            messages=sorted(messages, key=message_sort_key),
            reports=reports,
            creatives=sorted(creatives, key=lambda c: (c.message_id, c.audience_variant, c.variant)),
            model=latest["model"] or "",
            generated_at=datetime.fromisoformat(latest["generated_at"].replace("Z", "+00:00")),
        )

    def upsert_creative(self, creative: Creative) -> None:
        self._sync_one_creative(creative)

    def _sync_one_creative(self, c: Creative) -> None:
        self.query(
            f"""MERGE INTO {FQ}.creatives t
            USING (SELECT :id AS creative_id, :b AS brief_id, :msg AS message_id, :p AS payload, :bg AS background_path,
                          :ts AS updated_at) s
            ON t.creative_id = s.creative_id
            WHEN MATCHED THEN UPDATE SET payload = s.payload, background_path = s.background_path,
              updated_at = s.updated_at
            WHEN NOT MATCHED THEN INSERT (creative_id, brief_id, message_id, payload, background_path, rendered_paths, updated_at)
              VALUES (s.creative_id, s.brief_id, s.message_id, s.payload, s.background_path, '{{}}', s.updated_at)""",
            {"id": c.creative_id, "b": c.brief_id, "msg": c.message_id, "p": c.model_dump_json(),
             "bg": c.background_path, "ts": now_utc()},
        )

    def get_creative(self, creative_id: str) -> Creative | None:
        rows = self.query(f"SELECT payload FROM {FQ}.creatives WHERE creative_id = :id", {"id": creative_id})
        return Creative.model_validate_json(rows[0]["payload"]) if rows else None

    def set_rendered_path(self, creative: Creative, language: str, path: str) -> None:
        """One MERGE that upserts the creative and sets rendered_paths[language] inside the statement, so callers
        rendering other languages of the same creative at once never drop each other's key."""
        self.query(
            f"""MERGE INTO {FQ}.creatives t
            USING (SELECT :id AS creative_id, :b AS brief_id, :msg AS message_id, :p AS payload, :bg AS background_path,
                          :ts AS updated_at) s
            ON t.creative_id = s.creative_id
            WHEN MATCHED THEN UPDATE SET payload = s.payload, background_path = s.background_path,
              updated_at = s.updated_at,
              rendered_paths = to_json(map_concat(
                map_filter(from_json(coalesce(nullif(t.rendered_paths, ''), '{{}}'), 'map<string,string>'),
                           (k, v) -> k != :lang),
                map(:lang, :path)))
            WHEN NOT MATCHED THEN INSERT (creative_id, brief_id, message_id, payload, background_path, rendered_paths, updated_at)
              VALUES (s.creative_id, s.brief_id, s.message_id, s.payload, s.background_path, to_json(map(:lang, :path)),
                      s.updated_at)""",
            {"id": creative.creative_id, "b": creative.brief_id, "msg": creative.message_id,
             "p": creative.model_dump_json(), "bg": creative.background_path, "lang": language, "path": path,
             "ts": now_utc()},
        )

    def log_run(self, run_id: str, kind: str, brief_id: str | None, status: str, started_at: datetime,
                finished_at: datetime | None, detail: dict[str, Any]) -> None:
        self.query(
            f"""MERGE INTO {FQ}.generation_log t
            USING (SELECT :id AS run_id, :kind AS kind, :b AS brief_id, :st AS status, :sa AS started_at,
                          CAST(:fa AS TIMESTAMP) AS finished_at, :d AS detail) s
            ON t.run_id = s.run_id
            WHEN MATCHED THEN UPDATE SET status = s.status, finished_at = s.finished_at, detail = s.detail
            WHEN NOT MATCHED THEN INSERT *""",
            {"id": run_id, "kind": kind, "b": brief_id, "st": status, "sa": started_at,
             "fa": _ts(finished_at) if finished_at else None, "d": json.dumps(detail, default=str)},
        )

    def list_runs(self, brief_id: str | None, limit: int) -> list[RunRow]:
        rows = self.query(
            f"""SELECT run_id, kind, brief_id, status, started_at, finished_at, detail FROM {FQ}.generation_log
            WHERE :b IS NULL OR brief_id = :b ORDER BY started_at DESC LIMIT {int(limit)}""",
            {"b": brief_id},
        )
        return [RunRow(run_id=r["run_id"], kind=r["kind"], brief_id=r["brief_id"], status=r["status"],
                       started_at=_parse_ts(r["started_at"]), finished_at=_parse_ts(r["finished_at"]),
                       detail=json.loads(r["detail"] or "{}")) for r in rows]

    def write_file(self, path: str, data: bytes) -> None:
        self.w.files.upload(path, io.BytesIO(data), overwrite=True)

    def read_file(self, path: str) -> bytes:
        return self.w.files.download(path).contents.read()

    def list_files(self, directory: str) -> list[str]:
        from databricks.sdk.errors import NotFound

        out: list[str] = []
        try:
            entries = list(self.w.files.list_directory_contents(directory))
        except NotFound:
            return []
        for entry in entries:
            if entry.is_directory:
                out.extend(self.list_files(entry.path))
            else:
                out.append(entry.path)
        return sorted(out)


class LocalStore:
    """JSON-on-disk twin of DeltaStore. Volume paths map to files under `<root>/volume/`."""

    def __init__(self, root: str | Path | None = None):
        self.root = Path(root or os.getenv("STORAGE_DIR", ".local_storage"))
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _read(self, name: str, default: Any) -> Any:
        f = self.root / name
        return json.loads(f.read_text()) if f.exists() else default

    def _write(self, name: str, value: Any) -> None:
        f = self.root / name
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(value, default=str, ensure_ascii=False))
        tmp.replace(f)

    def query(self, statement: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        raise StorageError("SQL is unavailable with STORAGE=local")

    def list_briefs(self) -> list[CampaignBrief]:
        briefs = self._read("briefs.json", {})
        return [CampaignBrief.model_validate(briefs[k]) for k in sorted(briefs)]

    def get_brief(self, brief_id: str) -> CampaignBrief | None:
        b = self._read("briefs.json", {}).get(brief_id)
        return CampaignBrief.model_validate(b) if b else None

    def upsert_brief(self, brief: CampaignBrief) -> None:
        with self._lock:
            briefs = self._read("briefs.json", {})
            briefs[brief.brief_id] = brief.model_dump(mode="json")
            self._write("briefs.json", briefs)

    def save_plan(self, plan: CommPlan) -> None:
        with self._lock:
            plans = self._read("plans.json", {})
            plans[plan.brief_id] = plan.model_dump(mode="json")
            self._write("plans.json", plans)

    def load_plan(self, brief_id: str) -> CommPlan | None:
        p = self._read("plans.json", {}).get(brief_id)
        return CommPlan.model_validate(p) if p else None

    def upsert_creative(self, creative: Creative) -> None:
        with self._lock:
            plans = self._read("plans.json", {})
            plan = plans.get(creative.brief_id)
            if plan is None:
                return
            plan["creatives"] = [
                creative.model_dump(mode="json") if c["creative_id"] == creative.creative_id else c
                for c in plan["creatives"]
            ]
            if creative.creative_id not in {c["creative_id"] for c in plan["creatives"]}:
                plan["creatives"].append(creative.model_dump(mode="json"))
            self._write("plans.json", plans)

    def get_creative(self, creative_id: str) -> Creative | None:
        for plan in self._read("plans.json", {}).values():
            for c in plan["creatives"]:
                if c["creative_id"] == creative_id:
                    return Creative.model_validate(c)
        return None

    def set_rendered_path(self, creative: Creative, language: str, path: str) -> None:
        self.upsert_creative(creative)
        with self._lock:
            rendered = self._read("rendered.json", {})
            rendered.setdefault(creative.creative_id, {})[language] = path
            self._write("rendered.json", rendered)

    def log_run(self, run_id: str, kind: str, brief_id: str | None, status: str, started_at: datetime,
                finished_at: datetime | None, detail: dict[str, Any]) -> None:
        with self._lock:
            log = self._read("generation_log.json", {})
            log[run_id] = {"kind": kind, "brief_id": brief_id, "status": status, "started_at": started_at,
                           "finished_at": finished_at, "detail": detail}
            self._write("generation_log.json", log)

    def list_runs(self, brief_id: str | None, limit: int) -> list[RunRow]:
        rows = [RunRow(run_id=run_id, kind=r["kind"], brief_id=r["brief_id"], status=r["status"],
                       started_at=_parse_ts(r["started_at"]), finished_at=_parse_ts(r["finished_at"]),
                       detail=r["detail"] or {})
                for run_id, r in self._read("generation_log.json", {}).items()
                if brief_id is None or r["brief_id"] == brief_id]
        return sorted(rows, key=lambda r: r.started_at, reverse=True)[:limit]

    def _local(self, path: str) -> Path:
        if not is_volume_path(path):
            raise StorageError(f"not a volume path: {path}")
        return self.root / "volume" / path[len(VOLUME_ROOT) + 1:]

    def write_file(self, path: str, data: bytes) -> None:
        f = self._local(path)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)

    def read_file(self, path: str) -> bytes:
        f = self._local(path)
        if not f.exists():
            raise FileNotFoundError(path)
        return f.read_bytes()

    def list_files(self, directory: str) -> list[str]:
        base = self._local(directory.rstrip("/") + "/x").parent
        if not base.exists():
            return []
        return sorted(volume_path(str(p.relative_to(self.root / "volume"))) for p in base.rglob("*") if p.is_file())


    def rendered_map(self, brief_id: str) -> dict[str, dict[str, str]]:
        """creative_id -> {language: volume path}. rendered.json is not keyed by brief, so every creative comes back."""
        return self._read("rendered.json", {})


@functools.lru_cache(maxsize=1)
def get_store():
    """STORAGE=delta (default): Delta tables through the warehouse. STORAGE=lakebase: records in Lakebase Postgres,
    warehouse SQL and volume files still through DeltaStore (LocalStore when the SQLite stand-in is on).
    STORAGE=local: JSON files."""
    mode = os.getenv("STORAGE", "delta").lower()
    if mode == "local":
        return LocalStore()
    if mode == "lakebase":
        from . import lakebase
        from .lakebase_store import LakebaseStore

        return LakebaseStore(files=LocalStore() if lakebase.uses_sqlite() else DeltaStore())
    return DeltaStore()
