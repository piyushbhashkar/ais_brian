"""The campaign domain from docs/PRODUCTION_ARCHITECTURE.md: templates, immutable versions, segment bindings, runs
and version approvals, the two state machines, and the inheritance rule that decides whether a run may release
without a person.

Everything here is pure: no storage, no request. campaign_core.domain_store persists these models and
routes_domain is the HTTP shell. Approval and human release take a `Human`, which only routes_domain builds, from a
request that carries a Databricks Apps user identity (X-Forwarded-Email) and did not arrive through /mcp.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal, Union

from pydantic import BaseModel, Field, field_validator

from .models import Channel, CtaStrength, Offer, ProductLine, Stage, Template as Layout, Theme

LanguageMode = Literal["th", "en", "both"]
VersionState = Literal["draft", "in_review", "approved", "retired"]
RunState = Literal["queued", "generating", "rendering", "checking", "released", "held", "failed"]
SlotName = Literal["price", "current_price", "price_delta", "ussd", "end_date"]
PriceDirection = Literal["increase", "discount", "same", "new"]
MODE_LANGUAGES: dict[str, frozenset[str]] = {"th": frozenset({"th"}), "en": frozenset({"en"}),
                                             "both": frozenset({"th", "en"})}


# ---- actors -----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Human:
    """A person, identified by the Databricks Apps user identity of the request."""

    email: str
    kind: Literal["human"] = "human"

    @property
    def name(self) -> str:
        return self.email


@dataclass(frozen=True)
class Service:
    """Anything that is not a person: the release rule, the jobs, the scheduler, an MCP agent."""

    name: str
    kind: Literal["service"] = "service"


Actor = Union[Human, Service]


class IllegalTransition(ValueError):
    """The state machine has no such move."""


class NotPermitted(PermissionError):
    """The move exists, but this kind of actor may not make it (an agent approving, a service releasing a held run)."""


def _move(table: dict[tuple[str, str], frozenset[str]], what: str, current: str, target: str, actor: Actor) -> None:
    allowed = table.get((current, target))
    if allowed is None:
        moves = sorted(t for (s, t) in table if s == current)
        raise IllegalTransition(f"{what} cannot move from {current} to {target}; allowed: {', '.join(moves) or 'none'}")
    if actor.kind not in allowed:
        raise NotPermitted(f"{what} {current} -> {target} needs a {' or '.join(sorted(allowed))} actor, not {actor.kind} "
                           f"{actor.name}")


HUMAN, ANY = frozenset({"human"}), frozenset({"human", "service"})

VERSION_TRANSITIONS: dict[tuple[str, str], frozenset[str]] = {
    ("draft", "in_review"): ANY,
    ("in_review", "approved"): HUMAN,
    ("in_review", "draft"): HUMAN,
    ("approved", "retired"): ANY,
}

RUN_TRANSITIONS: dict[tuple[str, str], frozenset[str]] = {
    ("queued", "generating"): frozenset({"service"}),
    ("generating", "rendering"): frozenset({"service"}),
    ("rendering", "checking"): frozenset({"service"}),
    ("checking", "released"): frozenset({"service"}),
    ("checking", "held"): frozenset({"service"}),
    ("held", "released"): HUMAN,
    **{(s, "failed"): frozenset({"service"}) for s in ("queued", "generating", "rendering", "checking")},
    ("failed", "queued"): ANY,
}


def move_version(current: VersionState, target: VersionState, actor: Actor) -> VersionState:
    _move(VERSION_TRANSITIONS, "template version", current, target, actor)
    return target


def move_run(current: RunState, target: RunState, actor: Actor) -> RunState:
    _move(RUN_TRANSITIONS, "run", current, target, actor)
    return target


# ---- facts ------------------------------------------------------------------------------------------------------

class FactSnapshot(BaseModel):
    """The offer facts a run fills into slots. fact_hash is part of run_key, so new facts make a new run."""

    offer_code: str
    price: float
    current_price: float | None = None
    ussd: str | None = None
    end_date: date
    vat_mode: Literal["incl", "excl"]

    @classmethod
    def from_offer(cls, offer: Offer) -> "FactSnapshot":
        return cls(offer_code=offer.plan_code, price=offer.target_price_thb, current_price=offer.current_price_thb,
                   ussd=offer.ussd, end_date=offer.offer_end_date, vat_mode=offer.vat_mode)

    @property
    def fact_hash(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()

    @property
    def price_delta(self) -> float | None:
        return None if self.current_price is None else round(self.price - self.current_price, 2)

    @property
    def price_direction(self) -> PriceDirection:
        if self.current_price is None:
            return "new"
        return "increase" if self.price > self.current_price else "discount" if self.price < self.current_price else "same"


def price_flipped(approved: PriceDirection, run: PriceDirection) -> bool:
    return {approved, run} == {"increase", "discount"}


# ---- templates and versions -------------------------------------------------------------------------------------

class TemplateStage(BaseModel):
    key: str
    send_offset: str
    tone: str
    objective: str
    cta_strength: CtaStrength
    channels: list[Channel]


class TemplateSpec(BaseModel):
    """Journey stages, channels, tone and brand notes: what a template keeps across offers and segments."""

    product_line: ProductLine
    stages: list[TemplateStage]
    brand_notes: str = ""
    segment_name: str = ""
    segment_description: str = ""
    legacy_approval: dict[str, str | None] | None = Field(
        default=None, description="Who approved the brief this template came from, shown until a person approves v1")

    @classmethod
    def from_stages(cls, product_line: ProductLine, stages: list[Stage], **kw) -> "TemplateSpec":
        return cls(product_line=product_line, stages=[TemplateStage(**s.model_dump()) for s in stages], **kw)


class Template(BaseModel):
    template_id: str
    name: str
    spec: TemplateSpec
    source_brief_id: str | None = None
    created_by: str
    created_at: datetime
    row_version: int = 1


class VersionMessage(BaseModel):
    """One message with fact slots in place of the offer's values, e.g. 'THB {price}/month'."""

    key: str
    channel: Channel
    stage_key: str
    send_offset: str
    tone: str
    header_th: str | None = None
    body_th: str
    header_en: str | None = None
    body_en: str


