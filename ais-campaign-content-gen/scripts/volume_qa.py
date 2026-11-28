"""Independent Brand QA over the rendered creatives in the UC volume: list, download, qa_creative on each, summarise."""
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO, APP_URL, BRIEF_ID, OUT = sys.argv[1:5]
sys.path.insert(0, str(Path(REPO) / "app"))

from databricks.sdk import WorkspaceClient  # noqa: E402
from campaign_core.creative_qa import qa_creative  # noqa: E402
from campaign_core.models import CampaignBrief  # noqa: E402

w = WorkspaceClient()
req = urllib.request.Request(f"{APP_URL}/api/briefs/{BRIEF_ID}", headers=w.config.authenticate())
brief = CampaignBrief.model_validate_json(urllib.request.urlopen(req).read())
folder = f"/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/creatives/{BRIEF_ID}"
entries = [e for e in w.files.list_directory_contents(folder) if e.name.lower().endswith(".png")]
out = Path(OUT)
out.mkdir(parents=True, exist_ok=True)


def one(e):
    data = w.files.download(e.path).contents.read()
    (out / e.name).write_bytes(data)
    f = qa_creative(brief, data, e.name)
    errors = [i for i in f.report.issues if i.severity == "error"]
    return {"file": e.name, "bytes": len(data), "modified_ms": e.last_modified, "language": f.language,
            "passed": f.report.passed, "errors": len(errors), "warnings": sum(i.severity == "warning" for i in f.report.issues),
            "issues": [i.model_dump() for i in f.report.issues], "extracted_text": f.extracted_text}


with ThreadPoolExecutor(max_workers=4) as pool:
    rows = sorted(pool.map(one, entries), key=lambda r: r["file"])
summary = {"brief_id": BRIEF_ID, "pngs": len(rows), "th": sum(r["file"].endswith("_TH.png") for r in rows),
           "en": sum(r["file"].endswith("_EN.png") for r in rows), "other": sum(not r["file"].endswith(("_TH.png", "_EN.png")) for r in rows),
           "files_with_errors": sum(r["errors"] > 0 for r in rows), "error_issues": sum(r["errors"] for r in rows),
           "warning_issues": sum(r["warnings"] for r in rows), "oldest_modified_ms": min((r["modified_ms"] for r in rows), default=None)}
(out.parent / "volume_qa.json").write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2))
for r in rows:
    print(f"{r['file']:<60} {r['language'] or '-':<3} {'pass' if r['passed'] else 'FAIL'} errors={r['errors']} warnings={r['warnings']}")
print(json.dumps(summary))
sys.exit(1 if summary["error_issues"] or not rows else 0)
