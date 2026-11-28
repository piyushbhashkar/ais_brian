"""Checks the downloaded comm-plan workbook against GET /api/plans/{brief}: every message TH and EN, same text, same numbers."""
import json
import re
import sys
import urllib.request
from collections import Counter

from databricks.sdk import WorkspaceClient
from openpyxl import load_workbook

XLSX, APP_URL, BRIEF_ID = sys.argv[1:4]
auth = WorkspaceClient().config.authenticate()
get = lambda p: json.loads(urllib.request.urlopen(urllib.request.Request(f"{APP_URL}{p}", headers=auth)).read())
plan, brief = get(f"/api/plans/{BRIEF_ID}"), get(f"/api/briefs/{BRIEF_ID}")
nums = lambda t: Counter(re.findall(r"\d+(?:[.,]\d+)?", t or ""))
wb = load_workbook(XLSX, read_only=True)
problems, rows_seen = [], {}
for sheet in ("Scheduled_SMS_MMS", "Scheduled_PNS"):
    rows = list(wb[sheet].iter_rows(values_only=True))
    head = {r[0]: r[1] for r in rows if r and r[0]}
    if head.get("Campaign Name") != brief["campaign_name"]:
        problems.append(f"{sheet}: campaign name {head.get('Campaign Name')!r}")
    if head.get("Target Main Pack Plan") != brief["offer"]["plan_code"]:
        problems.append(f"{sheet}: plan code {head.get('Target Main Pack Plan')!r}")
    if sheet == "Scheduled_SMS_MMS" and head.get("USSD") != (brief["offer"]["ussd"] or "TBC"):
        problems.append(f"{sheet}: USSD {head.get('USSD')!r} vs {brief['offer']['ussd']!r}")
    hi = next(i for i, r in enumerate(rows) if r and r[0] == "Message")
    for r in rows[hi + 1:]:
        if r and r[0]:
            rows_seen[r[0]] = (sheet, r)
creatives = {}
for c in plan["creatives"]:
    creatives.setdefault(c["message_id"], []).append(c)
for m in plan["messages"]:
    want_sheet = "Scheduled_PNS" if m["channel"] == "PNS" else "Scheduled_SMS_MMS"
    if m["message_id"] not in rows_seen:
        problems.append(f"{m['message_id']}: missing from the workbook")
        continue
    sheet, r = rows_seen[m["message_id"]]
    if sheet != want_sheet:
        problems.append(f"{m['message_id']}: on sheet {sheet}")
    cells = dict(zip(("Header TH", "Body TH", "Header EN", "Body EN"), r[3:7]))
    for col, key in (("Header TH", "header_th"), ("Body TH", "body_th"), ("Header EN", "header_en"), ("Body EN", "body_en")):
        want = m[key] if m[key] is not None else "-"
        if (cells[col] or "") != want:
            problems.append(f"{m['message_id']} {col}: text differs")
        if nums(cells[col]) != nums(m[key]):
            problems.append(f"{m['message_id']} {col}: numbers {dict(nums(cells[col]))} vs plan {dict(nums(m[key]))}")
    if not m["body_th"] or not m["body_en"]:
        problems.append(f"{m['message_id']}: empty TH or EN body")
    if m["channel"] == "MMS":
        want = "\n".join(f"{c['file_stem']}_TH.png" for c in creatives.get(m["message_id"], [])) or "-"
        if r[7] != want:
            problems.append(f"{m['message_id']}: MMS TH file names {r[7]!r}")
extra = set(rows_seen) - {m["message_id"] for m in plan["messages"]}
if extra:
    problems.append(f"rows not in the plan: {sorted(extra)}")
val = list(wb["Validation"].iter_rows(values_only=True))[1:]
for m in plan["messages"]:
    rep = plan["reports"].get(m["message_id"])
    got = {row[1] for row in val if row[0] == m["message_id"]}
    if rep and got != {"yes" if rep["passed"] else "no"}:
        problems.append(f"{m['message_id']}: Validation sheet passed={got} vs plan {rep['passed']}")
by_channel = Counter(m["channel"] for m in plan["messages"])
print(json.dumps({"xlsx": XLSX, "messages_in_plan": len(plan["messages"]), "rows_in_xlsx": len(rows_seen), "by_channel": by_channel,
                  "th_bodies": sum(bool(m["body_th"]) for m in plan["messages"]), "en_bodies": sum(bool(m["body_en"]) for m in plan["messages"]),
                  "problems": problems}, ensure_ascii=False, indent=2))
sys.exit(1 if problems else 0)
