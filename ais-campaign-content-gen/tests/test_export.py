import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from openpyxl import load_workbook  # noqa: E402

from campaign_core.export_xlsx import build_workbook  # noqa: E402
from campaign_core.models import (  # noqa: E402
    CampaignBrief,
    CommPlan,
    Creative,
    CreativeCopy,
    Issue,
    MessageCopy,
    ValidationReport,
)


def sample_brief(product_line: str = "prepaid") -> CampaignBrief:
    briefs = json.loads((ROOT / "data" / "sample_briefs.json").read_text(encoding="utf-8"))
    return next(CampaignBrief.model_validate(b) for b in briefs if b["offer"]["product_line"] == product_line)


def make_plan(brief: CampaignBrief, tag: str = "v1") -> CommPlan:
    messages, reports, creatives = [], {}, []
    for stage in brief.stages:
        for ch in stage.channels:
            mid = f"{ch}-{stage.key}"
            messages.append(MessageCopy(
                message_id=mid, channel=ch, stage_key=stage.key, send_offset=stage.send_offset, tone=stage.tone,
                header_th=None if ch == "SMS" else f"หัวข้อ {mid}", body_th=f"ข้อความ {mid} {tag}",
                header_en=None if ch == "SMS" else f"Header {mid}", body_en=f"Body {mid} {tag}",
            ))
            reports[mid] = ValidationReport(passed=True, issues=[], judge_score=8.5, judge_notes="clear")
            if ch != "SMS":
                creatives.append(Creative(
                    creative_id=f"{brief.brief_id}-{mid}-V1", brief_id=brief.brief_id, message_id=mid, channel=ch,
                    variant=1, template="hero_stat", theme="sky",
                    copy_th=CreativeCopy(language="th", headline="h", subheadline="s", hero_value="3GB",
                                         hero_unit="30 วัน", badge="b", price_main="p", price_sub="ps",
                                         benefit_main="bm", benefit_sub="bs", footer="f", cta="c"),
                    copy_en=None, background_path=None, scene_prompt="",
                    file_stem=f"{ch}_{brief.offer.plan_code}_V1",
                ))
    first = messages[0].message_id
    reports[first] = ValidationReport(passed=False, judge_score=4.0, issues=[
        Issue(severity="error", rule="R5", message="VAT phrase missing beside price", language="th"),
    ])
    return CommPlan(brief_id=brief.brief_id, messages=messages, reports=reports, creatives=creatives,
                    model="fake-model", generated_at=datetime(2026, 11, 20, tzinfo=timezone.utc))


def _rows(ws):
    return list(ws.iter_rows(values_only=True))


def test_workbook_mirrors_deloitte_layout():
    brief = sample_brief("prepaid")
    plan = make_plan(brief)
    wb = load_workbook(io.BytesIO(build_workbook(brief, plan)))

    assert wb.sheetnames == ["Element Checklist", "Scheduled_SMS_MMS", "Scheduled_PNS", "Validation"]

    sms = _rows(wb["Scheduled_SMS_MMS"])
    labels = [r[0] for r in sms]
    assert labels[:3] == ["Campaign Name", "Launch Date", "Channel"]
    assert sms[0][1] == brief.campaign_name
    assert sms[2][1:3] == ("SMS", "MMS")
    for label in ("Current Proposition", "Target Main Pack Plan", "USSD", "MMS Action Link"):
        assert label in labels
    assert sms[labels.index("Target Main Pack Plan")][1] == brief.offer.plan_code
    assert sms[labels.index("USSD")][1] == (brief.offer.ussd or "TBC")

    header_idx = labels.index("Message")
    assert sms[header_idx][:10] == ("Message", "Send Time", "Tone / Objective", "Header TH", "Body TH", "Header EN",
                                     "Body EN", "MMS File Name - TH", "MMS File Name - EN", "MMS Action Link")
    body = sms[header_idx + 1:]
    expected = [m.message_id for m in plan.messages if m.channel in ("SMS", "MMS")]
    assert [r[0] for r in body] == expected
    mms_row = next(r for r in body if r[0].startswith("MMS"))
    assert mms_row[7] == f"MMS_{brief.offer.plan_code}_V1_TH.png"
    sms_row = next(r for r in body if r[0].startswith("SMS"))
    assert sms_row[3] == "-" and sms_row[4].startswith("ข้อความ")

    pns = _rows(wb["Scheduled_PNS"])
    pns_labels = [r[0] for r in pns]
    assert "USSD" not in pns_labels and "PNS Action Link" in pns_labels
    assert pns[pns_labels.index("Message")][7:9] == ("PNS Image Link", "PNS Action Link")
    assert [r[0] for r in pns[pns_labels.index("Message") + 1:]] == [
        m.message_id for m in plan.messages if m.channel == "PNS"]

    checklist = _rows(wb["Element Checklist"])
    assert checklist[0] == ("No.", "Element", "Position / Rule")
    assert [r[0] for r in checklist[1:]] == [str(i) for i in range(1, 14)]

    validation = _rows(wb["Validation"])
    assert validation[0][:5] == ("Message / Creative", "Passed", "Judge Score", "Severity", "Rule")
    failing = next(r for r in validation if r[0] == plan.messages[0].message_id)
    assert failing[1:5] == ("no", 4.0, "error", "R5")
    assert len(validation) == 1 + len(plan.messages) + len(plan.creatives)
    assert validation[-1][0] == plan.creatives[-1].creative_id and validation[-1][1] == "not validated"
