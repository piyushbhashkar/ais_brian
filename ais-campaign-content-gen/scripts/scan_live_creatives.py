import json, subprocess, sys, urllib.request
sys.path.insert(0, "app")
from campaign_core.models import CampaignBrief, Creative
from campaign_core.guardrails import Guardrails
from campaign_core.validator import validate_creative_copy
U = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com"
T = json.loads(subprocess.check_output(["databricks","auth","token","--profile","fevm-nbo","-o","json"]))["access_token"]
get = lambda p: json.loads(urllib.request.urlopen(urllib.request.Request(U+p, headers={"Authorization":"Bearer "+T}), timeout=60).read(), strict=False)
g = Guardrails.model_validate(get("/api/config/guardrails"))
out = []
for b in sys.argv[1:]:
    brief = CampaignBrief.model_validate(get(f"/api/briefs/{b}"))
    for c in get(f"/api/plans/{b}")["creatives"]:
        cr = Creative.model_validate(c)
        for cc in (cr.copy_th, cr.copy_en):
            if cc is None: continue
            rep = validate_creative_copy(brief, cc, cr.channel, guardrails=g) if "guardrails" in validate_creative_copy.__code__.co_varnames else validate_creative_copy(brief, cc, cr.channel)
            for i in rep.issues:
                if i.severity == "error": out.append({"brief": b, "creative_id": cr.creative_id, "language": cc.language, "rule": i.rule, "field": i.field, "message": i.message[:120]})
json.dump(out, open("/tmp/creative_errors.json","w"), ensure_ascii=False, indent=1)
from collections import Counter
print(len(out), Counter((o["brief"], o["rule"]) for o in out))
