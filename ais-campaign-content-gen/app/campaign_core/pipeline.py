from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from collections.abc import Sequence
from concurrent.futures import Future
from datetime import datetime, timezone
from typing import Callable

from . import validator
from .guardrails import Guardrails, load_guardrails
from .copywriter import generate_creative_set, generate_journey, message_id
from .judge import judge_messages, with_judgement
from .llm import COPY_MODEL, ContextPool, UsageTally, fan_out
from .models import (CampaignBrief, Channel, CommPlan, Creative, CreativeCopy, Issue, Language, MessageCopy, Stage,
                     ValidationReport)
from .prompts import CreativeSlot, creative_system, hero_for_slot, plan_system, prior_lines
from .art_direction import CONCEPTS, pick_concepts

log = logging.getLogger(__name__)
QUALITY_BAR = 9.0
POLISH_ROUNDS = 2
Drafts = dict[str, tuple[MessageCopy, ValidationReport]]


def _feedback(issues: Sequence[Issue]) -> str:
    return "\n".join(f"  - [{i.rule}{'/' + i.language if i.language else ''}] {i.message}"
                     for i in issues if i.severity == "error")


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().split())


def _check(brief: CampaignBrief, avoid: set[str], g: Guardrails) -> Callable[[MessageCopy], ValidationReport]:
    def check(msg: MessageCopy) -> ValidationReport:
        r = validator.validate_message(brief, msg, g)
        lines = [("header_th", msg.header_th, "th"), ("header_en", msg.header_en, "en"),
                 ("body_th", validator.first_sentence(msg.body_th), "th"),
                 ("body_en", validator.first_sentence(msg.body_en), "en")]
        stale = [Issue(severity="error", rule="P", field=f, language=lang, message=f"Repeats a line from the previous run: {t!r}")
                 for f, t, lang in lines if t and _norm(t) in avoid]
        return r if not stale else ValidationReport(passed=False, issues=r.issues + stale)
    return check


class _WriteProgress:
    """Counts finished messages across the parallel channel journeys and reports each one as it lands."""

    def __init__(self, total: int, emit: Callable[[str], None]):
        self.total, self.emit = total, emit
        self.written = self.repaired = self.failed = 0
        self._lock = threading.Lock()

    def __call__(self, mid: str, *, passed: bool, repaired: bool) -> None:
        with self._lock:
            self.written += 1
            self.repaired += passed and repaired
            self.failed += not passed
            self.emit(f"Wrote {mid} · {self.written} of {self.total} messages written, "
                      f"{self.repaired} repaired, {self.failed} failed")


def _write_channel(brief: CampaignBrief, system: str, channel: Channel, stages: Sequence[Stage], *, model: str,
                   tally: UsageTally, check: Callable[[MessageCopy], ValidationReport], max_repairs: int,
                   revise: dict[str, tuple[MessageCopy, str]] | None = None, request: str | None = None,
                   on_done: _WriteProgress | None = None, guardrails: Guardrails | None = None) -> Drafts:
    """One journey call for the channel, then repair calls that resend only the failing or missing stages."""
    out: Drafts = {}
    finished: set[str] = set()
    todo, attempt = list(stages), 0
    while todo and attempt <= max_repairs:
        written = generate_journey(brief, system, channel, todo, model=model, tally=tally, revise=revise, request=request,
                                   guardrails=guardrails)
        out.update({mid: (m, check(m)) for mid, m in written.items()})
        todo = [s for s in stages if message_id(s, channel) not in out or not out[message_id(s, channel)][1].passed]
        revise = {s.key: (out[message_id(s, channel)][0], _feedback(out[message_id(s, channel)][1].issues))
                  for s in todo if message_id(s, channel) in out}
        for key, (_, issues) in revise.items():
            log.info("repair %s-%s:\n%s", channel, key, issues)
        request, attempt = None, attempt + 1
        for mid in (message_id(s, channel) for s in stages):
            if on_done and mid not in finished and mid in out and out[mid][1].passed:
                finished.add(mid)
                on_done(mid, passed=True, repaired=attempt > 1)
    for mid in (message_id(s, channel) for s in stages):
        if on_done and mid not in finished:
            on_done(mid, passed=False, repaired=attempt > 1)
    for mid, (_, r) in out.items():
        log.info("%s %s after %d call(s)", mid, "passed" if r.passed else "FAILED", attempt)
    return out


def creative_languages(brief: CampaignBrief) -> list[Language]:
    langs = set(brief.creative_languages)
    return [lang for lang in ("th", "en") if lang in langs or "bilingual" in langs]


