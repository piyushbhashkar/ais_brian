"""One task of the campaign_run job (resources/campaign_run_job.yml): generate, paint, render, qa or publish.

    python jobs/campaign_run.py --task render --run_key <64 hex> --brief_id prepaid-seg1-220 --app_dir <bundle>/app

The app writes the run record before it starts the job; each task reads it, does only the work still missing and
records its outcome (campaign_core/campaign_run.py).
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

STEPS = ("generate", "paint", "render", "qa", "publish")


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--task", required=True, choices=STEPS)
    p.add_argument("--run_key", required=True)
    p.add_argument("--brief_id", required=True)
    p.add_argument("--job_run_id", default="")
    p.add_argument("--app_dir", default="")
    p.add_argument("--warehouse_id", default="")
    p.add_argument("--catalog", default="")
    p.add_argument("--schema", default="")
    p.add_argument("--experiment_id", default="")
    p.add_argument("--storage", default="")
    p.add_argument("--lakebase_schema", default="")
    p.add_argument("--lakebase_endpoint", default="")
    p.add_argument("--copy_model", default="")
    p.add_argument("--judge_model", default="")
    p.add_argument("--image_model", default="")
    p.add_argument("--image_model_fast", default="")
    return p.parse_args(argv)


def _add_app_to_path(app_dir: str) -> None:
    candidates = [app_dir] if app_dir else []
    if "__file__" in globals():
        candidates.append(str(Path(__file__).resolve().parents[1] / "app"))
    for c in candidates:
        if c and Path(c, "campaign_core").is_dir():
            sys.path.insert(0, c)
            sys.path.insert(1, str(Path(c).resolve().parent))  # the bundle root, where a `renderer` package lands
            return
    raise SystemExit(f"campaign_core not found in {candidates}")


def main(argv: list[str]) -> None:
    args = _parse_args(argv)
    for env, value in (("DATABRICKS_WAREHOUSE_ID", args.warehouse_id), ("CATALOG", args.catalog),
                       ("SCHEMA", args.schema), ("STORAGE", args.storage),
                       ("LAKEBASE_SCHEMA", args.lakebase_schema), ("LAKEBASE_ENDPOINT", args.lakebase_endpoint),
                       ("COPY_MODEL", args.copy_model), ("JUDGE_MODEL", args.judge_model),
                       ("IMAGE_MODEL", args.image_model), ("IMAGE_MODEL_FAST", args.image_model_fast)):
        if value:
            os.environ[env] = value
    if args.experiment_id:
        os.environ.setdefault("MLFLOW_TRACKING_URI", "databricks")
        os.environ["MLFLOW_EXPERIMENT_ID"] = args.experiment_id
    _add_app_to_path(args.app_dir)

    from campaign_core import campaign_run

    job_run_id = int(args.job_run_id) if args.job_run_id.strip().isdigit() else None
    outcome = campaign_run.run_task(args.task, args.run_key, args.brief_id, job_run_id=job_run_id)
    print(f"[{args.brief_id}] {args.task}: {outcome.done} done, {outcome.skipped} already done", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
