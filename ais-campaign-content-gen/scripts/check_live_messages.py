import json, subprocess, sys, urllib.request
sys.path.insert(0, "app")
from campaign_core.validator import length_of
U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
T = json.loads(subprocess.check_output(["databricks","auth","token","--profile","fevm-nbo","-o","json"]))["access_token"]
def req(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"Authorization": "Bearer " + T, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=120) as f: return json.loads(f.read(), strict=False)
for b in ["postpaid-seg3-399","prepaid-seg1-220","postpaid-seg2-fixxy499","postpaid-seg3-399-rerun-20261123","prepaid-seg1-220-rerun-20261123","postpaid-seg2-fixxy499-rerun-20261123"]:
    plan = req("GET", f"/api/plans/{b}"); errs = 0; sms = []
    for m in plan["messages"]:
        rep = req("POST", "/api/validate", {"brief_id": b, "message": m})
        errs += sum(1 for i in rep["issues"] if i["severity"] == "error")
        if m["channel"] == "SMS":
            s1 = [i["severity"] for i in rep["issues"] if i["rule"] == "S1"]
            sms.append(f"{m['message_id']}:{length_of(m['body_th'], 'th')}th/{length_of(m['body_en'], 'en')}en{('/'+','.join(s1)) if s1 else ''}")
    print(b, "messages", len(plan["messages"]), "errors", errs, "|", " ".join(sms))
