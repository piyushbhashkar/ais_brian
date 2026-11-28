from __future__ import annotations

import base64
import json
import os
import re
from typing import Literal, get_args

from pydantic import BaseModel

from .llm import get_client
from .facts import build_fact_sheet
from .models import CampaignBrief, Creative, CreativeCopy, CreativeQAFinding, Issue, Language

BlockRole = Literal["headline", "hero", "badge", "price", "benefit", "footer", "cta", "other"]


class TextBlock(BaseModel):
    role: BlockRole
    text: str


class ExtractedText(BaseModel):
    language: str
    blocks: list[TextBlock]
    full_text: str


EXTRACT_PROMPT = """You are an OCR transcriber for telecom marketing creatives (AIS, Thailand).
Transcribe EVERY piece of text visible on the image, exactly as printed. Do not correct spelling,
grammar, numbers or dates, even if they look wrong. Thai must be character-exact, including tone marks
(่ ้ ๊ ๋), vowels above/below (ิ ี ึ ื ุ ู ั ็ ์) and abbreviations like "บ." or "ต.ค.". Keep units and
punctuation as printed (GB, Mbps, THB, *, #, /, parentheses). Include small print, badges and button labels.
Skip the AIS / AIS 5G corner logo and social-app icons. Do transcribe partner or product names shown as
wordmarks inside offer text (for example "ReelShort"), since they are part of the offer.

Return only JSON with this shape:
{"language": "th" | "en" | "bilingual",
 "blocks": [{"role": "headline|hero|badge|price|benefit|footer|cta|other", "text": "..."}]}
Roles: headline = main title lines; hero = the big featured value (e.g. "3GB" with its validity);
badge = small pill/tag text; price = any price line; benefit = data/speed/voice benefit lines;
footer = end date, terms, small print; cta = button or USSD instruction; other = anything else.
List blocks top-to-bottom, left-to-right. One block per visually separate text group.
language: "th" when the sentences are Thai (Latin tokens like 5G, GB, VAT, ReelShort do not count as English),
"en" when they are English, "bilingual" only when full sentences in both languages appear."""


def _mime(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    raise ValueError("creative must be PNG or JPEG")


def _parse_json(raw: str) -> dict:
    match = re.search(r"\{.*\}", raw, re.S)
    if not match:
        raise ValueError(f"vision model returned no JSON: {raw[:200]!r}")
    return json.loads(match.group(0))


def extract_text(png_or_jpg: bytes, *, model: str | None = None) -> dict:
    model = model or os.getenv("VISION_MODEL", "databricks-gemini-3-8-flash")
    data_url = f"data:{_mime(png_or_jpg)};base64,{base64.b64encode(png_or_jpg).decode()}"
    response = get_client().chat.completions.create(
        model=model,
        max_tokens=4000,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": EXTRACT_PROMPT},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
    )
    content = response.choices[0].message.content
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    parsed = _parse_json(content)
    roles = get_args(BlockRole)
    blocks = [
        TextBlock(role=b.get("role") if b.get("role") in roles else "other", text=b["text"].strip())
        for b in parsed.get("blocks", [])
        if str(b.get("text", "")).strip()
    ]
    return ExtractedText(
        language=parsed.get("language", "unknown"),
        blocks=blocks,
        full_text="\n".join(b.text for b in blocks),
    ).model_dump()


def language_from_file_name(file_name: str) -> Language | None:
    stem = os.path.splitext(os.path.basename(file_name))[0].upper()
    if stem.endswith("_TH"):
        return "th"
    if stem.endswith("_EN"):
        return "en"
    return None


RepairKind = Literal["copy_mismatch", "render_clipped", "ocr_noise", "needs_human"]
_MENTION = re.compile(r"'([^']+)'")
_COPY_RULES = {"R13", "R7", "R5", "R12", "R14", "G1"}


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text).lower()


def _expected(finding: Issue, brief: CampaignBrief, language: Language | None) -> str | None:
    fs = build_fact_sheet(brief.offer)
    m = finding.message
    if m.startswith("USSD"):
        return fs.ussd
    if m.startswith("Link"):
        return fs.link
    if "date" in m.lower():
        return fs.end_date_en if language == "en" else fs.end_date_th
    if m.startswith("Price"):
        return ", ".join(f"THB {p:g}" for p in sorted(fs.allowed("thb")))
    return None


def classify(finding: Issue, brief: CampaignBrief, creative: Creative | None) -> dict:
    """What the UI can do about one on-image finding without a person: regenerate a copy field (copy_mismatch),
    re-render because the copy is right but the image lost it (render_clipped), drop it because the copy is right
    and the vision model misread it (ocr_noise), or ask a reviewer (needs_human)."""
    language = finding.language
    expected = _expected(finding, brief, language)
    missing = finding.message.startswith("No offer end date")
    mention = None if missing else _MENTION.search(finding.message)
    found = mention.group(1) if mention else None
    out: dict = {"kind": "needs_human"}
    if expected:
        out["expected"] = expected
    if found:
        out["found"] = found
    if finding.severity == "info":
        return {**out, "kind": "ocr_noise"}
    copy: CreativeCopy | None = None
    if creative is not None:
        copy = creative.copy_th if language == "th" else creative.copy_en if language == "en" else (creative.copy_th or creative.copy_en)
    if copy is None or finding.rule not in _COPY_RULES:
        return out
    from .validator import _on_image_fields

    fields = _on_image_fields(copy)
    if missing:
        field = finding.field or "footer"
        if expected and _squash(expected) in _squash(fields.get(field, "")):
            return {**out, "kind": "render_clipped", "field": field}
        return {**out, "kind": "copy_mismatch", "field": field}
    if found:
        field = next((name for name, text in fields.items() if _squash(found) in _squash(text)), None)
        if field:
            return {**out, "kind": "copy_mismatch", "field": field}
        return {**out, "kind": "ocr_noise"}
    if finding.field in fields:
        return {**out, "kind": "copy_mismatch", "field": finding.field}
    return out


class RepairedQAFinding(CreativeQAFinding):
    """A QA finding plus, per report issue (same order), what the UI can do about it."""
    creative_id: str | None = None
    repair: list[dict]


def repair_finding(finding: CreativeQAFinding, brief: CampaignBrief, creative: Creative | None) -> RepairedQAFinding:
    return RepairedQAFinding(**finding.model_dump(), creative_id=creative.creative_id if creative else None,
                             repair=[classify(i, brief, creative) for i in finding.report.issues])


def _creative_for(brief: CampaignBrief, file_name: str) -> Creative | None:
    from .storage import StorageError, get_store

    stem = re.sub(r"_(TH|EN|BI)$", "", os.path.splitext(os.path.basename(file_name))[0], flags=re.I)
    try:
        plan = get_store().load_plan(brief.brief_id)
    except StorageError:
        return None
    return next((c for c in plan.creatives if c.file_stem == stem), None) if plan else None


def qa_creative(brief: CampaignBrief, image_bytes: bytes, file_name: str,
                creative: Creative | None = None) -> RepairedQAFinding:
    from .validator import validate_extracted_creative_text

    extracted = extract_text(image_bytes)
    language = language_from_file_name(file_name)
    if language is None and extracted["language"] in ("th", "en"):
        language = extracted["language"]
    report = validate_extracted_creative_text(brief, extracted["full_text"], language)
    finding = CreativeQAFinding(
        file_name=file_name,
        language=language,
        extracted_text=extracted["full_text"],
        report=report,
    )
    return repair_finding(finding, brief, creative or _creative_for(brief, file_name))
