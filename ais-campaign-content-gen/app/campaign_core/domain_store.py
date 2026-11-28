"""Templates, versions, bindings, runs and approvals in the Lakebase schema (tables: campaign_core.migrations v3).

Rows are read into the campaign_core.domain models. Every change is one transaction; updates name the row_version
they read and raise StaleWrite when the row moved on. The commands at the bottom apply the domain rules
(state machines, immutability, the inheritance rule) and write the result.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime
from typing import Any, Callable

from . import lakebase
from .domain import (
    Actor,
    Approval,
    FactSnapshot,
    Human,
    IllegalTransition,
    LanguageMode,
    NotPermitted,
    ReleaseDecision,
    Run,
    Schedule,
    SegmentBinding,
    Service,
    Template,
    TemplateSpec,
    TemplateVersion,
    VersionBody,
    approve,
    decide_release,
    human_release,
    move_run,
    move_version,
    run_key,
)
from .lakebase import J
from .models import CampaignBrief, CommPlan
from .storage import StaleWrite, _parse_ts, now_utc


class NotFound(LookupError):
    pass


class Conflict(ValueError):
    """The request contradicts stored state (a duplicate id, an edit to an immutable version)."""


def auto_release() -> bool:
    """Phase 5 switch. Off by default: every run waits for a person, with the inherited approval pre-filled."""
    return os.getenv("AUTO_RELEASE", "false").strip().lower() in ("1", "true", "yes", "on")


def _db():
    return lakebase.backend()


def _dt(value: Any) -> datetime | None:
    return value if isinstance(value, datetime) or value is None else _parse_ts(value)


def _json(value: Any) -> Any:
    return _db().load_json(value)


def _stale(what: str, expected: int) -> StaleWrite:
    return StaleWrite(f"{what} changed after version {expected} was read; reload it")


# ---- rows ---------------------------------------------------------------------------------------------------------

def _template(r: dict[str, Any]) -> Template:
    return Template(template_id=r["template_id"], name=r["name"], spec=TemplateSpec.model_validate(_json(r["spec"])),
                    source_brief_id=r["source_brief_id"], created_by=r["created_by"], created_at=_dt(r["created_at"]),
                    row_version=r["row_version"])


def _version(r: dict[str, Any]) -> TemplateVersion:
    return TemplateVersion(template_id=r["template_id"], version=r["version"], state=r["state"],
                           body=VersionBody.model_validate(_json(r["body"])), languages=_json(r["languages"]),
                           reference_facts=FactSnapshot.model_validate(_json(r["reference_facts"])),
                           created_by=r["created_by"], created_at=_dt(r["created_at"]), row_version=r["row_version"])


def _binding(r: dict[str, Any]) -> SegmentBinding:
    return SegmentBinding(binding_id=r["binding_id"], template_id=r["template_id"], segment_code=r["segment_code"],
                          offer_code=r["offer_code"], language_mode=r["language_mode"],
                          schedule=Schedule.model_validate(_json(r["schedule"])), created_by=r["created_by"],
                          created_at=_dt(r["created_at"]), row_version=r["row_version"])


def _run(r: dict[str, Any]) -> Run:
    decision = _json(r["decision"])
    return Run(run_key=r["run_key"], binding_id=r["binding_id"], template_id=r["template_id"], version=r["version"],
               fact_hash=r["fact_hash"], facts=FactSnapshot.model_validate(_json(r["facts"])),
               scheduled_for=r["scheduled_for"], state=r["state"], brief_id=r["brief_id"], job_run_id=r["job_run_id"],
               decision=ReleaseDecision.model_validate(decision) if decision else None, released_by=r["released_by"],
               released_at=_dt(r["released_at"]), release_reason=r["release_reason"], created_at=_dt(r["created_at"]),
               row_version=r["row_version"])


def _approval(r: dict[str, Any]) -> Approval:
    return Approval(template_id=r["template_id"], version=r["version"], actor=r["actor"],
                    approved_languages=_json(r["approved_languages"]), note=r["note"], created_at=_dt(r["created_at"]))


def get_template(template_id: str) -> Template:
    rows = _db().run("SELECT * FROM templates WHERE template_id = %s", (template_id,))
    if not rows:
        raise NotFound(f"template {template_id} not found")
    return _template(rows[0])


def list_templates() -> list[Template]:
    return [_template(r) for r in _db().run("SELECT * FROM templates ORDER BY template_id")]


def get_version(template_id: str, version: int) -> TemplateVersion:
    rows = _db().run("SELECT * FROM template_versions WHERE template_id = %s AND version = %s", (template_id, version))
    if not rows:
        raise NotFound(f"template {template_id} has no v{version}")
    return _version(rows[0])


def list_versions(template_id: str) -> list[TemplateVersion]:
    return [_version(r) for r in _db().run("SELECT * FROM template_versions WHERE template_id = %s ORDER BY version",
                                           (template_id,))]


def get_approval(template_id: str, version: int) -> Approval | None:
    rows = _db().run("SELECT * FROM approvals WHERE template_id = %s AND version = %s", (template_id, version))
    return _approval(rows[0]) if rows else None


def list_approvals(template_id: str) -> list[Approval]:
    return [_approval(r) for r in _db().run("SELECT * FROM approvals WHERE template_id = %s ORDER BY version",
                                            (template_id,))]


def get_binding(binding_id: str) -> SegmentBinding:
    rows = _db().run("SELECT * FROM segment_bindings WHERE binding_id = %s", (binding_id,))
    if not rows:
        raise NotFound(f"binding {binding_id} not found")
    return _binding(rows[0])


def list_bindings(template_id: str | None = None) -> list[SegmentBinding]:
    rows = _db().run("SELECT * FROM segment_bindings WHERE CAST(%s AS TEXT) IS NULL OR template_id = %s "
                     "ORDER BY created_at, binding_id", (template_id, template_id))
    return [_binding(r) for r in rows]


def get_run(key: str) -> Run:
    rows = _db().run("SELECT * FROM runs WHERE run_key = %s", (key,))
    if not rows:
        raise NotFound(f"run {key} not found")
    return _run(rows[0])


def list_runs(binding_id: str | None = None) -> list[Run]:
    rows = _db().run("SELECT * FROM runs WHERE CAST(%s AS TEXT) IS NULL OR binding_id = %s ORDER BY created_at DESC",
                     (binding_id, binding_id))
    return [_run(r) for r in rows]


def list_run_events(key: str) -> list[dict[str, Any]]:
    rows = _db().run("SELECT id, run_key, from_state, to_state, actor, actor_kind, detail, created_at FROM run_events "
                     "WHERE run_key = %s ORDER BY id", (key,))
    return [{**r, "detail": _json(r["detail"]), "created_at": lakebase._iso(r["created_at"])} for r in rows]


# ---- writes -------------------------------------------------------------------------------------------------------

def _insert_version(tx, v: TemplateVersion) -> None:
    tx.run("""INSERT INTO template_versions (template_id, version, state, body, languages, body_hash, reference_facts,
                created_by, created_at, row_version, updated_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 1, %s)""",
           (v.template_id, v.version, v.state, J(v.body.model_dump(mode="json")), J(v.languages), v.body_hash,
            J(v.reference_facts.model_dump(mode="json")), v.created_by, v.created_at, now_utc()))


def _update_version(tx, v: TemplateVersion) -> TemplateVersion:
    rows = tx.run("""UPDATE template_versions SET state = %s, body = %s, languages = %s, body_hash = %s,
                       reference_facts = %s, row_version = row_version + 1, updated_at = %s
                     WHERE template_id = %s AND version = %s AND row_version = %s RETURNING row_version""",
                  (v.state, J(v.body.model_dump(mode="json")), J(v.languages), v.body_hash,
                   J(v.reference_facts.model_dump(mode="json")), now_utc(), v.template_id, v.version, v.row_version))
    if not rows:
        raise _stale(f"{v.template_id} v{v.version}", v.row_version)
    return v.model_copy(update={"row_version": rows[0]["row_version"]})


def _update_run(tx, run: Run, event: tuple[str | None, str, Actor, dict[str, Any]] | None) -> Run:
    rows = tx.run("""UPDATE runs SET state = %s, job_run_id = %s, decision = %s, released_by = %s, released_at = %s,
                       release_reason = %s, row_version = row_version + 1, updated_at = %s
                     WHERE run_key = %s AND row_version = %s RETURNING row_version""",
                  (run.state, run.job_run_id, J(run.decision.model_dump(mode="json")) if run.decision else None,
                   run.released_by, run.released_at, run.release_reason, now_utc(), run.run_key, run.row_version))
    if not rows:
        raise _stale(f"run {run.run_key[:12]}", run.row_version)
    if event:
        _event(tx, run.run_key, *event)
    return run.model_copy(update={"row_version": rows[0]["row_version"]})


def _event(tx, key: str, from_state: str | None, to_state: str, actor: Actor, detail: dict[str, Any]) -> None:
    tx.run("""INSERT INTO run_events (run_key, from_state, to_state, actor, actor_kind, detail, created_at)
              VALUES (%s, %s, %s, %s, %s, %s, %s)""", (key, from_state, to_state, actor.name, actor.kind, J(detail), now_utc()))


def _insert_approval(tx, actor: Human, approval: Approval) -> None:
    """The one INSERT into approvals. It takes a Human, and the table's CHECK (actor_kind = 'human') backs it up."""
    if not isinstance(actor, Human):
        raise NotPermitted(f"only a person approves, not {actor.kind} {actor.name}")
    tx.run("""INSERT INTO approvals (template_id, version, actor, actor_kind, approved_languages, note, created_at)
              VALUES (%s, %s, %s, %s, %s, %s, %s)""",
           (approval.template_id, approval.version, actor.email, actor.kind, J(approval.approved_languages),
            approval.note, approval.created_at))


