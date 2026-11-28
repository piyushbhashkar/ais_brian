"""Content contract for CustomerLake Campaign Agents, Braze and other audience tools (docs/ACTIVATION_CONTRACT.md):
the rows of the Unity Catalog view campaign_studio.content_activation (scripts/setup_activation.sql) for one approved
brief, one row per message x creative x language. With STORAGE=local the rows are built in Python with the same
columns and rules as the view."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException

from campaign_core.storage import FQ, DeltaStore, StorageError

router = APIRouter()

VIEW = f"{FQ}.content_activation"
AUDIENCE_VIEW = f"{FQ}.audience_content"
ACTIVATION_STATUSES = ("approved", "exported")
MERGE_TAG = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
OFFSET = re.compile(r"D(\d+)(?:\+(\d+))?")
TEXT_SLOT = "text"
# The braze rows that scripts/setup_activation.sql seeds into merge_variable_map; tests/test_activation.py keeps them equal.
BRAZE_TAGS = {"first_name": "{{${first_name}}}"}


def send_date(launch: date, offset: str) -> date | None:
    """D1 is the launch date, D0 the day before, D1+5 five days after launch."""
    m = OFFSET.fullmatch(offset)
    return launch + timedelta(days=int(m[1]) - 1 + int(m[2] or 0)) if m else None


def normalize_tags(text: str | None) -> str | None:
    return MERGE_TAG.sub(r"{{\1}}", text) if text else text


def merge_variables(*texts: str | None) -> list[str]:
    return list(dict.fromkeys(MERGE_TAG.findall(" ".join(t for t in texts if t))))


def braze_tag(variable: str) -> str:
    return BRAZE_TAGS.get(variable, "{{custom_attribute.${" + variable + "}}}")


def to_braze(text: str | None, variables: list[str]) -> str | None:
    for v in variables:
        text = text.replace("{{" + v + "}}", braze_tag(v)) if text else text
    return text


def creative_slot(creative) -> str:
    suffix = "" if creative.audience_variant == "core" else f"_{creative.audience_variant}"
    return f"{creative.channel.lower()}_v{creative.variant}{suffix}"


def content_key(brief_id: str, message_id: str, slot: str, language: str) -> str:
    return ":".join((brief_id, message_id, slot, language))


def local_rows(brief, plan, rendered: dict[str, dict[str, str]], approval: dict[str, str | None]) -> list[dict]:
    catalog = brief.catalog
    rows = []
    for m in plan.messages:
        creatives = [c for c in plan.creatives if c.message_id == m.message_id] or [None]
        sent = send_date(brief.launch_date, m.send_offset)
        for lang in ("th", "en"):
            header = normalize_tags(getattr(m, f"header_{lang}"))
            body = normalize_tags(getattr(m, f"body_{lang}"))
            variables = merge_variables(header, body)
            for c in creatives:
                slot = creative_slot(c) if c else TEXT_SLOT
                rows.append({
                    "content_key": content_key(brief.brief_id, m.message_id, slot, lang),
                    "brief_id": brief.brief_id, "campaign_name": brief.campaign_name,
                    "offer_code": catalog.offer_code if catalog else brief.offer.plan_code,
                    "segment_code": catalog.segment_code if catalog else None,
                    "granularity": catalog.granularity if catalog else None,
                    "message_id": m.message_id, "channel": m.channel, "stage_key": m.stage_key,
                    "send_offset": m.send_offset, "send_date": sent.isoformat() if sent else None,
                    "offer_end_date": brief.offer.offer_end_date.isoformat(), "language": lang,
                    "creative_slot": slot, "variant": c.variant if c else None,
                    "audience_variant": c.audience_variant if c else None,
                    "header": header, "body": body,
                    "header_braze": to_braze(header, variables), "body_braze": to_braze(body, variables),
                    "merge_variables": variables, "cta_ussd": brief.offer.ussd, "action_link": brief.offer.action_link,
                    "creative_id": c.creative_id if c else None,
                    "creative_volume_path": rendered.get(c.creative_id, {}).get(lang) if c else None,
                    "creative_asset_url": None,
                    "status": brief.status, **approval, "updated_at": None,
                })
    return rows


def _local_pack_rows(main, brief) -> list[dict]:
    from routes_workflow import latest_approval

    plan = main._cached_plan(brief.brief_id)
    if plan is None:
        return []
    store = main.get_store()
    rendered = store.rendered_map(brief.brief_id)
    return local_rows(brief, plan, rendered, latest_approval(brief.brief_id))


def _view_rows(store, brief_id: str) -> list[dict]:
    rows = store.query(f"SELECT * FROM {VIEW} WHERE brief_id = :b "
                       "ORDER BY send_date, stage_key, channel, message_id, creative_slot, language", {"b": brief_id})
    for r in rows:
        if isinstance(r.get("merge_variables"), str):
            r["merge_variables"] = json.loads(r["merge_variables"])
        if r.get("variant") is not None:
            r["variant"] = int(r["variant"])
    return rows


def activation_pack(brief_id: str) -> dict[str, Any]:
    import app as main

    brief = main._brief(brief_id)
    if brief.status not in ACTIVATION_STATUSES:
        raise HTTPException(409, f"brief {brief_id} is {brief.status}; a reviewer must approve it in Campaign Studio "
                                 "before it can be activated")
    store = main.get_store()
    try:
        rows = _view_rows(store, brief_id) if isinstance(store, DeltaStore) else _local_pack_rows(main, brief)
    except StorageError as exc:
        raise HTTPException(503, f"{VIEW} is not readable: {exc}")
    variables = sorted({v for r in rows for v in r["merge_variables"]})
    segment = next((r["segment_code"] for r in rows if r["segment_code"]), None)
    return {
        "brief_id": brief_id, "status": brief.status, "view": VIEW, "audience_view": AUDIENCE_VIEW,
        "row_count": len(rows), "segment_code": segment, "merge_variables": variables,
        "braze_tags": {v: braze_tag(v) for v in variables},
        "creatives_published": sum(1 for r in rows if r["creative_asset_url"]),
        "creatives_total": sum(1 for r in rows if r["creative_id"]),
        "rows": rows,
        "sql": f"SELECT * FROM {VIEW} WHERE brief_id = '{brief_id}'",
        "audience_sql": f"SELECT * FROM {AUDIENCE_VIEW} WHERE brief_id = '{brief_id}'",
        "mcp_call": {"tool": "get_activation_pack", "arguments": {"brief_id": brief_id}},
    }


@router.get("/api/campaigns/{brief_id}/activation")
def get_activation(brief_id: str):
    return activation_pack(brief_id)
