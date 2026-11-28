"""Versioned, idempotent DDL for the Lakebase schema (Postgres in the app, SQLite in tests and offline dev).

Each migration is a version number, a name and a list of statements written with dialect placeholders
({serial}, {ts}, {json}). Every statement is `IF NOT EXISTS`, and `schema_migrations` records what ran, so applying
twice, or after a crash halfway through, converges to the same schema. On Postgres the whole apply runs in one
transaction under an advisory lock, so two app instances starting together never race on the same DDL.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

DIALECT_TYPES = {
    "postgres": {"serial": "BIGSERIAL PRIMARY KEY", "ts": "TIMESTAMPTZ", "json": "JSONB"},
    "sqlite": {"serial": "INTEGER PRIMARY KEY AUTOINCREMENT", "ts": "TEXT", "json": "TEXT"},
}


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]


REVIEW_TABLES = Migration(1, "review workflow tables", (
    """CREATE TABLE IF NOT EXISTS comments (
        id {serial}, brief_id TEXT NOT NULL, target TEXT NOT NULL, author TEXT NOT NULL, body TEXT NOT NULL,
        created_at {ts} NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS comments_brief ON comments (brief_id, created_at)",
    """CREATE TABLE IF NOT EXISTS status_events (
        id {serial}, brief_id TEXT NOT NULL, from_status TEXT, to_status TEXT NOT NULL, reason TEXT,
        actor TEXT NOT NULL, created_at {ts} NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS status_events_brief ON status_events (brief_id, created_at)",
    """CREATE TABLE IF NOT EXISTS asset_versions (
        brief_id TEXT NOT NULL, item_id TEXT NOT NULL, version INTEGER NOT NULL, payload {json} NOT NULL,
        actor TEXT NOT NULL, created_at {ts} NOT NULL, PRIMARY KEY (brief_id, item_id, version))""",
    """CREATE TABLE IF NOT EXISTS guardrails_config (
        id INTEGER PRIMARY KEY CHECK (id = 1), config {json} NOT NULL, actor TEXT NOT NULL, updated_at {ts} NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS style_kits (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, descriptors {json} NOT NULL, image_paths {json} NOT NULL,
        created_at {ts} NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS campaign_results (
        id {serial}, brief_id TEXT NOT NULL, channel TEXT NOT NULL, variant TEXT NOT NULL, sends INTEGER NOT NULL,
        opens INTEGER NOT NULL, clicks INTEGER NOT NULL, conversions INTEGER NOT NULL, revenue_thb DOUBLE PRECISION NOT NULL,
        recorded_at {ts} NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS campaign_results_brief ON campaign_results (brief_id, recorded_at)",
))

# Phase 1: the Delta tables DeltaStore writes, with a row_version per row for optimistic concurrency.
STORE_TABLES = Migration(2, "brief, plan and creative store", (
    """CREATE TABLE IF NOT EXISTS campaign_briefs (
        brief_id TEXT PRIMARY KEY, payload {json} NOT NULL, status TEXT NOT NULL,
        row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS comm_plans (
        brief_id TEXT NOT NULL, message_id TEXT NOT NULL, channel TEXT, stage_key TEXT, payload {json}, report {json},
        position INTEGER NOT NULL, generated_at {ts} NOT NULL, model TEXT NOT NULL, usage {json},
        row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL, PRIMARY KEY (brief_id, message_id))""",
    """CREATE TABLE IF NOT EXISTS creatives (
        creative_id TEXT PRIMARY KEY, brief_id TEXT NOT NULL, message_id TEXT NOT NULL, payload {json} NOT NULL,
        background_path TEXT, rendered_paths {json} NOT NULL, position INTEGER NOT NULL,
        row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS creatives_brief ON creatives (brief_id)",
    """CREATE TABLE IF NOT EXISTS generation_log (
        run_id TEXT PRIMARY KEY, kind TEXT NOT NULL, brief_id TEXT, status TEXT NOT NULL, started_at {ts} NOT NULL,
        finished_at {ts}, detail {json} NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS generation_log_brief ON generation_log (brief_id, started_at)",
))

# Phase 3: templates, immutable versions, segment bindings, runs and version approvals (docs/PRODUCTION_ARCHITECTURE.md).
DOMAIN_TABLES = Migration(3, "templates, versions, bindings, runs, approvals", (
    """CREATE TABLE IF NOT EXISTS templates (
        template_id TEXT PRIMARY KEY, name TEXT NOT NULL, spec {json} NOT NULL, source_brief_id TEXT,
        created_by TEXT NOT NULL, created_at {ts} NOT NULL, row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS template_versions (
        template_id TEXT NOT NULL REFERENCES templates (template_id), version INTEGER NOT NULL, state TEXT NOT NULL,
        body {json} NOT NULL, languages {json} NOT NULL, body_hash TEXT NOT NULL, reference_facts {json} NOT NULL,
        created_by TEXT NOT NULL, created_at {ts} NOT NULL, row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL,
        PRIMARY KEY (template_id, version),
        CHECK (state IN ('draft', 'in_review', 'approved', 'retired')))""",
    """CREATE TABLE IF NOT EXISTS segment_bindings (
        binding_id TEXT PRIMARY KEY, template_id TEXT NOT NULL REFERENCES templates (template_id),
        segment_code TEXT NOT NULL, offer_code TEXT, language_mode TEXT NOT NULL, schedule {json} NOT NULL,
        created_by TEXT NOT NULL, created_at {ts} NOT NULL, row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL,
        CHECK (language_mode IN ('th', 'en', 'both')))""",
    "CREATE INDEX IF NOT EXISTS segment_bindings_template ON segment_bindings (template_id)",
    """CREATE TABLE IF NOT EXISTS runs (
        run_key TEXT PRIMARY KEY, binding_id TEXT NOT NULL REFERENCES segment_bindings (binding_id),
        template_id TEXT NOT NULL, version INTEGER NOT NULL, fact_hash TEXT NOT NULL, facts {json} NOT NULL,
        scheduled_for TEXT NOT NULL, state TEXT NOT NULL, brief_id TEXT, job_run_id TEXT, decision {json},
        released_by TEXT, released_at {ts}, release_reason TEXT, created_at {ts} NOT NULL,
        row_version INTEGER NOT NULL DEFAULT 1, updated_at {ts} NOT NULL,
        FOREIGN KEY (template_id, version) REFERENCES template_versions (template_id, version),
        CHECK (state IN ('queued', 'generating', 'rendering', 'checking', 'released', 'held', 'failed')))""",
    "CREATE INDEX IF NOT EXISTS runs_binding ON runs (binding_id, created_at)",
    """CREATE TABLE IF NOT EXISTS run_events (
        id {serial}, run_key TEXT NOT NULL REFERENCES runs (run_key), from_state TEXT, to_state TEXT NOT NULL,
        actor TEXT NOT NULL, actor_kind TEXT NOT NULL, detail {json} NOT NULL, created_at {ts} NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS run_events_run ON run_events (run_key, id)",
    """CREATE TABLE IF NOT EXISTS approvals (
        id {serial}, template_id TEXT NOT NULL, version INTEGER NOT NULL, actor TEXT NOT NULL,
        actor_kind TEXT NOT NULL, approved_languages {json} NOT NULL, note TEXT, created_at {ts} NOT NULL,
        UNIQUE (template_id, version),
        FOREIGN KEY (template_id, version) REFERENCES template_versions (template_id, version),
        CHECK (actor_kind = 'human'))""",
))

MIGRATIONS: tuple[Migration, ...] = (REVIEW_TABLES, STORE_TABLES, DOMAIN_TABLES)
LATEST = MIGRATIONS[-1].version

LEDGER = """CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at {ts} NOT NULL)"""


def render(statement: str, dialect: str) -> str:
    return statement.format(**DIALECT_TYPES[dialect])


def _has_ledger(tx, dialect: str, schema: str | None) -> bool:
    if dialect == "postgres":
        return tx.run("SELECT to_regclass(%s) IS NOT NULL AS present", (f"{schema}.schema_migrations",))[0]["present"]
    return bool(tx.run("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"))


def applied_versions(backend) -> set[int]:
    with backend.transaction() as tx:
        if not _has_ledger(tx, backend.dialect, getattr(backend, "schema", None)):
            return set()
        return {r["version"] for r in tx.run("SELECT version FROM schema_migrations")}


def apply(backend) -> list[int]:
    """Runs every migration not yet recorded and returns the versions it applied. A schema already at LATEST runs no
    DDL at all, so an app role that does not own tables made by scripts/setup_lakebase.py still starts."""
    if applied_versions(backend) >= {m.version for m in MIGRATIONS}:
        return []
    dialect = backend.dialect
    ran: list[int] = []
    with backend.transaction() as tx:
        if dialect == "postgres":
            tx.run("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"campaign_studio_migrations:{backend.schema}",))
            tx.run(f"CREATE SCHEMA IF NOT EXISTS {backend.schema}")
        tx.run(render(LEDGER, dialect))
        done = {r["version"] for r in tx.run("SELECT version FROM schema_migrations")}
        for m in MIGRATIONS:
            if m.version in done:
                continue
            for statement in m.statements:
                tx.run(render(statement, dialect))
            tx.run("INSERT INTO schema_migrations (version, name, applied_at) VALUES (%s, %s, %s) "
                   "ON CONFLICT (version) DO NOTHING", (m.version, m.name, datetime.now(timezone.utc)))
            ran.append(m.version)
    return ran
