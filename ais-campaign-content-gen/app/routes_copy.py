"""Copy routes: regenerate one on-image text field of a creative, keeping every other component (Deloitte row 8)."""
from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

EditableField = Literal["headline", "subheadline", "badge", "price_main", "price_sub", "benefit_main", "benefit_sub",
                        "footer", "cta"]
MAX_REPAIRS = 2


class RegenerateFieldRequest(BaseModel):
    field: EditableField
    language: Literal["th", "en"]
    note: str | None = None


class FieldDraft(BaseModel):
    value: str


def _prompt(cc, field: str, note: str | None, issues: list[str], channel: str) -> str:
    current = cc.model_dump(exclude={"language"})
    parts = [
        f"Rewrite ONLY the '{field}' field of this {channel} creative, in {'THAI' if cc.language == 'th' else 'ENGLISH'}. "
        "Every other field stays exactly as it is, so do not repeat a price or wording another field already shows.",
        "Current on-image copy:\n" + json.dumps(current, ensure_ascii=False, indent=1),
    ]
    if note:
        parts.append(f"EDITOR REQUEST: {note}")
    if issues:
        parts.append("Fix these issues:\n" + "\n".join(f"- {i}" for i in issues))
    parts.append('Return JSON {"value": "<the new text for this one field>"}.')
    return "\n\n".join(parts)


@router.post("/api/creatives/{creative_id}/regenerate-field")
def regenerate_field(creative_id: str, req: RegenerateFieldRequest):
    import app as main
    from campaign_core import validator
    from campaign_core.guardrails import load_guardrails
    from campaign_core.llm import COPY_MODEL, chat_json
    from campaign_core.prompts import creative_system

    creative = main._find_creative(creative_id)
    brief = main._brief(creative.brief_id)
    attr = f"copy_{req.language}"
    cc = getattr(creative, attr)
    if cc is None:
        raise HTTPException(400, f"creative {creative_id} has no {req.language} copy")
    g = load_guardrails()
    system = creative_system(brief, guardrails=g)

    def check(candidate):
        copies = [candidate if lang == req.language else getattr(creative, f"copy_{lang}") for lang in ("th", "en")]
        return validator.validate_creative_languages(brief, copies, creative.channel, guardrails=g)

    issues: list[str] = []
    best = None
    for _ in range(MAX_REPAIRS + 1):
        draft = chat_json(COPY_MODEL, system, _prompt(cc, req.field, req.note, issues, creative.channel), FieldDraft)
        candidate = cc.model_copy(update={req.field: draft.value.strip()})
        report = check(candidate)
        mine = [i for i in report.issues if i.severity == "error" and i.language == req.language
                and i.field in (req.field, None)]
        best = (candidate, report)
        if not mine:
            break
        issues = [f"[{i.rule}] {i.message}" for i in mine]
    candidate, report = best
    updated = creative.model_copy(update={attr: candidate})
    main._put_creative(updated)
    return {"creative_id": creative_id, "field": req.field, "language": req.language,
            "value": getattr(candidate, req.field), "report": report.model_dump(mode="json")}