# ---- commands -----------------------------------------------------------------------------------------------------

def create_template(name: str, spec: TemplateSpec, actor: Actor, *, template_id: str | None = None,
                    source_brief_id: str | None = None) -> Template:
    t = Template(template_id=template_id or f"tpl-{uuid.uuid4().hex[:10]}", name=name, spec=spec,
                 source_brief_id=source_brief_id, created_by=actor.name, created_at=now_utc())
    rows = _db().run("""INSERT INTO templates (template_id, name, spec, source_brief_id, created_by, created_at, row_version,
                          updated_at) VALUES (%s, %s, %s, %s, %s, %s, 1, %s) ON CONFLICT DO NOTHING RETURNING template_id""",
                     (t.template_id, t.name, J(spec.model_dump(mode="json")), source_brief_id, t.created_by, t.created_at,
                      t.created_at))
    if not rows:
        raise Conflict(f"template {t.template_id} already exists")
    return t


def create_version(template_id: str, body: VersionBody, languages: list[LanguageMode], reference_facts: FactSnapshot,
                   actor: Actor) -> TemplateVersion:
    """The next version number, as a draft. Two creators racing for one number: the loser gets StaleWrite."""
    get_template(template_id)
    with _db().transaction() as tx:
        number = tx.run("SELECT COALESCE(MAX(version), 0) + 1 AS n FROM template_versions WHERE template_id = %s",
                        (template_id,))[0]["n"]
        v = TemplateVersion(template_id=template_id, version=number, body=body, languages=languages,
                            reference_facts=reference_facts, created_by=actor.name, created_at=now_utc())
        try:
            _insert_version(tx, v)
        except Exception as exc:
            if _db().is_conflict(exc):
                raise StaleWrite(f"another v{number} of {template_id} was created at the same time; retry") from exc
            raise
    return v