class VersionCreative(BaseModel):
    """One creative layout with slotted copy. key is message_id:audience_variant:variant, stable across runs."""

    key: str
    message_id: str
    channel: Literal["MMS", "PNS"]
    variant: int
    audience_variant: str = "core"
    template: Layout
    theme: Theme
    background_path: str | None = None
    scene_prompt: str = ""
    copy_th: dict[str, str] | None = None
    copy_en: dict[str, str] | None = None


class VersionBody(BaseModel):
    messages: list[VersionMessage] = Field(default_factory=list)
    creatives: list[VersionCreative] = Field(default_factory=list)


def canonical_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def item_hashes(body: VersionBody) -> dict[str, str]:
    """One hash per message and creative over all its non-slot text and layout. Slot values never enter it, so a run
    with new facts and the same wording hashes the same."""
    return {**{f"message:{m.key}": canonical_hash(m.model_dump(mode="json")) for m in body.messages},
            **{f"creative:{c.key}": canonical_hash(c.model_dump(mode="json")) for c in body.creatives}}


def body_hash(body: VersionBody) -> str:
    return canonical_hash(item_hashes(body))


class TemplateVersion(BaseModel):
    template_id: str
    version: int = Field(ge=1)
    state: VersionState = "draft"
    body: VersionBody
    languages: list[LanguageMode] = Field(min_length=1, description="Language modes this version is written for")
    body_hash: str = ""
    reference_facts: FactSnapshot = Field(description="The facts the version was written against; sets its price direction")
    created_by: str
    created_at: datetime
    row_version: int = 1

    def model_post_init(self, _context) -> None:
        self.body_hash = body_hash(self.body)


class Approval(BaseModel):
    template_id: str
    version: int
    actor: str
    approved_languages: list[LanguageMode] = Field(min_length=1)
    note: str | None = None
    created_at: datetime


def approve(version: TemplateVersion, actor: Human, languages: list[LanguageMode], note: str | None,
            at: datetime) -> tuple[TemplateVersion, Approval]:
    """in_review -> approved by a person, for a subset of the languages the version is written for."""
    if not isinstance(actor, Human):
        raise NotPermitted(f"only a person approves a template version, not {actor.kind} {actor.name}")
    unknown = sorted(set(languages) - set(version.languages))
    if unknown:
        raise ValueError(f"v{version.version} is not written for {', '.join(unknown)}")
    state = move_version(version.state, "approved", actor)
    approval = Approval(template_id=version.template_id, version=version.version, actor=actor.email,
                        approved_languages=sorted(set(languages)), note=note, created_at=at)
    return version.model_copy(update={"state": state}), approval


