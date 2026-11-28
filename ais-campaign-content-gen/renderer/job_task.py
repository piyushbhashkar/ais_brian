"""Job task: render the final PNG of every creative in a brief's saved plan and record it, the way the browser's
POST /api/creatives/{id}/render does. Run it after generate_campaigns so a weekly re-run ends with finished PNGs.

    python renderer/job_task.py --app_dir <bundle>/app --brief_id prepaid-seg1-220 --languages th,en
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--app_dir", default=str(Path(__file__).resolve().parents[1] / "app"))
    p.add_argument("--brief_id", default="", help="comma-separated brief ids; empty = every brief with a saved plan")
    p.add_argument("--languages", default="th,en")
    p.add_argument("--warehouse_id", default="")
    p.add_argument("--catalog", default="")
    p.add_argument("--schema", default="")
    a = p.parse_args(argv)
    for env, value in (("DATABRICKS_WAREHOUSE_ID", a.warehouse_id), ("CATALOG", a.catalog), ("SCHEMA", a.schema)):
        if value:
            os.environ[env] = value
    sys.path.insert(0, a.app_dir)
    sys.path.insert(0, str(Path(a.app_dir).resolve().parent))

    from campaign_core.storage import get_store, rendered_path

    from renderer import Renderer

    store = get_store()
    languages = [x.strip() for x in a.languages.split(",") if x.strip()]
    brief_ids = [b.strip() for b in a.brief_id.split(",") if b.strip()] or [b.brief_id for b in store.list_briefs()]
    failures: list[str] = []
    with Renderer(Path(a.app_dir) / "static", asset_reader=store.read_file) as r:
        print(f"chromium {r.browser_version}", flush=True)
        for brief_id in brief_ids:
            plan = store.load_plan(brief_id)
            if plan is None:
                if a.brief_id:
                    failures.append(f"{brief_id}: no plan")
                continue
            for creative in plan.creatives:
                for lang in languages:
                    try:
                        out = r.render(creative.model_dump(mode="json"), lang)
                    except Exception as exc:
                        failures.append(f"{creative.creative_id} {lang}: {type(exc).__name__}: {exc}")
                        continue
                    path = rendered_path(creative, lang)
                    store.write_file(path, out.png)
                    store.set_rendered_path(creative, lang, path)
                    print(f"[{brief_id}] {path}" + (f" overflow={out.overflowing}" if out.overflowing else ""), flush=True)
    if failures:
        raise RuntimeError(f"{len(failures)} render(s) failed: {failures}")


if __name__ == "__main__":
    main(sys.argv[1:])