def edit_version(template_id: str, version: int, row_version: int, *, body: VersionBody | None = None,
                 languages: list[LanguageMode] | None = None, reference_facts: FactSnapshot | None = None) -> TemplateVersion:
    """Drafts are editable. A version that left draft is frozen: change it by creating the next version."""
    v = get_version(template_id, version)
    if v.state != "draft":
        raise Conflict(f"{template_id} v{version} is {v.state} and immutable; create v{version + 1} instead")
    update = {k: val for k, val in (("body", body), ("languages", languages), ("reference_facts", reference_facts))
              if val is not None}
    edited = TemplateVersion(**{**v.model_dump(), **update, "row_version": row_version})
    with _db().transaction() as tx:
        return _update_version(tx, edited)


def move_version_state(template_id: str, version: int, row_version: int, target: str, actor: Actor) -> TemplateVersion:
    """draft -> in_review (submit), in_review -> draft (send back, a person). Approval goes through approve_version."""
    if target == "approved":
        raise IllegalTransition("approve through approve_version, which records the approval")
    v = get_version(template_id, version).model_copy(update={"row_version": row_version})
    moved = v.model_copy(update={"state": move_version(v.state, target, actor)})
    with _db().transaction() as tx:
        return _update_version(tx, moved)


def approve_version(template_id: str, version: int, row_version: int, actor: Human, languages: list[LanguageMode],
                    note: str | None) -> tuple[TemplateVersion, Approval]:
    """in_review -> approved, the approval row, and any older approved version -> retired, in one transaction."""
    v = get_version(template_id, version).model_copy(update={"row_version": row_version})
    approved, approval = approve(v, actor, languages, note, now_utc())
    with _db().transaction() as tx:
        saved = _update_version(tx, approved)
        _insert_approval(tx, actor, approval)
        for r in tx.run("""SELECT * FROM template_versions WHERE template_id = %s AND state = 'approved'
                           AND version <> %s""", (template_id, version)):
            old = _version(r)
            _update_version(tx, old.model_copy(update={"state": move_version(old.state, "retired", actor)}))
    return saved, approval


