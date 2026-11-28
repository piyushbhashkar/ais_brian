"""Replacing a comm plan: the explicit-replace rule every generate path shares, and the snapshot taken first.

A brief that already has a plan is generated again only when the caller says `replace`. Before the new plan is saved,
the old one is written to the volume as plan_history/{brief_id}/{generated_at}-{digest}.json, so a replace can be undone
from the file instead of Delta time travel. The name is derived from the plan's content, so a retried replace writes
the same file again instead of a second copy.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .models import CommPlan
from .storage import now_utc, volume_path

HISTORY_DIR = "plan_history"


def summarize(plan: CommPlan) -> dict[str, Any]:
    return {"messages": len(plan.messages), "creatives": len(plan.creatives),
            "painted": sum(1 for c in plan.creatives if c.background_path),
            "generated_at": plan.generated_at.isoformat()}


class PlanExists(Exception):
    def __init__(self, plan: CommPlan):
        self.summary = summarize(plan)
        s = self.summary
        super().__init__(
            f"brief {plan.brief_id} already has a plan ({s['messages']} messages, {s['creatives']} creatives, "
            f"generated {s['generated_at']}). Pass replace=true to replace it; the current plan is saved to "
            f"plan history first.")


def require_replace(existing: CommPlan | None, replace: bool) -> None:
    if existing is not None and not replace:
        raise PlanExists(existing)


def snapshot_path(plan: CommPlan) -> str:
    body = plan.model_dump_json()
    digest = hashlib.sha256(body.encode()).hexdigest()[:10]
    stamp = plan.generated_at.strftime("%Y%m%dT%H%M%S%fZ")
    return volume_path(HISTORY_DIR, plan.brief_id, f"{stamp}-{digest}.json")


def snapshot(store, plan: CommPlan) -> str:
    """Writes the plan about to be replaced. Raises if the write fails, so the caller never saves over it."""
    path = snapshot_path(plan)
    record = {"snapshot_at": now_utc().isoformat(), "summary": summarize(plan), "plan": plan.model_dump(mode="json")}
    store.write_file(path, json.dumps(record, ensure_ascii=False).encode())
    return path


def history(store, brief_id: str) -> list[dict[str, Any]]:
    """Snapshots of a brief's replaced plans, newest plan first. GET /api/assets?path=<path> returns the full JSON."""
    rows = []
    for path in store.list_files(volume_path(HISTORY_DIR, brief_id)):
        record = json.loads(store.read_file(path))
        rows.append({"path": path, "snapshot_at": record["snapshot_at"], "model": record["plan"]["model"],
                     **record["summary"]})
    return sorted(rows, key=lambda r: r["generated_at"], reverse=True)
