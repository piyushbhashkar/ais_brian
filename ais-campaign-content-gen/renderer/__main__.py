"""python -m renderer --brief plan.json --creative <creative_id> --lang th --out x.png"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .core import LANGUAGES, STATIC_DIR, Renderer, find_creative, load_placement


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m renderer", description="Render one creative to PNG with the browser composer.")
    p.add_argument("--brief", required=True, type=Path, help="plan JSON, as returned by GET /api/plans/<brief_id>")
    p.add_argument("--creative", required=True, help="creative_id inside the plan")
    p.add_argument("--lang", required=True, choices=LANGUAGES)
    p.add_argument("--out", required=True, type=Path)
    p.add_argument("--placement", default=None, help="placement id from app/static/brand/placements.json; default is the 1040 MMS square")
    p.add_argument("--logo-anchor", default="top_right")
    p.add_argument("--background", type=Path, default=None, help="local image to use instead of creative.background_path")
    p.add_argument("--static-dir", type=Path, default=STATIC_DIR)
    a = p.parse_args(argv)

    creative = find_creative(json.loads(a.brief.read_text()), a.creative)
    placement = load_placement(a.placement, a.static_dir) if a.placement else None
    background = a.background.read_bytes() if a.background else None
    t0 = time.perf_counter()
    with Renderer(a.static_dir) as r:
        t1 = time.perf_counter()
        out = r.render(creative, a.lang, placement=placement, logo_anchor=a.logo_anchor, background=background)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_bytes(out.png)
    print(json.dumps({"out": str(a.out), "file_name": out.file_name, "overflow": out.overflowing,
                      "launch_s": round(t1 - t0, 2), "render_s": round(time.perf_counter() - t1, 2)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
