"""Rules that keep the agent away from briefs it did not create.

Pure logic with no network calls, so tests/test_campaign_agent.py can cover it offline.

The rules:
- list_briefs must run before any write, so the guard knows which brief ids already exist.
- create_campaigns_from_offers drops offer x segment pairs whose brief id already exists. Campaign Studio derives
  the id from the pair, and a second import overwrites an `imported` or `needs_facts` brief.
- generate_comm_plan only runs on briefs this agent created, never with replace=true, and never on a brief that
  already has a plan.
- request_review only comments on briefs this agent created.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

CREATE_TOOLS = frozenset({"create_campaigns_from_offers", "draft_brief"})


class GuardError(Exception):
    """The tool call breaks a guard rule. The message goes back to the model as the tool result."""


def brief_id_for(offer_code: str, segment_code: str) -> str:
    """Same id Campaign Studio gives a catalog brief (app/campaign_core/offers.py brief_id_for)."""
    slug = re.sub(r"[^a-z0-9]+", "-", f"{offer_code}-{segment_code}".lower()).strip("-")[:48].rstrip("-")
    digest = hashlib.sha1(f"{offer_code}||{segment_code}".encode()).hexdigest()[:6]
    return f"cat-{slug}-{digest}"


@dataclass
class BriefGuard:
    """Tracks which briefs existed before the run and which ones this agent created.

    `carried` holds brief ids this agent created in an earlier turn of the same conversation, passed back through
    custom_inputs.created_brief_ids. The tool layer also checks that a brief has no plan before generating, so a
    wrong carried id cannot overwrite someone's plan.
    """

    carried: set[str] = field(default_factory=set)
    existing: set[str] | None = None
    created: set[str] = field(default_factory=set)
    draft_runs: set[str] = field(default_factory=set)

    def owned(self) -> set[str]:
        return self.created | self.carried

    def load_snapshot(self, briefs: list[dict[str, Any]]) -> None:
        if self.existing is None:
            self.existing = {b["brief_id"] for b in briefs} - self.owned()

    def check(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        """Returns the arguments to send, possibly narrowed, or raises GuardError."""
        if tool in CREATE_TOOLS and self.existing is None:
            raise GuardError("Call list_briefs first so existing briefs are known before creating anything.")
        if tool == "create_campaigns_from_offers":
            return self._check_create(args)
        if tool == "generate_comm_plan":
            brief_id = args.get("brief_id", "")
            if args.get("replace"):
                raise GuardError("replace=true is not allowed. The agent never overwrites a plan.")
            if brief_id not in self.owned():
                raise GuardError(f"{brief_id} was not created by this agent. Generation is only allowed on briefs "
                                 f"this agent created: {sorted(self.owned()) or 'none yet'}.")
            return {**args, "replace": False}
        if tool == "request_review":
            if args.get("brief_id") not in self.owned():
                raise GuardError(f"{args.get('brief_id')} was not created by this agent; it only comments on its own briefs.")
        return args

    def _check_create(self, args: dict[str, Any]) -> dict[str, Any]:
        keys = args.get("offer_keys") or []
        assert self.existing is not None
        keep, dropped = [], []
        for k in keys:
            bid = brief_id_for(k.get("offer_code", ""), k.get("segment_code", ""))
            (dropped if bid in self.existing else keep).append(k)
        if not keep:
            raise GuardError("Every requested offer x segment already has a brief in Campaign Studio "
                             f"({[brief_id_for(k['offer_code'], k['segment_code']) for k in dropped]}). "
                             "Pick a pair with no brief yet; the agent does not overwrite existing briefs.")
        return {**args, "offer_keys": keep}

    def check_no_plan(self, brief_id: str, plan_exists: bool) -> None:
        if plan_exists:
            raise GuardError(f"{brief_id} already has a comm plan. The agent does not regenerate existing plans.")

    def record(self, tool: str, args: dict[str, Any], result: Any) -> None:
        """Updates the created set from a successful tool result."""
        if tool == "list_briefs" and isinstance(result, list):
            self.load_snapshot(result)
        elif tool == "create_campaigns_from_offers" and isinstance(result, dict):
            for b in result.get("created", []):
                if self.existing is not None and b["brief_id"] not in self.existing:
                    self.created.add(b["brief_id"])
        elif tool == "draft_brief" and isinstance(result, dict) and result.get("run_id"):
            self.draft_runs.add(result["run_id"])
        elif tool == "get_run" and isinstance(result, dict):
            if result.get("run_id") in self.draft_runs and result.get("status") == "done":
                bid = (result.get("result") or {}).get("brief_id")
                if bid and self.existing is not None and bid not in self.existing:
                    self.created.add(bid)
