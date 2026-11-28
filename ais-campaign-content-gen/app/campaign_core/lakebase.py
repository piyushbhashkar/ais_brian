"""Operational store for the review workflow and app config, on Lakebase Postgres.

Tables (schema $LAKEBASE_SCHEMA, default `campaign_studio`; the prod app sets `campaign_studio_prod`): comments, status_events, asset_versions,
guardrails_config (one jsonb row), style_kits, campaign_results, plus the brief store (campaign_core.lakebase_store) and
the template domain (campaign_core.domain_store). campaign_core.migrations owns the DDL. The deployed app connects as its service principal: the `postgres` app resource
injects PGHOST/PGDATABASE/PGUSER, and the password is a 1-hour OAuth token from
`w.postgres.generate_database_credential`, minted per new pool connection and cached until 5 minutes before expiry.
STORAGE=local, or LAKEBASE_SQLITE_PATH set, swaps in a SQLite file with the same tables, for tests and offline dev.

Offer lookups read LAKEBASE_OFFERS_TABLE (default `offers.gold_campaign_offers`), a Lakebase synced table of the UC gold table
(scripts/setup_lakebase.py creates it once that table exists; until then lookups return None).
"""
from __future__ import annotations

import atexit
import contextlib
import functools
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import migrations

PROJECT = os.getenv("LAKEBASE_PROJECT", "ais-campaign-studio-db")
BRANCH = os.getenv("LAKEBASE_BRANCH", f"projects/{PROJECT}/branches/production")
APP_SCHEMA = os.getenv("LAKEBASE_SCHEMA", "campaign_studio")
OFFERS_TABLE = os.getenv("LAKEBASE_OFFERS_TABLE", "offers.gold_campaign_offers")
TOKEN_REFRESH_MARGIN_S = 300

class LakebaseError(RuntimeError):
    pass


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
    return str(value)