def create_binding(template_id: str, segment_code: str, language_mode: LanguageMode, schedule: Schedule, actor: Actor,
                   *, catalog_codes: set[str], offer_code: str | None = None, binding_id: str | None = None) -> SegmentBinding:
    get_template(template_id)
    code = segment_code.strip()
    if code not in catalog_codes:
        raise ValueError(f"segment_code {code!r} is not in the offer catalog")
    b = SegmentBinding(binding_id=binding_id or f"bind-{uuid.uuid4().hex[:10]}", template_id=template_id,
                       segment_code=code, offer_code=offer_code, language_mode=language_mode, schedule=schedule,
                       created_by=actor.name, created_at=now_utc())
    rows = _db().run("""INSERT INTO segment_bindings (binding_id, template_id, segment_code, offer_code, language_mode,
                          schedule, created_by, created_at, row_version, updated_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1, %s) ON CONFLICT DO NOTHING RETURNING binding_id""",
                     (b.binding_id, b.template_id, b.segment_code, b.offer_code, b.language_mode,
                      J(schedule.model_dump(mode="json")), b.created_by, b.created_at, b.created_at))
    if not rows:
        raise Conflict(f"binding {b.binding_id} already exists")
    return b


def current_version(template_id: str) -> TemplateVersion:
    """The approved version if there is one, else the latest."""
    versions = list_versions(template_id)
    if not versions:
        raise NotFound(f"template {template_id} has no versions")
    return next((v for v in reversed(versions) if v.state == "approved"), versions[-1])


