"""Briefs, comm plans, creatives and the generation log on Lakebase Postgres, behind the DeltaStore interface.

Selected with STORAGE=lakebase. Records live in the Lakebase schema (campaign_core.lakebase, tables from
campaign_core.migrations); warehouse SQL (`query`, the NBO and offer reads) and volume files go to `files`, a
DeltaStore in the app and a LocalStore in tests.

Every edit is one transaction that writes only the rows whose content changed, each guarded by
`UPDATE ... WHERE row_version = :v`. A writer that read a row before someone else changed it gets StaleWrite (409)
instead of overwriting, and two writers editing different messages of one plan both land. The versions travel on the
models as private attributes (`CampaignBrief._row_version`, `Creative._row_version`, `CommPlan._row_versions`), so
callers keep the same interface. A saved brief or creative object keeps the version it was read at, so saving it a
second time is refused until it is read again; a saved plan object takes the new versions, because the app keeps it as
the base for the next edit. The one row written last-writer-wins is the plan-level report `PLAN`: it is derived
from the whole plan and recomputed on every edit, so versioning it would make every pair of edits conflict.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from . import lakebase
from .lakebase import J
from .models import CampaignBrief, CommPlan, Creative, MessageCopy, Usage, ValidationReport
from .storage import RunRow, StaleWrite, _parse_ts, now_utc

DERIVED_KEYS = frozenset({"m:PLAN"})


def content_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _plain(value: Any) -> Any:
    """JSON-safe copy (datetimes as strings), since jsonb parameters are serialized without a default."""
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


def _usage(plan: CommPlan) -> J | None:
    return J(plan.usage.model_dump(mode="json")) if plan.usage else None


def _dt(value: Any) -> datetime | None:
    return value if isinstance(value, datetime) or value is None else _parse_ts(value)


@dataclass(frozen=True)
class _Row:
    """One comm_plans or creatives row a plan wants stored, with the hash its version is checked against."""

    key: str
    values: dict[str, Any]
    hash: str
    position: int = 0


def _message_row(brief_id: str, key: str, message: MessageCopy | None, report: ValidationReport | None) -> _Row:
    payload = message.model_dump(mode="json") if message else None
    report_json = report.model_dump(mode="json") if report else None
    return _Row(f"m:{key}", {"brief_id": brief_id, "message_id": key, "channel": message.channel if message else None,
                             "stage_key": message.stage_key if message else None, "payload": payload,
                             "report": report_json},
                content_hash({"payload": payload, "report": report_json}))


def _creative_row(creative: Creative) -> _Row:
    payload = creative.model_dump(mode="json")
    return _Row(f"c:{creative.creative_id}", {"creative_id": creative.creative_id, "brief_id": creative.brief_id,
                                              "message_id": creative.message_id, "payload": payload,
                                              "background_path": creative.background_path},
                content_hash(payload))


def plan_rows(plan: CommPlan) -> dict[str, _Row]:
    """Rows keyed m:<message or report key> and c:<creative_id>. `position` keeps the plan's order on reload; it is
    not part of the hash, so an edit never rewrites a row only because a sibling moved."""
    messages = {m.message_id: m for m in plan.messages}
    keys = [*messages, *(k for k in plan.reports if k not in messages)]
    rows = [replace(_message_row(plan.brief_id, k, messages.get(k), plan.reports.get(k)), position=i)
            for i, k in enumerate(keys)]
    rows += [replace(_creative_row(c), position=i) for i, c in enumerate(plan.creatives)]
    return {r.key: r for r in rows}


class LakebaseStore:
    def __init__(self, files):
        self.files = files

    @property
    def db(self):
        return lakebase.backend()

    # ---- delegated to the warehouse / volume store ------------------------------------------------------------

    def query(self, statement: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        return self.files.query(statement, params)

    @property
    def w(self):
        return self.files.w

    def write_file(self, path: str, data: bytes) -> None:
        self.files.write_file(path, data)

    def read_file(self, path: str) -> bytes:
        return self.files.read_file(path)

    def list_files(self, directory: str) -> list[str]:
        return self.files.list_files(directory)

    # ---- briefs -----------------------------------------------------------------------------------------------

    def _brief(self, row: dict[str, Any]) -> CampaignBrief:
        brief = CampaignBrief.model_validate(self.db.load_json(row["payload"]))
        brief._row_version = row["row_version"]
        return brief

    def list_briefs(self) -> list[CampaignBrief]:
        return [self._brief(r) for r in self.db.run("SELECT payload, row_version FROM campaign_briefs ORDER BY brief_id")]

    def get_brief(self, brief_id: str) -> CampaignBrief | None:
        rows = self.db.run("SELECT payload, row_version FROM campaign_briefs WHERE brief_id = %s", (brief_id,))
        return self._brief(rows[0]) if rows else None

    def upsert_brief(self, brief: CampaignBrief) -> None:
        """A brief read from this store is saved only if its row is unchanged since; a new one is inserted or
        overwrites (seeding, catalog import, a brief posted without a version)."""
        payload, ts = J(brief.model_dump(mode="json")), now_utc()
        if brief._row_version is None:
            rows = self.db.run(
                """INSERT INTO campaign_briefs (brief_id, payload, status, row_version, updated_at)
                   VALUES (%s, %s, %s, 1, %s)
                   ON CONFLICT (brief_id) DO UPDATE SET payload = excluded.payload, status = excluded.status,
                     row_version = campaign_briefs.row_version + 1, updated_at = excluded.updated_at
                   RETURNING row_version""", (brief.brief_id, payload, brief.status, ts))
        else:
            rows = self.db.run(
                """UPDATE campaign_briefs SET payload = %s, status = %s, row_version = row_version + 1, updated_at = %s
                   WHERE brief_id = %s AND row_version = %s RETURNING row_version""",
                (payload, brief.status, ts, brief.brief_id, brief._row_version))
            if not rows:
                raise StaleWrite(f"brief {brief.brief_id} changed after version {brief._row_version} was read; reload it")

    # ---- plans ------------------------------------------------------------------------------------------------

    def save_plan(self, plan: CommPlan) -> None:
        desired = plan_rows(plan)
        with self.db.transaction() as tx:
            if plan._row_versions:
                versions = self._save_changes(tx, plan, desired)
            else:
                versions = self._replace(tx, plan, desired)
        plan._row_versions = versions

    def _replace(self, tx, plan: CommPlan, desired: dict[str, _Row]) -> dict[str, tuple[int, str]]:
        """A plan with no read versions (a fresh generation) replaces whatever is stored for the brief."""
        keep_messages = [r.values["message_id"] for k, r in desired.items() if k.startswith("m:")]
        keep_creatives = [r.values["creative_id"] for k, r in desired.items() if k.startswith("c:")]
        for table, column, keep in (("comm_plans", "message_id", keep_messages), ("creatives", "creative_id", keep_creatives)):
            stored = [r[column] for r in tx.run(f"SELECT {column} FROM {table} WHERE brief_id = %s", (plan.brief_id,))]
            for gone in set(stored) - set(keep):
                tx.run(f"DELETE FROM {table} WHERE brief_id = %s AND {column} = %s", (plan.brief_id, gone))
        return {key: (self._upsert(tx, plan, row), row.hash) for key, row in desired.items()}

    def _save_changes(self, tx, plan: CommPlan, desired: dict[str, _Row]) -> dict[str, tuple[int, str]]:
        known = plan._row_versions
        versions = dict(known)
        for key, row in desired.items():
            prev = known.get(key)
            if prev is not None and prev[1] == row.hash:
                continue
            if key in DERIVED_KEYS:
                versions[key] = (self._upsert(tx, plan, row), row.hash)
            elif prev is None:
                versions[key] = (self._insert(tx, plan, row), row.hash)
            else:
                versions[key] = (self._update(tx, plan, row, prev[0]), row.hash)
        for key in set(known) - set(desired):
            self._delete(tx, plan.brief_id, key, known[key][0])
            versions.pop(key)
        return versions

    @staticmethod
    def _message_params(plan: CommPlan, row: _Row) -> tuple:
        v = row.values
        return (v["brief_id"], v["message_id"], v["channel"], v["stage_key"],
                None if v["payload"] is None else J(v["payload"]), None if v["report"] is None else J(v["report"]),
                row.position, plan.generated_at, plan.model, _usage(plan), now_utc())

    @staticmethod
    def _creative_params(row: _Row) -> tuple:
        v = row.values
        return (v["creative_id"], v["brief_id"], v["message_id"], J(v["payload"]), v["background_path"], J({}),
                row.position, now_utc())

    MESSAGE_INSERT = """INSERT INTO comm_plans (brief_id, message_id, channel, stage_key, payload, report, position,
                          generated_at, model, usage, row_version, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s)"""
    CREATIVE_INSERT = """INSERT INTO creatives (creative_id, brief_id, message_id, payload, background_path, rendered_paths,
                           position, row_version, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, 1, %s)"""

    def _upsert(self, tx, plan: CommPlan, row: _Row) -> int:
        if row.key.startswith("m:"):
            sql = self.MESSAGE_INSERT + """ ON CONFLICT (brief_id, message_id) DO UPDATE SET channel = excluded.channel,
                stage_key = excluded.stage_key, payload = excluded.payload, report = excluded.report,
                position = excluded.position, generated_at = excluded.generated_at, model = excluded.model,
                usage = excluded.usage,
                row_version = comm_plans.row_version + 1, updated_at = excluded.updated_at RETURNING row_version"""
            return tx.run(sql, self._message_params(plan, row))[0]["row_version"]
        return self._upsert_creative(tx, row)

    def _upsert_creative(self, tx, row: _Row) -> int:
        sql = self.CREATIVE_INSERT + """ ON CONFLICT (creative_id) DO UPDATE SET brief_id = excluded.brief_id,
            message_id = excluded.message_id, payload = excluded.payload, background_path = excluded.background_path,
            position = excluded.position, row_version = creatives.row_version + 1, updated_at = excluded.updated_at RETURNING row_version"""
        return tx.run(sql, self._creative_params(row))[0]["row_version"]

    def _insert(self, tx, plan: CommPlan, row: _Row) -> int:
        if row.key.startswith("m:"):
            rows = tx.run(self.MESSAGE_INSERT + " ON CONFLICT DO NOTHING RETURNING row_version",
                          self._message_params(plan, row))
        else:
            rows = tx.run(self.CREATIVE_INSERT + " ON CONFLICT DO NOTHING RETURNING row_version", self._creative_params(row))
        if not rows:
            raise StaleWrite(f"{row.key[2:]} in {plan.brief_id} was added by another save; reload the plan")
        return rows[0]["row_version"]

    def _update(self, tx, plan: CommPlan, row: _Row, version: int) -> int:
        v, ts = row.values, now_utc()
        if row.key.startswith("m:"):
            rows = tx.run(
                """UPDATE comm_plans SET channel = %s, stage_key = %s, payload = %s, report = %s, position = %s,
                     generated_at = %s, model = %s, usage = %s, row_version = row_version + 1, updated_at = %s
                   WHERE brief_id = %s AND message_id = %s AND row_version = %s RETURNING row_version""",
                (v["channel"], v["stage_key"], None if v["payload"] is None else J(v["payload"]),
                 None if v["report"] is None else J(v["report"]), row.position, plan.generated_at, plan.model,
                 _usage(plan), ts, v["brief_id"], v["message_id"], version))
        else:
            rows = tx.run(
                """UPDATE creatives SET payload = %s, background_path = %s, position = %s, row_version = row_version + 1,
                     updated_at = %s WHERE creative_id = %s AND row_version = %s RETURNING row_version""",
                (J(v["payload"]), v["background_path"], row.position, ts, v["creative_id"], version))
        if not rows:
            raise StaleWrite(f"{row.key[2:]} in {plan.brief_id} changed after version {version} was read; reload the plan")
        return rows[0]["row_version"]

    def _delete(self, tx, brief_id: str, key: str, version: int) -> None:
        if key.startswith("m:"):
            rows = tx.run("DELETE FROM comm_plans WHERE brief_id = %s AND message_id = %s AND row_version = %s "
                          "RETURNING message_id", (brief_id, key[2:], version))
        else:
            rows = tx.run("DELETE FROM creatives WHERE creative_id = %s AND row_version = %s RETURNING creative_id",
                          (key[2:], version))
        if not rows:
            raise StaleWrite(f"{key[2:]} in {brief_id} changed after version {version} was read; reload the plan")

    def load_plan(self, brief_id: str) -> CommPlan | None:
        db = self.db
        rows = db.run("""SELECT message_id, payload, report, generated_at, model, usage, row_version FROM comm_plans
                         WHERE brief_id = %s ORDER BY position, message_id""", (brief_id,))
        if not rows:
            return None
        messages, reports, versions = [], {}, {}
        for r in rows:
            message = MessageCopy.model_validate(db.load_json(r["payload"])) if r["payload"] is not None else None
            report = ValidationReport.model_validate(db.load_json(r["report"])) if r["report"] is not None else None
            if message:
                messages.append(message)
            if report:
                reports[r["message_id"]] = report
            row = _message_row(brief_id, r["message_id"], message, report)
            versions[row.key] = (r["row_version"], row.hash)
        creatives = []
        for r in db.run("SELECT payload, row_version FROM creatives WHERE brief_id = %s ORDER BY position, creative_id",
                        (brief_id,)):
            creative = Creative.model_validate(db.load_json(r["payload"]))
            creative._row_version = r["row_version"]
            creatives.append(creative)
            row = _creative_row(creative)
            versions[row.key] = (r["row_version"], row.hash)
        latest = max(rows, key=lambda r: _dt(r["generated_at"]))
        usage = db.load_json(latest["usage"])
        plan = CommPlan(brief_id=brief_id, messages=messages, reports=reports, creatives=creatives,
                        model=latest["model"] or "", generated_at=_dt(latest["generated_at"]),
                        usage=Usage.model_validate(usage) if usage else None)
        plan._row_versions = versions
        return plan

    # ---- creatives --------------------------------------------------------------------------------------------

    def get_creative(self, creative_id: str) -> Creative | None:
        rows = self.db.run("SELECT payload, row_version FROM creatives WHERE creative_id = %s", (creative_id,))
        if not rows:
            return None
        creative = Creative.model_validate(self.db.load_json(rows[0]["payload"]))
        creative._row_version = rows[0]["row_version"]
        return creative

    # A creative saved outside a plan edit lands after the brief's other creatives.
    APPEND_CREATIVE = """INSERT INTO creatives (creative_id, brief_id, message_id, payload, background_path, rendered_paths,
                           position, row_version, updated_at)
                         SELECT %s, %s, %s, %s, %s, %s, COALESCE(MAX(position), -1) + 1, 1, %s FROM creatives
                         WHERE brief_id = %s"""

    def upsert_creative(self, creative: Creative) -> None:
        payload, ts = J(creative.model_dump(mode="json")), now_utc()
        if creative._row_version is None:
            self.db.run(self.APPEND_CREATIVE + """ ON CONFLICT (creative_id) DO UPDATE SET payload = excluded.payload,
                          background_path = excluded.background_path, row_version = creatives.row_version + 1,
                          updated_at = excluded.updated_at""",
                        (creative.creative_id, creative.brief_id, creative.message_id, payload,
                         creative.background_path, J({}), ts, creative.brief_id))
            return
        rows = self.db.run(
            """UPDATE creatives SET payload = %s, background_path = %s, row_version = row_version + 1, updated_at = %s
               WHERE creative_id = %s AND row_version = %s RETURNING row_version""",
            (payload, creative.background_path, ts, creative.creative_id, creative._row_version))
        if not rows:
            raise StaleWrite(f"creative {creative.creative_id} changed after version {creative._row_version} was read")

    def set_rendered_path(self, creative: Creative, language: str, path: str) -> None:
        """Sets rendered_paths[language] inside one statement, so renders of other languages never drop each other's
        key. It inserts the creative when missing and never touches its payload or row_version: a render is not an
        edit, and bumping the version would fail the next edit of a plan that read it."""
        db = self.db
        merge = ("creatives.rendered_paths || jsonb_build_object(CAST(%s AS TEXT), CAST(%s AS TEXT))"
                 if db.dialect == "postgres" else "json_set(creatives.rendered_paths, '$.\"' || %s || '\"', %s)")
        db.run(self.APPEND_CREATIVE + f" ON CONFLICT (creative_id) DO UPDATE SET rendered_paths = {merge}",
               (creative.creative_id, creative.brief_id, creative.message_id, J(creative.model_dump(mode="json")),
                creative.background_path, J({language: path}), now_utc(), creative.brief_id, language, path))

    def rendered_map(self, brief_id: str) -> dict[str, dict[str, str]]:
        """creative_id -> {language: volume path} for one brief."""
        rows = self.db.run("SELECT creative_id, rendered_paths FROM creatives WHERE brief_id = %s", (brief_id,))
        return {r["creative_id"]: self.db.load_json(r["rendered_paths"]) or {} for r in rows}

    # ---- generation log ---------------------------------------------------------------------------------------

    def log_run(self, run_id: str, kind: str, brief_id: str | None, status: str, started_at: datetime,
                finished_at: datetime | None, detail: dict[str, Any]) -> None:
        self.db.run("""INSERT INTO generation_log (run_id, kind, brief_id, status, started_at, finished_at, detail)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (run_id) DO UPDATE SET status = excluded.status, finished_at = excluded.finished_at,
                         detail = excluded.detail""",
                    (run_id, kind, brief_id, status, started_at, finished_at, J(_plain(detail))))

    def list_runs(self, brief_id: str | None, limit: int) -> list[RunRow]:
        db = self.db
        rows = db.run("""SELECT run_id, kind, brief_id, status, started_at, finished_at, detail FROM generation_log
                         WHERE CAST(%s AS TEXT) IS NULL OR brief_id = %s ORDER BY started_at DESC LIMIT %s""",
                      (brief_id, brief_id, int(limit)))
        return [RunRow(run_id=r["run_id"], kind=r["kind"], brief_id=r["brief_id"], status=r["status"],
                       started_at=_dt(r["started_at"]), finished_at=_dt(r["finished_at"]),
                       detail=db.load_json(r["detail"]) or {}) for r in rows]
