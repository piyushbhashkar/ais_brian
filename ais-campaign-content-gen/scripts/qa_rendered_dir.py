import json, subprocess, sys, glob, os, urllib.request, concurrent.futures as cf
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
from campaign_core.models import CampaignBrief
from campaign_core.creative_qa import qa_creative
U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
tok = json.loads(subprocess.check_output(["databricks", "auth", "token", "--profile", "fevm-nbo", "-o", "json"]))["access_token"]
total = 0; bad = 0
for brief_id, d in zip(sys.argv[1::2], sys.argv[2::2]):
    r = urllib.request.Request(f"{U}/api/briefs/{brief_id}", headers={"Authorization": "Bearer " + tok})
    brief = CampaignBrief.model_validate(json.load(urllib.request.urlopen(r)))
    files = sorted(glob.glob(os.path.join(d, "*.png")))
    def one(f):
        return f, qa_creative(brief, open(f, "rb").read(), os.path.basename(f))
    with cf.ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, files))
    errs = [(os.path.basename(f), [i.message for i in q.report.issues if i.severity == "error"]) for f, q in res if not q.report.passed]
    th = sum(1 for f in files if f.endswith("_TH.png")); en = sum(1 for f in files if f.endswith("_EN.png"))
    print(brief_id, "pngs", len(files), "th", th, "en", en, "with_errors", len(errs))
    for e in errs: print("  ", e)
    total += len(files); bad += len(errs)
print("TOTAL", total, "with_errors", bad)
