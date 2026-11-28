"""Batch generation: comm plan + creative backgrounds for every brief with status 'ready', then mark it 'generated'.

A brief only flips to 'generated' after its plan and backgrounds are saved, so a run that crashed before saving leaves
it 'ready' with no plan and the next run redoes it. Without --force the job never replaces a plan: 'generated' briefs
are not selected, and a 'ready' brief that already has a plan (composed in the UI, or a partial run whose images failed)
is skipped. With --force the old plan is snapshotted to plan_history before the new one is saved.
"""
from __future__ import annotations

import argparse
import os
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--app_dir", default="")
    p.add_argument("--model", default="")
    p.add_argument("--brief_id", default="", help="comma-separated brief ids; empty = all ready briefs")
    p.add_argument("--variants_per_message", type=int, default=2)
    p.add_argument("--audience_variants", default="core", help="comma-separated")
    p.add_argument("--with_judge", default="true")
    p.add_argument("--with_images", default="true")
    p.add_argument("--fast_images", default="false")
    p.add_argument("--force", default="false", help="also regenerate briefs already marked generated")
    p.add_argument("--warehouse_id", default="")
    p.add_argument("--catalog", default="")
    p.add_argument("--schema", default="")
    p.add_argument("--experiment_id", default="", help="MLflow experiment that receives one trace per brief")
    p.add_argument("--storage", default="")
    p.add_argument("--lakebase_schema", default="")
    p.add_argument("--lakebase_endpoint", default="")
    p.add_argument("--copy_model", default="")
    p.add_argument("--judge_model", default="")
    p.add_argument("--image_model", default="")
    p.add_argument("--image_model_fast", default="")
    return p.parse_args(argv)


def _flag(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes")


def _add_app_to_path(app_dir: str) -> None:
    candidates = [app_dir] if app_dir else []
    if "__file__" in globals():
        candidates.append(str(Path(__file__).resolve().parents[1] / "app"))
    for c in candidates:
        if c and Path(c, "campaign_core").is_dir():
            sys.path.insert(0, c)
            return
    raise SystemExit(f"campaign_core not found in {candidates}")


def main(argv: list[str]) -> None:
    args = _parse_args(argv)
    if args.warehouse_id:
        os.environ["DATABRICKS_WAREHOUSE_ID"] = args.warehouse_id
    if args.catalog:
        os.environ["CATALOG"] = args.catalog
    if args.schema:
        os.environ["SCHEMA"] = args.schema
    for env, value in (("STORAGE", args.storage), ("LAKEBASE_SCHEMA", args.lakebase_schema),
                       ("LAKEBASE_ENDPOINT", args.lakebase_endpoint), ("COPY_MODEL", args.copy_model),
                       ("JUDGE_MODEL", args.judge_model), ("IMAGE_MODEL", args.image_model),
                       ("IMAGE_MODEL_FAST", args.image_model_fast)):
        if value:
            os.environ[env] = value
    if args.experiment_id:
        os.environ.setdefault("MLFLOW_TRACKING_URI", "databricks")
        os.environ["MLFLOW_EXPERIMENT_ID"] = args.experiment_id
    _add_app_to_path(args.app_dir)

    from campaign_core import art_direction, image_gen, pipeline, plan_history
    from campaign_core.llm import trace_run
    from campaign_core.storage import get_store, now_utc, volume_path

    store = get_store()
    wanted = {b.strip() for b in args.brief_id.split(",") if b.strip()}
    force = _flag(args.force)
    briefs = [
        b for b in store.list_briefs()
        if (not wanted or b.brief_id in wanted) and (b.status == "ready" or (force and b.status == "in_review"))
    ]
    print(f"{len(briefs)} brief(s) to generate: {[b.brief_id for b in briefs]}")
    failures = skipped = 0

    for brief in briefs:
        existing = store.load_plan(brief.brief_id)
        try:
            plan_history.require_replace(existing, force)
        except plan_history.PlanExists as exc:
            skipped += 1
            print(f"[{brief.brief_id}] skipped: {exc} (job parameter force=true)", flush=True)
            continue
        run_id = f"job-{uuid.uuid4().hex[:10]}"
        started = now_utc()
        store.log_run(run_id, "batch_generate", brief.brief_id, "running", started, None, {})
        try:
            with trace_run("batch_generate", brief_id=brief.brief_id, run_id=run_id):
                plan = pipeline.generate_comm_plan(
                    brief,
                    model=args.model or None,
                    with_judge=_flag(args.with_judge),
                    progress=lambda m, b=brief.brief_id: print(f"[{b}] {m}", flush=True),
                    variants_per_message=args.variants_per_message,
                    audience_variants=[a.strip() for a in args.audience_variants.split(",") if a.strip()],
                    prior_plan=existing,
                )
            image_errors: dict[str, str] = {}
            if _flag(args.with_images):

                def paint(creative):
                    try:
                        prompt = art_direction.scene_prompt(brief, creative)
                        png, _meta = image_gen.generate_clean_background(prompt, fast=_flag(args.fast_images))
                        path = volume_path("backgrounds", brief.brief_id, f"{creative.creative_id}.png")
                        store.write_file(path, png)
                        return creative.model_copy(update={"background_path": path, "scene_prompt": prompt})
                    except Exception as exc:
                        image_errors[creative.creative_id] = f"{type(exc).__name__}: {exc}"
                        return creative

                with ThreadPoolExecutor(max_workers=4) as pool:
                    plan = plan.model_copy(update={"creatives": list(pool.map(paint, plan.creatives))})
            current = store.load_plan(brief.brief_id)
            if current is not None:
                print(f"[{brief.brief_id}] old plan saved to {plan_history.snapshot(store, current)}", flush=True)
            store.save_plan(plan)
            if not image_errors:
                store.upsert_brief(brief.model_copy(update={"status": "in_review"}))
            passed = sum(r.passed for r in plan.reports.values())
            detail = {"messages": len(plan.messages), "passed": passed, "creatives": len(plan.creatives),
                      "image_errors": image_errors, "model": plan.model,
                      "usage": plan.usage.model_dump() if plan.usage else None}
            status = "partial" if image_errors else "done"
            failures += bool(image_errors)
            store.log_run(run_id, "batch_generate", brief.brief_id, status, started, now_utc(), detail)
            print(f"[{brief.brief_id}] {status} {detail}", flush=True)
        except Exception as exc:
            failures += 1
            store.log_run(run_id, "batch_generate", brief.brief_id, "error", started, now_utc(),
                          {"error": f"{type(exc).__name__}: {exc}"})
            print(f"[{brief.brief_id}] FAILED {type(exc).__name__}: {exc}", flush=True)

    print(f"finished: {len(briefs) - failures - skipped} ok, {skipped} skipped, {failures} failed")
    if failures:
        raise RuntimeError(f"{failures} brief(s) failed or are partial; see generation_log")


if __name__ == "__main__":
    main(sys.argv[1:])
