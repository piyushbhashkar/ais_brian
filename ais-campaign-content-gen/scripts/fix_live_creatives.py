import json, subprocess, time, urllib.request
U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
T = json.loads(subprocess.check_output(["databricks","auth","token","--profile","fevm-nbo","-o","json"]))["access_token"]
def req(m, p, b=None):
    r = urllib.request.Request(U + p, method=m, data=None if b is None else json.dumps(b).encode(), headers={"Authorization": "Bearer " + T, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=240) as f: return json.loads(f.read(), strict=False)
errs = json.load(open("/tmp/creative_errors.json"))
todo = {}
for e in errs:
    if e["field"]: todo.setdefault((e["creative_id"], e["language"], e["field"]), e["message"])
ok = bad = 0
for (cid, lang, field), msg in todo.items():
    res = req("POST", f"/api/creatives/{cid}/regenerate-field", {"field": field, "language": lang, "note": f"Remove pressure or prohibited wording: {msg}"})
    if "run_id" in res:
        while (s := req("GET", f"/api/runs/{res['run_id']}"))["status"] not in ("done", "error"): time.sleep(3)
        res = s.get("result") or {"error": s.get("error")}
    rep = res.get("report") or {}
    if rep.get("passed"): ok += 1
    else: bad += 1; print("still failing", cid, lang, field, [i.get("message","")[:80] for i in rep.get("issues", []) if i.get("severity") == "error"] or res.get("error"), flush=True)
print("fields fixed", ok, "still failing", bad, "of", len(todo))
