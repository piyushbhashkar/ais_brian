"""Rewrites messages that a second-family judge scores below Deloitte's golden copy; saves only when both judges agree."""
import json, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from campaign_core.models import CampaignBrief, MessageCopy
from campaign_core.judge import judge_messages

U, BRIEF, GPT = sys.argv[1].rstrip("/"), sys.argv[2], "databricks-gpt-6-1-sol"
def req(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=180) as f:
        return json.loads(f.read(), strict=False)
brief = CampaignBrief.model_validate(req("GET", f"/api/briefs/{BRIEF}"))
gold = {g["message_id"]: MessageCopy.model_validate({k: v for k, v in g.items() if k != "brief_id"})
        for g in json.loads((Path(__file__).resolve().parents[1] / "data/golden_messages.json").read_text(encoding="utf-8")) if g["brief_id"] == BRIEF}
ours = {m["message_id"]: MessageCopy.model_validate(m) for m in req("GET", f"/api/plans/{BRIEF}")["messages"]}
g_scores = judge_messages(brief, list(gold.values()), model=GPT)
o_scores = judge_messages(brief, list(ours.values()), model=GPT)
before = sum(s for s, _ in o_scores.values()) / len(o_scores)
print(f"before: ours GPT mean {before:.2f}, golden GPT mean {sum(s for s,_ in g_scores.values())/len(g_scores):.2f}", flush=True)
for mid, (score, notes) in sorted(o_scores.items()):
    g = g_scores.get(mid)
    if g is None or score >= g[0]:
        continue
    for attempt in range(2):
        golden = gold[mid]
        fb = (f"Second judge notes: {notes} The reference copy for this stage scored {g[0]}: header_th '{golden.header_th}', "
              f"body_th '{golden.body_th}', header_en '{golden.header_en}', body_en '{golden.body_en}'. Match its natural Thai flow and "
              "directness without copying it. Keep every fact, price, VAT phrase, date and USSD exactly as the fact sheet says.")
        rid = req("POST", "/api/messages/regenerate", {"brief_id": BRIEF, "message_id": mid, "keep_if_better": True,
                                                      "extra_judges": [GPT], "feedback": fb})["run_id"]
        while (s := req("GET", f"/api/runs/{rid}"))["status"] not in ("done", "error"):
            time.sleep(3)
        r = s.get("result") or {}
        print(mid, "attempt", attempt + 1, "saved", r.get("saved"), "|", r.get("reason"), "|", r.get("extra_judges"), flush=True)
        if r.get("saved") and (r.get("extra_judges") or {}).get(GPT, {}).get("rewrite", 0) >= g[0]:
            break
ours = [MessageCopy.model_validate(m) for m in req("GET", f"/api/plans/{BRIEF}")["messages"]]
after = judge_messages(brief, ours, model=GPT)
plan = req("GET", f"/api/plans/{BRIEF}")
errors = sum(1 for v in plan["reports"].values() for i in v["issues"] if i["severity"] == "error")
flash_min = min(v["judge_score"] for v in plan["reports"].values() if v.get("judge_score") is not None)
print(f"after: ours GPT mean {sum(s for s,_ in after.values())/len(after):.2f}; errors {errors}; stored flash min {flash_min}", flush=True)
