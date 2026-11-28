import json, subprocess, sys, time, urllib.request
U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
def tok(): return json.loads(subprocess.check_output(["databricks","auth","token","--profile","fevm-nbo","-o","json"]))["access_token"]
T = tok()
def req(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"Authorization": "Bearer " + T, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=180) as f: return json.loads(f.read(), strict=False)
briefs = sys.argv[1:]
summary = {}
for b in briefs:
    plan = req("GET", f"/api/plans/{b}")
    before = after = 0; fixed = []; still = []
    for m in plan["messages"]:
        rep = req("POST", "/api/validate", {"brief_id": b, "message": m})
        errs = [i for i in rep["issues"] if i["severity"] == "error"]
        if not errs: continue
        before += 1
        ok = False
        for attempt in range(3):
            fb = "Rewrite to pass these checks: " + " | ".join(f"{i['rule']}: {i['message']}" for i in errs)
            rid = req("POST", "/api/messages/regenerate", {"brief_id": b, "message_id": m["message_id"], "feedback": fb})["run_id"]
            while (s := req("GET", f"/api/runs/{rid}"))["status"] not in ("done", "error"): time.sleep(3)
            r = s.get("result") or {}
            new = r.get("message"); 
            if not new: continue
            rep2 = req("POST", "/api/validate", {"brief_id": b, "message": new})
            errs = [i for i in rep2["issues"] if i["severity"] == "error"]
            if not errs: ok = True; break
        (fixed if ok else still).append(m["message_id"])
    summary[b] = {"failing_before": before, "fixed": fixed, "still_failing": still}
    print(b, json.dumps(summary[b]), flush=True)
