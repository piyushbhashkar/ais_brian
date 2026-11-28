"""Comm-plan workbook in the Deloitte layout: one sheet per channel group, plus Element Checklist and Validation."""
from __future__ import annotations

import io
from dataclasses import dataclass

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from .models import CampaignBrief, CommPlan, Creative, MessageCopy

HEADER_FILL = PatternFill("solid", fgColor="B7D334")
LABEL_FONT = Font(bold=True)
WRAP = Alignment(wrap_text=True, vertical="top")


@dataclass(frozen=True)
class ChannelGroup:
    sheet: str
    channels: tuple[str, ...]
    label: str
    link_label: str
    file_columns: tuple[str, ...]


GROUPS = (
    ChannelGroup("Scheduled_SMS_MMS", ("SMS", "MMS"), "SMS & MMS", "MMS Action Link",
                 ("MMS File Name - TH", "MMS File Name - EN", "MMS Action Link")),
    ChannelGroup("Scheduled_PNS", ("PNS",), "PNS", "PNS Action Link", ("PNS Image Link", "PNS Action Link")),
)

MESSAGE_COLUMNS = ("Message", "Send Time", "Tone / Objective", "Header TH", "Body TH", "Header EN", "Body EN")
COLUMN_WIDTHS = (12, 10, 22, 34, 70, 34, 70, 34, 34, 34)

ELEMENT_CHECKLIST = (
    ("1", "Personalised / exclusivity opener (e.g. “พิเศษเฉพาะคุณ”)",
     "Near the start of the body, signals this is a targeted, personal offer, not a mass blast."),
    ("2", "Freebie / bonus benefit stated FIRST", "Lead with the free benefit before the paid upgrade ask."),
    ("3", "Main package upgrade offer (new price / data / minutes)",
     "State the new monthly price, data allowance + throttled speed after allowance, voice minutes."),
    ("4", "Price delta framing (“เพิ่มเพียง X บ.”)",
     "Frame the upgrade as a small add-on cost vs. the current plan, not the full new price in isolation."),
    ("5", "VAT disclosure next to every price point",
     "“(ไม่รวม VAT)” / “(excl. VAT)” or “(รวม VAT)” / “(incl. VAT)” immediately beside the price."),
    ("6", "Activation-timing disclosure",
     "Freebie and main package take effect together on the NEXT BILLING CYCLE. Do not imply the freebie is instant."),
    ("7", "Campaign end date, Buddhist Era",
     "“รับสิทธิ์ภายใน [DD MMM BE]” in early/mid messages; may be dropped on the final-day message."),
    ("8", "CTA matched to message-stage tone", "Wording escalates from soft (“สมัครเลย”) to urgent (“อย่าพลาด”)."),
    ("9", "TH and EN versions for every message", "Every cell pair must exist and match in meaning."),
    ("10", "Granted freebie framed as given", "When the freebie is already granted, say it was given/activated; never sell it."),
    ("11", "Content trial disclosure", "Disclose the charge after the free months and that the customer can cancel."),
    ("12", "English spelling and grammar", "No misspellings in EN copy or on-image text."),
    ("13", "Creative / plan consistency", "On-image numbers and dates equal the plan."),
)


def _price(v: float | None) -> str:
    return "TBC" if v is None else f"THB {v:g}"


def _header_block(brief: CampaignBrief, group: ChannelGroup) -> list[tuple[str, ...]]:
    offer = brief.offer
    proposition = brief.segment_name.split("|", 1)[1].strip() if "|" in brief.segment_name else _price(offer.current_price_thb)
    rows: list[tuple[str, ...]] = [
        ("Campaign Name", brief.campaign_name),
        ("Launch Date", brief.launch_date.isoformat()),
        ("Channel", *group.channels),
        ("Segment", brief.segment_name),
        ("Current Proposition", proposition),
        ("Target Main Pack Plan", offer.plan_code),
    ]
    for f in offer.freebies:
        rows.append(("Content Freebie" if f.kind == "content" else "Freebie Plan", f.name_en))
    if not offer.freebies:
        rows.append(("Freebie Plan", "-"))
    if "SMS" in group.channels or "MMS" in group.channels:
        rows.append(("USSD", offer.ussd or "TBC"))
    rows.append((group.link_label, offer.action_link or "TBC"))
    rows.append((f"{brief.campaign_name} Scheduled Date", group.label))
    return rows


