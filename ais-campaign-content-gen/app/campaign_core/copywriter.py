from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel

from .guardrails import Guardrails
from .llm import UsageTally, chat_json
from .models import CampaignBrief, Channel, CreativeCopy, Language, MessageCopy, Stage
from .prompts import CreativeSlot, creative_set_prompt, hero_spec, journey_prompt


class StageDraft(BaseModel):
    stage_key: str
    header_th: str | None
    body_th: str
    header_en: str | None
    body_en: str


class JourneyDraft(BaseModel):
    messages: list[StageDraft]


class VariantDraft(BaseModel):
    variant: int
    th: CreativeCopy
    en: CreativeCopy


class CreativeSetDraft(BaseModel):
    variants: list[VariantDraft]


def message_id(stage: Stage, channel: Channel) -> str:
    return f"{channel}-{stage.key}"


def generate_journey(
    brief: CampaignBrief,
    system: str,
    channel: Channel,
    stages: Sequence[Stage],
    *,
    model: str,
    tally: UsageTally | None = None,
    revise: dict[str, tuple[MessageCopy, str]] | None = None,
    request: str | None = None,
    guardrails: Guardrails | None = None,
) -> dict[str, MessageCopy]:
    """One call writes this channel's messages for the given stages, keyed by message id. Missing stages are absent."""
    by_key = {s.key: s for s in stages}
    draft = chat_json(model, system, journey_prompt(brief, channel, list(by_key), revise, request, guardrails), JourneyDraft,
                      tally=tally)
    out: dict[str, MessageCopy] = {}
    for d in draft.messages:
        stage = by_key.get(d.stage_key)
        if stage is None:
            continue
        has_header = channel != "SMS"
        out[message_id(stage, channel)] = MessageCopy(
            message_id=message_id(stage, channel), channel=channel, stage_key=stage.key, send_offset=stage.send_offset,
            tone=stage.tone, header_th=(d.header_th or None) if has_header else None, body_th=d.body_th.strip(),
            header_en=(d.header_en or None) if has_header else None, body_en=d.body_en.strip(),
        )
    return out


def generate_creative_set(
    brief: CampaignBrief,
    system: str,
    stage: Stage,
    slots: Sequence[CreativeSlot],
    *,
    model: str,
    tally: UsageTally | None = None,
    revise: dict[int, str] | None = None,
    taken: Sequence[str] = (),
) -> dict[int, dict[Language, CreativeCopy]]:
    """One call writes TH and EN copy for every variant slot of one message, keyed by variant number."""
    by_variant = {s.variant: s for s in slots}
    draft = chat_json(model, system, creative_set_prompt(brief, stage, slots, revise, taken), CreativeSetDraft, tally=tally)
    out: dict[int, dict[Language, CreativeCopy]] = {}
    for v in draft.variants:
        slot = by_variant.get(v.variant)
        if slot is None:
            continue
        copies: dict[Language, CreativeCopy] = {}
        for lang, d in (("th", v.th), ("en", v.en)):
            fields = {k: val.strip() for k, val in d.model_dump(exclude={"language"}).items()}
            hero = hero_spec(brief, stage, slot.hero, lang)
            if hero:
                fields["hero_value"], fields["hero_unit"] = hero
            copies[lang] = CreativeCopy(language=lang, **fields)
        out[v.variant] = copies
    return out