def plan_creative_slots(brief: CampaignBrief, variants_per_message: int,
                        audience_variants: list[str]) -> dict[str, list[CreativeSlot]]:
    """Creative slots per message id. Variant numbers run V1..Vn per channel in stage order, like Deloitte's files."""
    next_variant: dict[str, int] = defaultdict(lambda: 1)
    slots: dict[str, list[CreativeSlot]] = defaultdict(list)
    n = variants_per_message * len(audience_variants)
    for stage in brief.stages:
        concepts = pick_concepts(stage, brief.offer.product_line, n)
        for channel in stage.channels:
            if channel == "SMS":
                continue
            mid = message_id(stage, channel)
            for i, concept in enumerate(concepts):
                slots[mid].append(CreativeSlot(mid, channel, next_variant[channel], concept, hero_for_slot(brief, stage, i),
                                               audience_variants[i // variants_per_message]))
                next_variant[channel] += 1
    return slots


def _creative_copies(brief: CampaignBrief, system: str, stage: Stage, slots: Sequence[CreativeSlot], *, model: str,
                     tally: UsageTally, max_repairs: int, taken: frozenset[str] = frozenset(),
                     guardrails: Guardrails | None = None) -> tuple[dict[int, dict[Language, CreativeCopy]], dict[int, ValidationReport]]:
    """TH and EN copy per variant slot, repairing failing variants. Headlines in `taken` are rejected."""
    langs = creative_languages(brief)
    copies: dict[int, dict[Language, CreativeCopy]] = {}
    reports: dict[int, ValidationReport] = {}
    todo, revise = list(slots), None
    shown = sorted(taken)
    for _ in range(max_repairs + 1):
        if not todo:
            break
        for v, by_lang in generate_creative_set(brief, system, stage, todo, model=model, tally=tally, revise=revise,
                                                taken=shown).items():
            copies[v] = by_lang
            reports[v] = validator.validate_creative_languages(brief, [by_lang[lang] for lang in langs],
                                                               todo[0].channel, taken, guardrails)
        todo = [s for s in slots if s.variant not in reports or not reports[s.variant].passed]
        revise = {s.variant: _feedback(reports[s.variant].issues) for s in todo if s.variant in reports}
    return copies, reports


def _creatives(brief: CampaignBrief, system: str, stage: Stage, slots: list[CreativeSlot], *, model: str,
               tally: UsageTally, max_repairs: int, taken: frozenset[str] = frozenset(),
               guardrails: Guardrails | None = None) -> tuple[list[Creative], dict[str, ValidationReport]]:
    langs = creative_languages(brief)
    copies, reports = _creative_copies(brief, system, stage, slots, model=model, tally=tally, max_repairs=max_repairs,
                                       taken=taken, guardrails=guardrails)
    creatives, out_reports = [], {}
    for s in slots:
        if s.variant not in copies:
            continue
        concept = CONCEPTS[s.concept]
        used = {c.template for c in creatives}
        template = next((t for t in concept.templates if t not in used), concept.templates[0])
        c = Creative(
            creative_id=f"{brief.brief_id}-{s.message_id}-V{s.variant}", brief_id=brief.brief_id, message_id=s.message_id,
            channel=s.channel, variant=s.variant, template=template, theme=concept.themes[0],
            copy_th=copies[s.variant].get("th") if "th" in langs else None,
            copy_en=copies[s.variant].get("en") if "en" in langs else None, background_path=None, scene_prompt="",
            file_stem=f"{s.channel}_{brief.offer.plan_code}_V{s.variant}", concept=s.concept,
            audience_variant=s.audience_variant,
        )
        creatives.append(c)
        out_reports[c.creative_id] = reports[s.variant]
    return creatives, out_reports


def _dedupe_headlines(brief: CampaignBrief, system: str, creatives: list[Creative], reports: dict[str, ValidationReport],
                      slots: dict[str, list[CreativeSlot]], *, model: str, tally: UsageTally, max_repairs: int,
                      rounds: int = 2, guardrails: Guardrails | None = None) -> list[Creative]:
    """Rewrite the copy of every creative whose headline repeats an earlier one, telling the model which headlines
    the rest of the plan already uses. Template, theme and concept stay as they were."""
    stage_of = {s.key: s for s in brief.stages}
    langs = creative_languages(brief)
    for _ in range(rounds):
        repeats = validator.headline_repeats(creatives)
        if not repeats:
            break
        by_id = {c.creative_id: c for c in creatives}
        taken = frozenset(cc.headline for c in creatives if c.creative_id not in repeats
                          for cc in (c.copy_th, c.copy_en) if cc)
        redo: dict[str, list[CreativeSlot]] = defaultdict(list)
        for cid in repeats:
            c = by_id[cid]
            redo[c.message_id].append(next(s for s in slots[c.message_id] if s.variant == c.variant))
        log.info("rewriting %d creative(s) with repeated headlines: %s", len(repeats), sorted(repeats))
        results = fan_out(lambda item: _creative_copies(
            brief, system, stage_of[item[0].split("-", 1)[1]], item[1], model=model, tally=tally,
            max_repairs=max_repairs, taken=taken, guardrails=guardrails), list(redo.items()))
        for (mid, todo), (copies, variant_reports) in zip(redo.items(), results):
            for s in todo:
                if s.variant not in copies:
                    continue
                cid = f"{brief.brief_id}-{mid}-V{s.variant}"
                by_id[cid] = by_id[cid].model_copy(update={
                    "copy_th": copies[s.variant].get("th") if "th" in langs else None,
                    "copy_en": copies[s.variant].get("en") if "en" in langs else None})
                reports[cid] = variant_reports[s.variant]
        creatives = [by_id[c.creative_id] for c in creatives]
    return creatives


def _polish(brief: CampaignBrief, system: str, drafts: Drafts, notes: dict[str, str], **kw) -> Drafts:
    """One call per channel rewrites only the noted messages; a rewrite that fails validation is dropped."""
    stage_of = {s.key: s for s in brief.stages}
    by_channel: dict[Channel, dict[str, tuple[MessageCopy, str]]] = defaultdict(dict)
    for mid, note in notes.items():
        by_channel[drafts[mid][0].channel][drafts[mid][0].stage_key] = (drafts[mid][0], note)
    results = fan_out(lambda item: _write_channel(brief, system, item[0], [stage_of[k] for k in item[1]],
                                                  revise=item[1], max_repairs=0, **kw), list(by_channel.items()))
    return {mid: d for r in results for mid, d in r.items() if d[1].passed}


def _judge(brief: CampaignBrief, drafts: Drafts, ids: Sequence[str], tally: UsageTally) -> dict[str, tuple[float, str]]:
    try:
        return judge_messages(brief, [drafts[i][0] for i in ids], tally=tally)
    except Exception as e:  # the judge is advisory; an outage must not sink a plan
        log.warning("judge unavailable: %s", e)
        return {}


def generate_comm_plan(
    brief: CampaignBrief,
    *,
    model: str | None = None,
    with_judge: bool = True,
    max_repairs: int = 2,
    variants_per_message: int = 2,
    audience_variants: list[str] | None = None,
    prior_plan: CommPlan | None = None,
    quality_bar: float = QUALITY_BAR,
    polish_rounds: int = POLISH_ROUNDS,
    progress: Callable[[str], None] = lambda s: None,
    guardrails: Guardrails | None = None,
) -> CommPlan:
    model = model or COPY_MODEL
    g = guardrails or load_guardrails()
    started, tally = time.monotonic(), UsageTally()
    avoid = prior_lines(prior_plan)
    system, art_system = plan_system(brief, avoid, g), creative_system(brief, avoid, g)
    check = _check(brief, {_norm(a) for a in avoid}, g)
    kw = dict(model=model, tally=tally, check=check, guardrails=g)
    by_channel: dict[Channel, list[Stage]] = defaultdict(list)
    for stage in brief.stages:
        for channel in stage.channels:
            by_channel[channel].append(stage)
    slots = plan_creative_slots(brief, variants_per_message, audience_variants or ["core"])
    stage_of = {s.key: s for s in brief.stages}
    progress(f"Writing {len(by_channel)} channel journeys and {len(slots)} creative sets with {model}")
    wrote = _WriteProgress(sum(len(v) for v in by_channel.values()), progress)

    def creative_wave(mids: list[str], after: Future | None = None) -> list[tuple[list[Creative], dict[str, ValidationReport]]]:
        taken = frozenset(cc.headline for cs, _ in (after.result() if after else []) for c in cs
                          for cc in (c.copy_th, c.copy_en) if cc)
        return fan_out(lambda mid: _creatives(brief, art_system, stage_of[mid.split("-", 1)[1]], slots[mid], model=model,
                                              tally=tally, max_repairs=max_repairs, taken=taken, guardrails=g), mids)

    # A stage's MMS and PNS creatives share concepts, so PNS copy is written second, told the MMS headlines.
    mms_stages = {mid.split("-", 1)[1] for mid in slots if mid.startswith("MMS-")}
    second = [mid for mid in slots if mid.startswith("PNS-") and mid.split("-", 1)[1] in mms_stages]
    first = [mid for mid in slots if mid not in second]
    with ContextPool(max_workers=len(by_channel) + 2) as pool:
        first_wave = pool.submit(creative_wave, first)
        second_wave = pool.submit(creative_wave, second, first_wave)
        journey_jobs = [pool.submit(_write_channel, brief, system, channel, stages, max_repairs=max_repairs,
                                    on_done=wrote, **kw) for channel, stages in by_channel.items()]
        drafts: Drafts = {mid: d for job in journey_jobs for mid, d in job.result().items()}
        progress("Writing creative copy")
        creative_sets = first_wave.result() + second_wave.result()
    reports: dict[str, ValidationReport] = {k: v for _, r in creative_sets for k, v in r.items()}
    creatives = sorted((c for cs, _ in creative_sets for c in cs), key=lambda c: (c.channel, c.variant))
    creatives = _dedupe_headlines(brief, art_system, creatives, reports, slots, model=model, tally=tally,
                                  max_repairs=max_repairs, guardrails=g)
    order = [message_id(s, c) for s in brief.stages for c in s.channels if message_id(s, c) in drafts]

    verdicts: dict[str, tuple[float, str]] = {}
    if with_judge:
        progress("Judging the plan")
        verdicts = _judge(brief, drafts, order, tally)
    for _ in range(polish_rounds if with_judge else 0):
        notes = {m: f"  - [J {s:.1f}] {n}" for m, (s, n) in verdicts.items() if s < quality_bar and n}
        for i in validator.validate_plan(brief, [drafts[m][0] for m in order]):
            mid = i.message.split(" ", 1)[0]
            if i.rule == "P" and mid in drafts:
                notes[mid] = (notes.get(mid, "") + f"\n  - [P] {i.message}").lstrip("\n")
        if not notes:
            break
        progress(f"Polishing {len(notes)} messages")
        polished = _polish(brief, system, drafts, notes, **kw)
        for mid, verdict in _judge(brief, polished, list(polished), tally).items():
            before = verdicts.get(mid, (0.0, ""))[0]
            if verdict[0] > before or not drafts[mid][1].passed or (verdict[0] >= before >= quality_bar):
                drafts[mid], verdicts[mid] = polished[mid], verdict
    for mid in order:
        report = drafts[mid][1]
        if mid in verdicts:
            report = with_judgement(report, *verdicts[mid])
        elif with_judge:
            report = report.model_copy(update={"issues": report.issues + [Issue(severity="info", rule="J",
                                                                                message="Judge unavailable")]})
        reports[mid] = report
    messages = [drafts[m][0] for m in order]
    reports["PLAN"] = validator.plan_report(brief, messages, creatives)
    log.info("plan %s with %s: %s, %.1fs", brief.brief_id, model, tally, time.monotonic() - started)
    return CommPlan(brief_id=brief.brief_id, messages=messages, reports=reports, creatives=creatives, model=model,
                    generated_at=datetime.now(timezone.utc), usage=tally.usage())


def regenerate_message(
    brief: CampaignBrief,
    message_id_: str,
    feedback: str,
    *,
    model: str | None = None,
    prior: MessageCopy | None = None,
    with_judge: bool = True,
    max_repairs: int = 2,
    guardrails: Guardrails | None = None,
) -> tuple[MessageCopy, ValidationReport]:
    by_id = {message_id(s, c): (s, c) for s in brief.stages for c in s.channels}
    if message_id_ not in by_id:
        raise ValueError(f"{message_id_!r} is not a message of brief {brief.brief_id}; expected one of {sorted(by_id)}")
    stage, channel = by_id[message_id_]
    tally, request = UsageTally(), feedback.strip() or None
    revise = {stage.key: (prior, f"  - Editor request: {request}")} if prior is not None and request else None
    g = guardrails or load_guardrails()
    drafts = _write_channel(brief, plan_system(brief, guardrails=g), channel, [stage], model=model or COPY_MODEL,
                            tally=tally, check=_check(brief, set(), g), max_repairs=max_repairs, revise=revise,
                            request=None if revise else request, guardrails=g)
    if message_id_ not in drafts:
        raise RuntimeError(f"the model returned no draft for {message_id_}")
    msg, report = drafts[message_id_]
    verdict = _judge(brief, drafts, [message_id_], tally).get(message_id_) if with_judge else None
    log.info("regenerate %s: %s", message_id_, tally)
    return msg, with_judgement(report, *verdict) if verdict else report