def _file_names(creatives: list[Creative], suffix: str) -> str:
    return "\n".join(f"{c.file_stem}_{suffix}.png" for c in creatives) or "-"


def _message_row(msg: MessageCopy, creatives: list[Creative], brief: CampaignBrief) -> list[str]:
    row = [msg.message_id, msg.send_offset, msg.tone, msg.header_th or "-", msg.body_th, msg.header_en or "-", msg.body_en]
    link = brief.offer.action_link or "TBC"
    if msg.channel == "SMS":
        return row + ["-", "-", "-"]
    if msg.channel == "MMS":
        return row + [_file_names(creatives, "TH"), _file_names(creatives, "EN"), link]
    return row + ["\n".join(f"{c.file_stem}_TH.png / {c.file_stem}_EN.png" for c in creatives) or "-", link]


def _write_group(ws: Worksheet, brief: CampaignBrief, plan: CommPlan, group: ChannelGroup) -> None:
    for row in _header_block(brief, group):
        ws.append(list(row))
        ws.cell(ws.max_row, 1).font = LABEL_FONT
    ws.append(list(MESSAGE_COLUMNS + group.file_columns))
    for cell in ws[ws.max_row]:
        cell.font = LABEL_FONT
        cell.fill = HEADER_FILL
    by_message: dict[str, list[Creative]] = {}
    for c in plan.creatives:
        by_message.setdefault(c.message_id, []).append(c)
    for msg in plan.messages:
        if msg.channel in group.channels:
            ws.append(_message_row(msg, by_message.get(msg.message_id, []), brief))
    for i, width in enumerate(COLUMN_WIDTHS, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = width
    for row in ws.iter_rows():
        for cell in row:
            cell.alignment = WRAP


def _write_checklist(ws: Worksheet) -> None:
    ws.append(["No.", "Element", "Position / Rule"])
    for cell in ws[1]:
        cell.font = LABEL_FONT
        cell.fill = HEADER_FILL
    for row in ELEMENT_CHECKLIST:
        ws.append(list(row))
    for col, width in zip("ABC", (6, 50, 90)):
        ws.column_dimensions[col].width = width


def _write_validation(ws: Worksheet, plan: CommPlan) -> None:
    ws.append(["Message / Creative", "Passed", "Judge Score", "Severity", "Rule", "Field", "Language", "Issue", "Judge Notes"])
    for cell in ws[1]:
        cell.font = LABEL_FONT
        cell.fill = HEADER_FILL
    keys = [m.message_id for m in plan.messages] + [c.creative_id for c in plan.creatives]
    for key in keys:
        report = plan.reports.get(key)
        if report is None:
            ws.append([key, "not validated"])
            continue
        base = [key, "yes" if report.passed else "no", report.judge_score]
        if not report.issues:
            ws.append(base + ["-", "-", "-", "-", "no issues", report.judge_notes or ""])
        for issue in report.issues:
            ws.append(base + [issue.severity, issue.rule, issue.field or "", issue.language or "", issue.message,
                              report.judge_notes or ""])
    for col, width in zip("ABCDEFGHI", (30, 10, 12, 10, 8, 16, 10, 80, 60)):
        ws.column_dimensions[col].width = width


def build_workbook(brief: CampaignBrief, plan: CommPlan) -> bytes:
    wb = Workbook()
    _write_checklist(wb.active)
    wb.active.title = "Element Checklist"
    for group in GROUPS:
        _write_group(wb.create_sheet(group.sheet), brief, plan, group)
    _write_validation(wb.create_sheet("Validation"), plan)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
