import json, subprocess, sys, time, urllib.request, concurrent.futures as cf
U = sys.argv[1].rstrip("/")
def tok():
    return json.loads(subprocess.check_output(["databricks", "auth", "token", "--profile", "fevm-nbo", "-o", "json"]))["access_token"]
T = tok()
def req(method, path, body=None):
    r = urllib.request.Request(U + path, method=method, data=None if body is None else json.dumps(body).encode(),
                               headers={"Authorization": "Bearer " + T, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=120) as f:
        return json.loads(f.read())
def paint(cid):
    rid = req("POST", f"/api/creatives/{cid}/background", {"fast": False})["run_id"]
    for _ in range(90):
        s = req("GET", f"/api/runs/{rid}")
        if s["status"] in ("done", "error"):
            return cid, s["status"], s.get("error")
        time.sleep(4)
    return cid, "timeout", None
ids = [c["creative_id"] for b in sys.argv[2:] for c in req("GET", f"/api/plans/{b}")["creatives"] if not c.get("background_path")]
print("to paint", len(ids), flush=True)
t0 = time.time()
with cf.ThreadPoolExecutor(4) as ex:
    res = list(ex.map(paint, ids))
bad = [r for r in res if r[1] != "done"]
print("done", len(res) - len(bad), "failed", len(bad), bad[:5], "seconds", round(time.time() - t0))