class _Postgres:
    """psycopg3 pool against the Lakebase endpoint. Each new connection gets a current OAuth token.

    With `dsn` (LAKEBASE_DSN) it connects to that plain Postgres instead, for integration tests on a local server."""

    dialect = "postgres"

    def __init__(self, dsn: str | None = None, schema: str = APP_SCHEMA):
        self.schema = schema
        self._token: tuple[str, float] | None = None
        self._lock = threading.Lock()
        if dsn:
            from psycopg_pool import ConnectionPool

            self.w = None
            self._pool = ConnectionPool(conninfo=dsn, kwargs={"options": f"-c search_path={schema}"},
                                        min_size=1, max_size=8, open=True, timeout=30)
            atexit.register(self._pool.close)
            return
        from databricks.sdk import WorkspaceClient

        self.w = WorkspaceClient()
        self._endpoint = os.getenv("LAKEBASE_ENDPOINT") or self._primary_endpoint()
        self._pool = self._open_pool()

    def _primary_endpoint(self) -> str:
        for ep in self.w.postgres.list_endpoints(parent=BRANCH):
            if ep.status and str(ep.status.endpoint_type).endswith("READ_WRITE"):
                return ep.name
        raise LakebaseError(f"no read-write endpoint on {BRANCH}")

    def _user(self) -> str:
        return os.getenv("PGUSER") or self.w.current_user.me().user_name

    def token(self) -> str:
        with self._lock:
            if self._token is None or time.time() > self._token[1] - TOKEN_REFRESH_MARGIN_S:
                cred = self.w.postgres.generate_database_credential(endpoint=self._endpoint)
                expires = getattr(cred.expire_time, "seconds", None) or time.time() + 3600
                self._token = (cred.token, expires)
            return self._token[0]

    def _open_pool(self):
        import psycopg
        from psycopg_pool import ConnectionPool

        backend = self

        class TokenConnection(psycopg.Connection):
            @classmethod
            def connect(cls, conninfo: str = "", **kwargs):
                kwargs["password"] = backend.token()
                return super().connect(conninfo, **kwargs)

        host = os.getenv("PGHOST")
        if not host:
            host = self.w.postgres.get_endpoint(name=self._endpoint).status.hosts.host
        kwargs = {
            "host": host,
            "port": int(os.getenv("PGPORT", "5432")),
            "dbname": os.getenv("PGDATABASE", "databricks_postgres"),
            "user": self._user(),
            "sslmode": os.getenv("PGSSLMODE", "require"),
            "options": f"-c search_path={self.schema}",
            "connect_timeout": 15,
        }
        hostaddr = os.getenv("PGHOSTADDR")
        if hostaddr:
            kwargs["hostaddr"] = hostaddr
        pool = ConnectionPool(kwargs=kwargs, connection_class=TokenConnection, min_size=1, max_size=4,
                              max_lifetime=45 * 60, max_idle=10 * 60, check=ConnectionPool.check_connection,
                              open=True, timeout=30)
        atexit.register(pool.close)
        return pool

    def init_schema(self) -> None:
        migrations.apply(self)

    @contextlib.contextmanager
    def transaction(self) -> Iterator["_PgTx"]:
        """One Postgres transaction: committed when the block exits, rolled back when it raises."""
        with self._pool.connection() as conn, conn.transaction():
            yield _PgTx(conn)

    def run(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._pool.connection() as conn:
            return _PgTx(conn).run(sql, params)

    def is_conflict(self, exc: Exception) -> bool:
        return getattr(exc, "sqlstate", None) == "23505"

    def load_json(self, value: Any) -> Any:
        return value


class _Sqlite:
    dialect = "sqlite"

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")

    def init_schema(self) -> None:
        migrations.apply(self)

    @contextlib.contextmanager
    def transaction(self) -> Iterator["_Sqlite"]:
        """BEGIN IMMEDIATE takes the write lock up front, the same isolation a Postgres row lock gives one writer."""
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def run(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        args = [json.dumps(p.value, ensure_ascii=False) if isinstance(p, J)
                else _iso(p) if isinstance(p, datetime) else p for p in params]
        with self._lock:
            cur = self._conn.execute(re.sub(r"%s", "?", sql), args)
            return [dict(r) for r in cur.fetchall()] if cur.description else []

    def is_conflict(self, exc: Exception) -> bool:
        return isinstance(exc, sqlite3.IntegrityError)

    def load_json(self, value: Any) -> Any:
        return json.loads(value) if isinstance(value, str) else value


class _PgTx:
    """Statements on one pooled connection, inside whatever transaction the caller opened."""

    def __init__(self, conn):
        self.conn = conn

    def run(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb

        args = [Jsonb(p.value) if isinstance(p, J) else p for p in params]
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, args)
            return list(cur.fetchall()) if cur.description else []


class J:
    """Marks a parameter bound for a jsonb column."""

    def __init__(self, value: Any):
        self.value = value


_backend_lock = threading.RLock()


def uses_sqlite() -> bool:
    return os.getenv("STORAGE", "delta").lower() == "local" or bool(os.getenv("LAKEBASE_SQLITE_PATH"))


@functools.lru_cache(maxsize=1)
def _cached_backend():
    if uses_sqlite():
        root = Path(os.getenv("STORAGE_DIR", ".local_storage"))
        backend = _Sqlite(os.getenv("LAKEBASE_SQLITE_PATH", str(root / "lakebase.sqlite")))
    else:
        backend = _Postgres(dsn=os.getenv("LAKEBASE_DSN"))
    backend.init_schema()
    return backend


def backend():
    with _backend_lock:
        return _cached_backend()


def reset() -> None:
    """Drops the cached backend so the next call reconnects (tests switch STORAGE_DIR between cases)."""
    with _backend_lock:
        _cached_backend.cache_clear()


# ---- comments ---------------------------------------------------------------------------------------------------

def add_comment(brief_id: str, target: str, author: str, body: str) -> dict[str, Any]:
    b = backend()
    row = b.run("""INSERT INTO comments (brief_id, target, author, body, created_at) VALUES (%s, %s, %s, %s, %s)
                   RETURNING id, brief_id, target, author, body, created_at""",
                (brief_id, target, author, body, now_utc()))[0]
    return {**row, "created_at": _iso(row["created_at"])}


def list_comments(brief_id: str) -> list[dict[str, Any]]:
    rows = backend().run("""SELECT id, brief_id, target, author, body, created_at FROM comments
                            WHERE brief_id = %s ORDER BY created_at, id""", (brief_id,))
    return [{**r, "created_at": _iso(r["created_at"])} for r in rows]


# ---- status events ----------------------------------------------------------------------------------------------

def record_status(brief_id: str, from_status: str | None, to_status: str, reason: str | None,
                  actor: str) -> dict[str, Any]:
    row = backend().run("""INSERT INTO status_events (brief_id, from_status, to_status, reason, actor, created_at)
                           VALUES (%s, %s, %s, %s, %s, %s)
                           RETURNING id, brief_id, from_status, to_status, reason, actor, created_at""",
                        (brief_id, from_status, to_status, reason, actor, now_utc()))[0]
    return {**row, "created_at": _iso(row["created_at"])}


def list_status_events(brief_id: str) -> list[dict[str, Any]]:
    rows = backend().run("""SELECT id, brief_id, from_status, to_status, reason, actor, created_at FROM status_events
                            WHERE brief_id = %s ORDER BY created_at, id""", (brief_id,))
    return [{**r, "created_at": _iso(r["created_at"])} for r in rows]


# ---- asset versions ---------------------------------------------------------------------------------------------

def record_version(brief_id: str, item_id: str, payload: Any, actor: str) -> int:
    """Appends the next version of a message or creative and returns its number. `payload` is a dict or a pydantic
    model. Two writers racing for the same number hit the primary key; the loser retries with the next one."""
    if hasattr(payload, "model_dump"):
        payload = payload.model_dump(mode="json")
    b = backend()
    for _ in range(5):
        try:
            return b.run("""INSERT INTO asset_versions (brief_id, item_id, version, payload, actor, created_at)
                            SELECT %s, %s, COALESCE(MAX(version), 0) + 1, %s, %s, %s FROM asset_versions
                            WHERE brief_id = %s AND item_id = %s RETURNING version""",
                         (brief_id, item_id, J(payload), actor, now_utc(), brief_id, item_id))[0]["version"]
        except Exception as exc:
            if not b.is_conflict(exc):
                raise
    raise LakebaseError(f"could not allocate a version for {brief_id}/{item_id}")


def list_versions(brief_id: str, item_id: str | None = None) -> list[dict[str, Any]]:
    b = backend()
    rows = b.run("""SELECT brief_id, item_id, version, payload, actor, created_at FROM asset_versions
                    WHERE brief_id = %s AND (CAST(%s AS TEXT) IS NULL OR item_id = %s) ORDER BY created_at, item_id, version""",
                 (brief_id, item_id, item_id))
    return [{**r, "payload": b.load_json(r["payload"]), "created_at": _iso(r["created_at"])} for r in rows]


# ---- guardrails config ------------------------------------------------------------------------------------------

def default_guardrails() -> dict[str, Any]:
    """data/guardrails.json, the one source of defaults (shared with campaign_core.guardrails)."""
    from .guardrails import DEFAULTS_PATH

    return json.loads(Path(DEFAULTS_PATH).read_text(encoding="utf-8"))


def get_guardrails() -> dict[str, Any]:
    b = backend()
    rows = b.run("SELECT config FROM guardrails_config WHERE id = 1")
    return b.load_json(rows[0]["config"]) if rows else default_guardrails()


def put_guardrails(config: dict[str, Any], actor: str) -> dict[str, Any]:
    backend().run("""INSERT INTO guardrails_config (id, config, actor, updated_at) VALUES (1, %s, %s, %s)
                     ON CONFLICT (id) DO UPDATE SET config = excluded.config, actor = excluded.actor,
                       updated_at = excluded.updated_at""", (J(config), actor, now_utc()))
    return config


def seed_guardrails(actor: str = "setup") -> bool:
    """Writes data/guardrails.json as the config row when none exists, or when the row was last written by `actor`
    (a previous seed) and the file has changed since. A row a reviewer saved is never touched. True when it wrote."""
    rows = backend().run("""INSERT INTO guardrails_config (id, config, actor, updated_at) VALUES (1, %s, %s, %s)
                            ON CONFLICT (id) DO UPDATE SET config = excluded.config, updated_at = excluded.updated_at
                            WHERE guardrails_config.actor = excluded.actor AND guardrails_config.config <> excluded.config
                            RETURNING config""", (J(default_guardrails()), actor, now_utc()))
    return bool(rows)


# ---- style kits -------------------------------------------------------------------------------------------------

def create_style_kit(name: str, descriptors: dict[str, Any], image_paths: list[str]) -> dict[str, Any]:
    kit_id = f"kit-{uuid.uuid4().hex[:10]}"
    backend().run("""INSERT INTO style_kits (id, name, descriptors, image_paths, created_at) VALUES (%s, %s, %s, %s, %s)""",
                  (kit_id, name, J(descriptors), J(image_paths), now_utc()))
    return get_style_kit(kit_id)


def get_style_kit(kit_id: str) -> dict[str, Any] | None:
    kits = _kits("WHERE id = %s", (kit_id,))
    return kits[0] if kits else None


def list_style_kits() -> list[dict[str, Any]]:
    return _kits("", ())


def _kits(where: str, params: tuple) -> list[dict[str, Any]]:
    b = backend()
    rows = b.run(f"SELECT id, name, descriptors, image_paths, created_at FROM style_kits {where} ORDER BY created_at DESC",
                 params)
    return [{**r, "descriptors": b.load_json(r["descriptors"]), "image_paths": b.load_json(r["image_paths"]),
             "created_at": _iso(r["created_at"])} for r in rows]


# ---- campaign results -------------------------------------------------------------------------------------------

RESULT_COLUMNS = ("channel", "variant", "sends", "opens", "clicks", "conversions", "revenue_thb")


def add_results(brief_id: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    b = backend()
    out = []
    for r in rows:
        saved = b.run(f"""INSERT INTO campaign_results (brief_id, {", ".join(RESULT_COLUMNS)}, recorded_at)
                          VALUES (%s, {", ".join(["%s"] * len(RESULT_COLUMNS))}, %s)
                          RETURNING id, brief_id, {", ".join(RESULT_COLUMNS)}, recorded_at""",
                      (brief_id, *(r[c] for c in RESULT_COLUMNS), r.get("recorded_at") or now_utc()))[0]
        out.append({**saved, "recorded_at": _iso(saved["recorded_at"])})
    return out


def list_results(brief_id: str) -> list[dict[str, Any]]:
    rows = backend().run(f"""SELECT id, brief_id, {", ".join(RESULT_COLUMNS)}, recorded_at FROM campaign_results
                             WHERE brief_id = %s ORDER BY recorded_at, id""", (brief_id,))
    return [{**r, "recorded_at": _iso(r["recorded_at"])} for r in rows]


# ---- synced offer lookup ----------------------------------------------------------------------------------------

def lookup_offer(offer_code: str, segment_code: str) -> dict[str, Any] | None:
    """One gold offer row from the Lakebase synced table, or None when it is absent or not synced yet."""
    b = backend()
    if b.dialect != "postgres":
        return None
    try:
        rows = b.run(f"SELECT * FROM {OFFERS_TABLE} WHERE offer_code = %s AND segment_code = %s",
                     (offer_code, segment_code))
    except Exception as exc:
        if getattr(exc, "sqlstate", None) in ("42P01", "3F000", "42501"):
            return None
        raise
    return {k: _iso(v) if isinstance(v, datetime) else v for k, v in rows[0].items()} if rows else None