def create_run(binding_id: str, scheduled_for: str, facts: FactSnapshot, actor: Actor, *, version: int | None = None,
               brief_id: str | None = None) -> Run:
    """Idempotent: run_key hashes binding, version, facts and schedule slot, and a second call returns the first run."""
    b = get_binding(binding_id)
    v = get_version(b.template_id, version) if version is not None else current_version(b.template_id)
    key = run_key(b.binding_id, v.version, facts.fact_hash, scheduled_for)
    now = now_utc()
    with _db().transaction() as tx:
        inserted = tx.run("""INSERT INTO runs (run_key, binding_id, template_id, version, fact_hash, facts, scheduled_for,
                               state, brief_id, created_at, row_version, updated_at)
                             VALUES (%s, %s, %s, %s, %s, %s, %s, 'queued', %s, %s, 1, %s)
                             ON CONFLICT (run_key) DO NOTHING RETURNING run_key""",
                          (key, b.binding_id, v.template_id, v.version, facts.fact_hash,
                           J(facts.model_dump(mode="json")), scheduled_for, brief_id, now, now))
        if inserted:
            _event(tx, key, None, "queued", actor, {"scheduled_for": scheduled_for})
    return get_run(key)


def gather_evidence(run: Run, binding: SegmentBinding, store, members: Callable[[str], int | None]):
    """Evidence for the release rule from the run's output plan: slotted hashes, fresh coded checks from
    validator.py, the saved Brand QA verdicts and the segment's member count."""
    from . import validator
    from .slots import evidence_from_plan

    if run.brief_id is None:
        raise IllegalTransition(f"run {run.run_key[:12]} has no output yet; the campaign_run job (phase 4) produces it")
    brief: CampaignBrief | None = store.get_brief(run.brief_id)
    plan: CommPlan | None = store.load_plan(run.brief_id)
    if brief is None or plan is None:
        raise IllegalTransition(f"run {run.run_key[:12]} points at brief {run.brief_id}, which has no plan")
    errors: dict[str, list[str]] = {}
    for m in plan.messages:
        errors[m.message_id] = sorted({i.rule for i in validator.validate_message(brief, m).issues if i.severity == "error"})
    for c in plan.creatives:
        errors[c.creative_id] = sorted({i.rule for i in validator.validate_creative(brief, c).issues if i.severity == "error"})
    plan_errors = sorted({i.rule for i in validator.plan_report(brief, plan.messages, plan.creatives).issues
                          if i.severity == "error"})
    return evidence_from_plan(plan, run.facts, check_errors=errors, plan_errors=plan_errors,
                              segment_members=members(binding.segment_code))


def check_run(key: str, store, members: Callable[[str], int | None]) -> Run:
    """Runs the inheritance rule and settles the run: released when it passes with AUTO_RELEASE on, held otherwise.
    A run whose output already exists (an adopted brief plan) is walked through generating/rendering/checking first.
    Re-checking a held run refreshes its decision."""
    rule = Service("release-rule")
    run = get_run(key)
    binding = get_binding(run.binding_id)
    version = get_version(run.template_id, run.version)
    approval = get_approval(run.template_id, run.version)
    ever = bool(list_approvals(run.template_id))
    evidence = gather_evidence(run, binding, store, members)
    decision = decide_release(version=version, approval=approval, template_ever_approved=ever, binding=binding,
                              evidence=evidence, auto_release=auto_release())
    with _db().transaction() as tx:
        for prev, target in (("queued", "generating"), ("generating", "rendering"), ("rendering", "checking")):
            if run.state == prev:
                run = _update_run(tx, run.model_copy(update={"state": move_run(prev, target, rule)}),
                                  (prev, target, rule, {"adopted_plan": run.brief_id}))
        if run.state not in ("checking", "held"):
            raise IllegalTransition(f"run is {run.state}; only a checking or held run is checked")
        target = "released" if decision.outcome == "release" else "held"
        detail = {"outcome": decision.outcome, "reasons": [r.code for r in decision.reasons], "label": decision.label}
        if run.state == "held" and target == "held":
            run = _update_run(tx, run.model_copy(update={"decision": decision}), ("held", "held", rule, detail))
        elif run.state == "held":
            raise IllegalTransition("a held run is released by a person, not by re-checking it")
        else:
            update: dict[str, Any] = {"state": move_run(run.state, target, rule), "decision": decision}
            if target == "released":
                update.update(released_by=rule.name, released_at=now_utc(), release_reason=decision.label)
            run = _update_run(tx, run.model_copy(update=update), ("checking", target, rule, detail))
    return run


