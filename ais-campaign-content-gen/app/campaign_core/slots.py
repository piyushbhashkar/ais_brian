"""Fact slots: turning generated copy into template text and back into the evidence the inheritance rule reads.

`slot_text` replaces the offer's own values with {price}, {current_price}, {price_delta}, {ussd} and {end_date},
using the validator's tokenizer, so "THB 499/month" becomes "THB {price}/month". Everything else (wording, units,
other quantities, layout) stays as written and goes into the version's body_hash.
"""
from __future__ import annotations

import re
from typing import Any

from .domain import (
    CreativeQAState,
    FactSnapshot,
    ItemEvidence,
    RunEvidence,
    VersionBody,
    VersionCreative,
    VersionMessage,
    item_hashes,
)
from .models import CommPlan, Creative, CreativeCopy
from .validator import _NUM, extract_tokens

SLOT_TOKEN = re.compile(r"\{(price|current_price|price_delta|ussd|end_date)\}")
# Creative fields where a bare number is a price ("399" over "บ./เดือน").
PRICE_FIELDS = frozenset({"price_main", "price_sub", "hero_value", "badge"})
COPY_FIELDS = tuple(CreativeCopy.model_fields)


def slots_in(value: Any) -> frozenset[str]:
    if isinstance(value, str):
        return frozenset(SLOT_TOKEN.findall(value))
    if isinstance(value, dict):
        return frozenset().union(*(slots_in(v) for v in value.values())) if value else frozenset()
    if isinstance(value, list):
        return frozenset().union(*(slots_in(v) for v in value)) if value else frozenset()
    return frozenset()


def _price_slot(value: float, facts: FactSnapshot) -> str | None:
    for name, fact in (("price", facts.price), ("current_price", facts.current_price),
                       ("price_delta", None if facts.price_delta is None else abs(facts.price_delta))):
        if fact is not None and abs(value - fact) < 0.005:
            return name
    return None


def _is_end_date(token_value: tuple, facts: FactSnapshot) -> bool:
    day, month, year = token_value
    end = facts.end_date
    return (day, month) == (end.day, end.month) and year in (None, end.year, end.year + 543)


def slot_text(text: str | None, facts: FactSnapshot, price_field: bool = False) -> str | None:
    if not text:
        return text
    out = text
    for t in sorted(extract_tokens(text), key=lambda t: t.start, reverse=True):
        replacement = None
        if t.kind == "thb" or (t.kind == "bare" and price_field):
            name = _price_slot(float(t.value), facts)
            if name:
                replacement = re.sub(_NUM, "{" + name + "}", t.text, count=1)
        elif t.kind == "ussd" and facts.ussd and t.value == facts.ussd:
            replacement = "{ussd}"
        elif t.kind == "date" and _is_end_date(t.value, facts):
            replacement = "{end_date}"
        if replacement is not None:
            out = out[:t.start] + replacement + out[t.end:]
    return out


def creative_key(c: Creative) -> str:
    return f"{c.message_id}:{c.audience_variant}:{c.variant}"


def _slot_copy(copy: CreativeCopy | None, facts: FactSnapshot) -> dict[str, str] | None:
    if copy is None:
        return None
    return {f: slot_text(getattr(copy, f), facts, price_field=f in PRICE_FIELDS) for f in COPY_FIELDS}


def body_from_plan(plan: CommPlan, facts: FactSnapshot) -> VersionBody:
    messages = [VersionMessage(key=m.message_id, channel=m.channel, stage_key=m.stage_key, send_offset=m.send_offset,
                               tone=m.tone, header_th=slot_text(m.header_th, facts), body_th=slot_text(m.body_th, facts),
                               header_en=slot_text(m.header_en, facts), body_en=slot_text(m.body_en, facts))
                for m in plan.messages]
    creatives = [VersionCreative(key=creative_key(c), message_id=c.message_id, channel=c.channel, variant=c.variant,
                                 audience_variant=c.audience_variant, template=c.template, theme=c.theme,
                                 background_path=c.background_path, scene_prompt=c.scene_prompt,
                                 copy_th=_slot_copy(c.copy_th, facts), copy_en=_slot_copy(c.copy_en, facts))
                 for c in plan.creatives]
    return VersionBody(messages=messages, creatives=creatives)


def evidence_from_plan(plan: CommPlan, facts: FactSnapshot, *, check_errors: dict[str, list[str]],
                       plan_errors: list[str], segment_members: int | None) -> RunEvidence:
    """check_errors is keyed by message_id or creative_id, as the validator reports are."""
    body = body_from_plan(plan, facts)
    hashes = item_hashes(body)
    items: dict[str, ItemEvidence] = {}
    for m, vm in zip(plan.messages, body.messages):
        key = f"message:{vm.key}"
        langs = frozenset(lang for lang, text in (("th", m.body_th), ("en", m.body_en)) if text)
        items[key] = ItemEvidence(hash=hashes[key], slots=slots_in(vm.model_dump(mode="json")),
                                  check_errors=check_errors.get(m.message_id, []), languages=langs)
    for c, vc in zip(plan.creatives, body.creatives):
        key = f"creative:{vc.key}"
        langs = frozenset(lang for lang, copy in (("th", c.copy_th), ("en", c.copy_en)) if copy)
        qa = None if c.qa is None else {lang: CreativeQAState(verdict=v.verdict, errors=v.errors)
                                        for lang, v in c.qa.languages.items()}
        items[key] = ItemEvidence(hash=hashes[key], slots=slots_in(vc.model_dump(mode="json")),
                                  check_errors=check_errors.get(c.creative_id, []), languages=langs, qa=qa)
    return RunEvidence(items=items, plan_errors=plan_errors, price_direction=facts.price_direction,
                       segment_members=segment_members)
