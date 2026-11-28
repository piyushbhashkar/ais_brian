"""Builds app/static/fixtures for ?mock=1 from the seed briefs, the newest live plans and real image-model scenes."""
import argparse
import json
import shutil
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("repo", type=Path, help="repo root; reads data/sample_briefs.json, writes app/static/fixtures/")
parser.add_argument("--live", type=Path, default=Path("/tmp/ais_live"),
                    help="dir with summary.json and plan_<brief_id>.json from a live run (default: %(default)s)")
parser.add_argument("--before", type=Path, default=Path("/tmp/ais_ui_final_work/static_before/fixtures/backgrounds"),
                    help="dir with the earlier fixture backgrounds c2_*.jpg (default: %(default)s)")
parser.add_argument("--b-bg", type=Path, default=Path("/tmp/ais_ui_b/fixtures/bg"),
                    help="dir with prototype B scene JPEGs c_*.jpg and c2_*.jpg (default: %(default)s)")
parser.add_argument("--gen", type=Path, default=Path("/tmp/ais_inputs/gen"),
                    help="dir with image-model PNGs, converted to JPEG with macOS sips (default: %(default)s)")
args = parser.parse_args()

REPO = args.repo
OUT = REPO / "app/static/fixtures"
LIVE = args.live
BEFORE = args.before
B_BG = args.b_bg
GEN = args.gen
SCENES = {
    "neon_gift_box": B_BG / "c_neon_gift_box.jpg",
    "cloud_lounger": GEN / "c_cloud_lounger.png",
    "studio_reach": B_BG / "c2_studio_reach.jpg",
    "urban_fisheye_dancer": BEFORE / "c2_urban_fisheye_dancer.jpg",
    "bts_commuter_series": B_BG / "c_bts_commuter_series.jpg",
    "pastel_glam_rollers": B_BG / "c2_pastel_glam_rollers.jpg",
    "lush_set_selfie": GEN / "c_lush_set_selfie.png",
    "bluesky_bubbles_selfie": B_BG / "c_bluesky_bubbles_selfie.jpg",
    "final_day_magnifier": B_BG / "c_final_day_magnifier.jpg",
    "balloon_release": B_BG / "c_balloon_release.jpg",
    "scooter_rider_giant_phone": B_BG / "c_scooter_rider_giant_phone.jpg",
    "cyber_cubes": BEFORE / "c2_cyber_cubes.jpg",
}

briefs = json.loads((REPO / "data/sample_briefs.json").read_text())
(OUT / "briefs.json").write_text(json.dumps(briefs, ensure_ascii=False, indent=1))
summary = json.loads((LIVE / "summary.json").read_text())
ids = {b["brief_id"]: b for b in briefs}
history = []
for path in sorted(LIVE.glob("plan_*.json")):
    plan = json.loads(path.read_text())
    bid = plan["brief_id"]
    stage_ids = {f"{c}-{s['key']}" for s in ids[bid]["stages"] for c in s["channels"]}
    assert {m["message_id"] for m in plan["messages"]} == stage_ids, bid
    assert "PLAN" in plan["reports"], bid
    s = summary[bid]
    plan["usage"] = s["usage"]
    (OUT / f"plan_{bid}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1))
    history.append({"brief_id": bid, "model": s["model"], "usage": s["usage"], "duration_s": s["wall_s"],
                    "finished_at": plan["generated_at"], "phases": s["progress_phases"]})
(OUT / "run_history.json").write_text(json.dumps(history, indent=1))

bg = OUT / "backgrounds"
shutil.rmtree(bg, ignore_errors=True)
bg.mkdir()
for concept, src in SCENES.items():
    dst = bg / f"{concept}.jpg"
    if src.suffix == ".jpg":
        shutil.copy(src, dst)
    else:
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "72", "-Z", "1024", str(src), "--out", str(dst)],
                       check=True, capture_output=True)
used = {c["concept"] for p in OUT.glob("plan_*.json") for c in json.loads(p.read_text())["creatives"]}
assert used <= set(SCENES), used - set(SCENES)
print("plans", sorted(p.name for p in OUT.glob("plan_*.json")), "scenes", len(SCENES), "concepts used", sorted(used))
