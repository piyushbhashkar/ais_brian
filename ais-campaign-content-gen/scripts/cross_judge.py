"""Scores the live plans (and Deloitte's golden copy for the seeded briefs) with judges from two model families."""
import json, statistics, subprocess, sys, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from campaign_core.models import CampaignBrief, MessageCopy
from campaign_core.judge import judge_messages

U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
T = json.loads(subprocess.check_output(["databricks", "auth", "token", "--profile", "fevm-nbo", "-o", "json"]))["access_token"]
def get(p):
    r = urllib.request.Request(U + p, headers={"Authorization": "Bearer " + T})
    return json.loads(urllib.request.urlopen(r, timeout=60).read(), strict=False)
JUDGES = sys.argv[1].split(",")
golden = json.loads((Path(__file__).resolve().parents[1] / "data/golden_messages.json").read_text(encoding="utf-8"))
rows = []
for bid in ["postpaid-seg3-399", "prepaid-seg1-220", "postpaid-seg2-fixxy499",
            "postpaid-seg3-399-rerun-20261123", "prepaid-seg1-220-rerun-20261123", "postpaid-seg2-fixxy499-rerun-20261123"]:
    brief = CampaignBrief.model_validate(get(f"/api/briefs/{bid}"))
    msgs = [MessageCopy.model_validate(m) for m in get(f"/api/plans/{bid}")["messages"]]
    gold = [MessageCopy.model_validate({k: v for k, v in g.items() if k != "brief_id"}) for g in golden if g["brief_id"] == bid]
    for j in JUDGES:
        ours = judge_messages(brief, msgs, model=j)
        line = {"brief": bid, "judge": j, "ours_mean": round(statistics.mean(s for s, _ in ours.values()), 2), "ours_min": min(s for s, _ in ours.values()), "n": len(ours)}
        if gold:
            g = judge_messages(brief, gold, model=j)
            line |= {"golden_mean": round(statistics.mean(s for s, _ in g.values()), 2), "golden_min": min(s for s, _ in g.values())}
        rows.append(line); print(json.dumps(line), flush=True)
Path("/tmp/cross_judge.json").write_text(json.dumps(rows, indent=1))