# ---- bindings and runs ------------------------------------------------------------------------------------------

class Schedule(BaseModel):
    kind: Literal["once", "weekly"]
    start_date: date
    weekday: int | None = Field(default=None, ge=0, le=6, description="0 is Monday; weekly bindings only")


class SegmentBinding(BaseModel):
    binding_id: str
    template_id: str
    segment_code: str = Field(min_length=1)
    offer_code: str | None = None
    language_mode: LanguageMode
    schedule: Schedule
    created_by: str
    created_at: datetime
    row_version: int = 1

    @field_validator("segment_code")
    @classmethod
    def _strip(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("segment_code is required")
        return v.strip()


def run_key(binding_id: str, template_version: int, fact_hash: str, scheduled_for: str) -> str:
    return hashlib.sha256("\x1f".join((binding_id, str(template_version), fact_hash, scheduled_for)).encode()).hexdigest()


HoldCode = Literal[
    "first_version", "version_not_approved", "body_changed", "new_slot", "new_language_mode", "price_flip",
    "check_failed", "brand_qa_missing", "brand_qa_failed", "segment_empty", "auto_release_off",
]


class Reason(BaseModel):
    code: HoldCode
    message: str
    item: str | None = None


class InheritedApproval(BaseModel):
    version: int
    approved_by: str
    approved_at: datetime

    @property
    def label(self) -> str:
        return f"inherits approval from v{self.version} by {self.approved_by} at {self.approved_at.isoformat()}"


class ReleaseDecision(BaseModel):
    """`release` only when every inheritance condition holds and AUTO_RELEASE is on. `inherits` is the approval a
    person confirms with one click; it is None when a condition failed, and then releasing needs a written reason."""

    outcome: Literal["release", "hold"]
    reasons: list[Reason]
    inherits: InheritedApproval | None = None
    label: str | None = None

    @property
    def needs_override_reason(self) -> bool:
        return any(r.code != "auto_release_off" for r in self.reasons)


class Run(BaseModel):
    run_key: str
    binding_id: str
    template_id: str
    version: int
    fact_hash: str
    facts: FactSnapshot
    scheduled_for: str
    state: RunState = "queued"
    brief_id: str | None = Field(default=None, description="Legacy brief whose comm plan is this run's output")
    job_run_id: str | None = None
    decision: ReleaseDecision | None = None
    released_by: str | None = None
    released_at: datetime | None = None
    release_reason: str | None = None
    created_at: datetime
    row_version: int = 1


# ---- the inheritance rule ---------------------------------------------------------------------------------------

class CreativeQAState(BaseModel):
    verdict: Literal["checked", "issues"]
    errors: int


class ItemEvidence(BaseModel):
    """What a run produced for one message or creative: its hash with slot values taken out, the slots it used, the
    coded-check errors, and for a creative the Brand QA read-back per language (None when never checked)."""

    hash: str
    slots: frozenset[str] = frozenset()
    check_errors: list[str] = Field(default_factory=list)
    languages: frozenset[str] = frozenset()
    qa: dict[str, CreativeQAState] | None = None


class RunEvidence(BaseModel):
    items: dict[str, ItemEvidence]
    plan_errors: list[str] = Field(default_factory=list, description="Cross-message coded checks (the PLAN report)")
    price_direction: PriceDirection
    segment_members: int | None = Field(description="Members of the binding's segment_code in the audience table")


def version_slots(body: VersionBody) -> dict[str, frozenset[str]]:
    from .slots import slots_in

    return {**{f"message:{m.key}": slots_in(m.model_dump(mode="json")) for m in body.messages},
            **{f"creative:{c.key}": slots_in(c.model_dump(mode="json")) for c in body.creatives}}


def decide_release(*, version: TemplateVersion, approval: Approval | None, template_ever_approved: bool,
                   binding: SegmentBinding, evidence: RunEvidence, auto_release: bool) -> ReleaseDecision:
    """The five conditions of the inheritance rule, plus the cases that always need a person. Returns every failed
    condition, not only the first, so the reviewer sees the whole list."""
    reasons: list[Reason] = []
    if version.state != "approved" or approval is None:
        if template_ever_approved:
            reasons.append(Reason(code="version_not_approved",
                                  message=f"v{version.version} is {version.state}; a person must approve it"))
        else:
            reasons.append(Reason(code="first_version",
                                  message=f"v{version.version} is the template's first version and no person has "
                                          "approved any version yet"))

    expected, slots = item_hashes(version.body), version_slots(version.body)
    for item in sorted(set(expected) | set(evidence.items)):
        got = evidence.items.get(item)
        if got is None:
            reasons.append(Reason(code="body_changed", item=item, message=f"{item} is in v{version.version} but the "
                                                                          "run did not produce it"))
            continue
        if item not in expected:
            reasons.append(Reason(code="body_changed", item=item, message=f"{item} is not in v{version.version}"))
            continue
        added = sorted(got.slots - slots[item])
        if added:
            reasons.append(Reason(code="new_slot", item=item, message=f"{item} fills {', '.join(added)}, which "
                                                                      f"v{version.version} has no slot for"))
        elif got.hash != expected[item]:
            reasons.append(Reason(code="body_changed", item=item,
                                  message=f"{item} changed outside its slots (text, layout, image or tone)"))
        if got.check_errors:
            reasons.append(Reason(code="check_failed", item=item, message=f"{item} fails {', '.join(got.check_errors)}"))

    if evidence.plan_errors:
        reasons.append(Reason(code="check_failed", item="PLAN", message=f"plan checks fail: {', '.join(evidence.plan_errors)}"))

    required = MODE_LANGUAGES[binding.language_mode]
    for item, got in sorted(evidence.items.items()):
        if not item.startswith("creative:"):
            continue
        for lang in sorted(required & got.languages):
            qa = (got.qa or {}).get(lang)
            if qa is None:
                reasons.append(Reason(code="brand_qa_missing", item=item, message=f"{item} has no Brand QA read-back for {lang}"))
            elif qa.verdict != "checked" or qa.errors:
                reasons.append(Reason(code="brand_qa_failed", item=item,
                                      message=f"{item} Brand QA for {lang} is {qa.verdict} with {qa.errors} error(s)"))

    approved_modes = set(approval.approved_languages) if approval else set(version.languages)
    if binding.language_mode not in approved_modes:
        reasons.append(Reason(code="new_language_mode",
                              message=f"language mode {binding.language_mode} is not among the approved "
                                      f"{', '.join(sorted(approved_modes))}"))

    if price_flipped(version.reference_facts.price_direction, evidence.price_direction):
        reasons.append(Reason(code="price_flip", message=f"the price moved from {version.reference_facts.price_direction} "
                                                         f"to {evidence.price_direction}"))

    if not evidence.segment_members:
        reasons.append(Reason(code="segment_empty",
                              message=f"segment {binding.segment_code} has no members in the audience table"
                              if evidence.segment_members == 0 else
                              f"segment {binding.segment_code} membership could not be read"))

    if reasons:
        return ReleaseDecision(outcome="hold", reasons=reasons)
    inherits = InheritedApproval(version=approval.version, approved_by=approval.actor, approved_at=approval.created_at)
    if auto_release:
        return ReleaseDecision(outcome="release", reasons=[], inherits=inherits, label=inherits.label)
    return ReleaseDecision(outcome="hold", inherits=inherits, label=inherits.label, reasons=[
        Reason(code="auto_release_off", message="AUTO_RELEASE is off, so a person confirms the inherited approval")])


def human_release(run: Run, actor: Human, reason: str | None, at: datetime) -> Run:
    """held -> released by a person. When a condition failed, the release is an override and needs a reason."""
    if not isinstance(actor, Human):
        raise NotPermitted(f"only a person releases a held run, not {actor.kind} {actor.name}")
    state = move_run(run.state, "released", actor)
    reason = (reason or "").strip() or None
    decision = run.decision
    if decision is None:
        raise IllegalTransition("the run has no release decision; check it first")
    if decision.needs_override_reason and not reason:
        raise ValueError("this run failed checks: " + "; ".join(r.message for r in decision.reasons if r.code != "auto_release_off")
                         + ". Releasing it is an override and needs a reason")
    return run.model_copy(update={"state": state, "released_by": actor.email, "released_at": at,
                                  "release_reason": reason or decision.label})
