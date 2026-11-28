import json, subprocess, time, urllib.request
U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
T = json.loads(subprocess.check_output(["databricks", "auth", "token", "--profile", "fevm-nbo", "-o", "json"]))["access_token"]
def req(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"Authorization": "Bearer " + T, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=120) as f:
        return json.loads(f.read(), strict=False)
for brief, mid in [("prepaid-seg1-220", "PNS-S4"), ("prepaid-seg1-220", "MMS-S7"), ("postpaid-seg3-399", "PNS-S3")]:
    rep = req("GET", f"/api/plans/{brief}")["reports"][mid]
    best = rep.get("judge_score")
    for attempt in range(3):
        notes = rep.get("judge_notes") or ""
        rid = req("POST", "/api/messages/regenerate", {"brief_id": brief, "message_id": mid, "keep_if_better": True,
              "feedback": f"Judge notes: {notes}. Make the Thai read natural and native, keep the stage tone, keep every fact, price, VAT phrase, date and USSD exactly."})["run_id"]
        for _ in range(60):
            s = req("GET", f"/api/runs/{rid}")
            if s["status"] in ("done", "error"): break
            time.sleep(3)
        r = s.get("result") or {}
        sc = (r.get("report") or {}).get("judge_score")
        print(brief, mid, "attempt", attempt + 1, s["status"], "saved", r.get("saved"), "new", sc, "was", r.get("current_score"), r.get("reason"))
        rep = req("GET", f"/api/plans/{brief}")["reports"][mid]
        if (rep.get("judge_score") or 0) >= 9.0: break
    print("  final", brief, mid, rep.get("judge_score"), "passed", rep["passed"])
