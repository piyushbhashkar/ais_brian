import json
import logging
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from campaign_core.models import CampaignBrief  # noqa: E402
from campaign_core.pipeline import generate_comm_plan, regenerate_message  # noqa: E402

live = pytest.mark.skipif(os.getenv("LIVE") != "1", reason="set LIVE=1 to call Databricks serving endpoints")
MODEL = os.getenv("PIPELINE_TEST_MODEL", "databricks-claude-sonnet-5-5")


def _brief(brief_id: str) -> CampaignBrief:
    briefs = json.loads((ROOT / "data" / "sample_briefs.json").read_text(encoding="utf-8"))
    return CampaignBrief.model_validate(next(b for b in briefs if b["brief_id"] == brief_id))


@live
def test_segment3_plan_passes_after_repairs(caplog):
    brief = _brief("postpaid-seg3-399")
    caplog.set_level(logging.INFO, logger="campaign_core.pipeline")
    started = time.monotonic()
    plan = generate_comm_plan(brief, model=MODEL, progress=lambda s: print("progress:", s, flush=True))
    elapsed = time.monotonic() - started

    expected = {f"{c}-{s.key}" for s in brief.stages for c in s.channels}
    assert set(plan.reports) >= expected | {"PLAN"}
    assert {m.message_id for m in plan.messages} == expected
    failed = {k: [i.message for i in r.issues if i.severity == "error"] for k, r in plan.reports.items() if not r.passed}
    repaired = [r.getMessage() for r in caplog.records if " after 0 repair" not in r.getMessage()]
    scores = {m.message_id: plan.reports[m.message_id].judge_score for m in plan.messages}
    print(f"\nwall {elapsed:.1f}s, {len(plan.messages)} messages, {len(plan.creatives)} creatives, model {MODEL}")
    print("needed repair:", *repaired, sep="\n  ")
    print("judge scores:", scores)
    out = Path(os.getenv("PIPELINE_TEST_OUT", "/tmp/ais_plan_seg3.json"))
    out.write_text(plan.model_dump_json(indent=1), encoding="utf-8")
    print("plan written to", out)

    assert not failed, failed
    for m in plan.messages:
        assert m.body_th and m.body_en
        assert (m.header_th is None) == (m.channel == "SMS")
    per_channel = {}
    for c in plan.creatives:
        per_channel.setdefault(c.channel, []).append(c.variant)
        assert c.copy_th and c.copy_en
        assert c.file_stem == f"{c.channel}_{brief.offer.plan_code}_V{c.variant}"
    for variants in per_channel.values():
        assert sorted(variants) == list(range(1, len(variants) + 1))
    mms_pns = [m for m in plan.messages if m.channel != "SMS"]
    assert len(plan.creatives) == 2 * len(mms_pns)
    for m in mms_pns:
        mine = [c for c in plan.creatives if c.message_id == m.message_id]
        assert len({c.template for c in mine}) == len(mine)
        assert len({c.copy_en.headline for c in mine}) == len(mine), "each concept gets its own headline"
    assert len({c.copy_en.hero_value for c in plan.creatives}) > 1, "hero varies by stage"
    assert "PLAN" in plan.reports and all(i.severity != "error" for i in plan.reports["PLAN"].issues)


@live
def test_regenerate_applies_feedback():
    brief = _brief("postpaid-seg3-399")
    msg, report = regenerate_message(brief, "PNS-S5", "Make the header mention that only a few days are left.", model=MODEL)
    assert msg.message_id == "PNS-S5"
    assert report.passed, report.issues