def release_run(key: str, row_version: int, actor: Human, reason: str | None) -> Run:
    """A person releases a held run: confirming the inherited approval, or overriding failed checks with a reason."""
    run = get_run(key).model_copy(update={"row_version": row_version})
    released = human_release(run, actor, reason, now_utc())
    with _db().transaction() as tx:
        return _update_run(tx, released, ("held", "released", actor,
                                          {"reason": released.release_reason,
                                           "override": bool(run.decision and run.decision.needs_override_reason)}))


# ---- brief -> template migration ----------------------------------------------------------------------------------

def language_modes(languages: set[str]) -> list[LanguageMode]:
    """Language modes copy in these languages can serve: both TH and EN also serves each alone."""
    modes: list[LanguageMode] = [m for m in ("th", "en") if m in languages]
    if {"th", "en"} <= languages:
        modes.append("both")
    return modes


def import_brief(brief: CampaignBrief, plan: CommPlan | None, actor: Actor, *, catalog_codes: set[str],
                 legacy_approval: dict[str, str | None] | None = None) -> dict[str, Any]:
    """Maps one brief onto the domain: a template, v1 frozen from its plan (in_review, so a person approves it in the
    new model), and a binding plus its first run when the brief has a catalog segment_code. A brief without one gets
    no binding (segment_code is NOT NULL) and is reported as needs_segment. Idempotent per brief."""
    from .slots import body_from_plan

    template_id = f"tpl-{brief.brief_id}"
    facts = FactSnapshot.from_offer(brief.offer)
    spec = TemplateSpec.from_stages(brief.offer.product_line, brief.stages, brand_notes=brief.brand_notes,
                                    segment_name=brief.segment_name, segment_description=brief.segment_description,
                                    legacy_approval=legacy_approval)
    try:
        create_template(brief.campaign_name, spec, actor, template_id=template_id, source_brief_id=brief.brief_id)
    except Conflict:
        pass
    versions = list_versions(template_id)
    if not versions:
        body = body_from_plan(plan, facts) if plan else VersionBody()
        langs = {lang for m in (plan.messages if plan else []) for lang, text in (("th", m.body_th), ("en", m.body_en)) if text}
        modes = language_modes(langs or {lang for lang in brief.creative_languages if lang in ("th", "en")})
        v1 = create_version(template_id, body, modes, facts, actor)
        if plan:
            v1 = move_version_state(template_id, v1.version, v1.row_version, "in_review", actor)
        versions = [v1]
    segment = brief.catalog.segment_code if brief.catalog else None
    result: dict[str, Any] = {"brief_id": brief.brief_id, "template_id": template_id, "version": versions[0].version,
                              "version_state": versions[0].state, "binding_id": None, "run_key": None,
                              "needs_segment": not segment}
    if not segment:
        return result
    binding_id = f"bind-{brief.brief_id}"
    try:
        get_binding(binding_id)
    except NotFound:
        mode: LanguageMode = "both" if "both" in versions[0].languages else versions[0].languages[0]
        create_binding(template_id, segment, mode, Schedule(kind="once", start_date=brief.launch_date), actor,
                       catalog_codes=catalog_codes | {segment}, offer_code=brief.catalog.offer_code, binding_id=binding_id)
    run = create_run(binding_id, brief.launch_date.isoformat(), facts, actor, version=versions[0].version,
                     brief_id=brief.brief_id)
    result.update(binding_id=binding_id, run_key=run.run_key)
    return result

