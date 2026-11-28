"""Read-only parity check: renders a brief's creatives and diffs them against the PNGs the browser saved.

    DATABRICKS_CONFIG_PROFILE=fevm-nbo python -m renderer.parity --app-url https://<app>.databricksapps.com \
        --brief prepaid-seg1-220 --limit 6

The plan comes from GET /api/plans/<brief_id> and the browser PNGs from the creatives volume, both read with the
caller's Databricks credentials. Nothing is written remotely.
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time

import httpx
import numpy as np
from PIL import Image

from .core import Renderer

SUFFIX = {"th": "TH", "en": "EN", "bilingual": "BI"}


def diff(a: bytes, b: bytes) -> dict[str, float]:
    x = np.asarray(Image.open(io.BytesIO(a)).convert("RGB")).astype(np.int16)
    y = np.asarray(Image.open(io.BytesIO(b)).convert("RGB")).astype(np.int16)
    if x.shape != y.shape:
        return {"gt8": 100.0, "gt32": 100.0}
    d = np.abs(x - y).max(axis=2)
    return {"gt8": float((d > 8).mean() * 100), "gt32": float((d > 32).mean() * 100)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m renderer.parity")
    p.add_argument("--app-url", required=True)
    p.add_argument("--brief", required=True)
    p.add_argument("--lang", default="th", choices=list(SUFFIX))
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--catalog", default="ais_nbo_demo_catalog")
    p.add_argument("--schema", default="campaign_studio")
    p.add_argument("--max-gt32", type=float, default=5.0, help="fail when any image has more than this %% of pixels off by >32")
    a = p.parse_args(argv)

    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    plan = httpx.get(f"{a.app_url.rstrip('/')}/api/plans/{a.brief}", headers=w.config.authenticate(), timeout=60).raise_for_status().json()
    creatives = plan["creatives"][: a.limit or None]
    worst = 0.0
    with Renderer(asset_reader=lambda path: w.files.download(path).contents.read()) as r:
        print(f"chromium {r.browser_version}")
        for c in creatives:
            ref_path = f"/Volumes/{a.catalog}/{a.schema}/assets/creatives/{a.brief}/{c['file_stem']}_{SUFFIX[a.lang]}.png"
            try:
                ref = w.files.download(ref_path).contents.read()
            except Exception as exc:
                print(f"{c['creative_id']}: no browser PNG ({type(exc).__name__})")
                continue
            t = time.perf_counter()
            out = r.render(c, a.lang)
            m = diff(ref, out.png)
            worst = max(worst, m["gt32"])
            print(json.dumps({"creative": c["creative_id"], "template": c["template"], **{k: round(v, 3) for k, v in m.items()},
                              "render_s": round(time.perf_counter() - t, 3), "overflow": out.overflowing}))
    print(f"worst >32: {worst:.3f}% (limit {a.max_gt32}%)")
    return 0 if worst <= a.max_gt32 else 1


if __name__ == "__main__":
    sys.exit(main())
