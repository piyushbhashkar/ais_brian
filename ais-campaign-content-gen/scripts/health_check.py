"""Checks a deployed Campaign Studio and prints PASS, FAIL or SKIPPED per component. Exits 1 when anything FAILs.

    uv run python scripts/health_check.py --profile <p> --app <app_name> --agent-app <agent_app_name> [--expect-genie]

It reads both apps' state, then calls the Studio app's /api/health and /api/platform?refresh=true with your OAuth
token, and GET / on the agent app. Databricks Apps accept OAuth tokens only, so a PAT profile marks those calls SKIPPED.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

from databricks.sdk import WorkspaceClient

# Platform cards that must be on in every deployment. "off" on one of these is a FAIL. Any other card that is off
# (Genie when not requested, a batch job that never ran) is SKIPPED.
REQUIRED = {"pipeline", "unity_catalog", "models", "lakebase", "tracing", "app"}
VERDICT = {"ok": "PASS", "running": "PASS", "warn": "PASS", "error": "FAIL"}

results: list[tuple[str, str, str]] = []


def report(component: str, verdict: str, detail: str) -> None:
    results.append((component, verdict, detail))
    print(f"{verdict:<8} {component:<24} {detail}", flush=True)


def get(url: str, headers: dict[str, str], attempts: int, timeout: int = 90) -> tuple[int, str]:
    """Retries connection errors and 5xx, which an app returns for its first minute after a start."""
    last: tuple[int, str] = (0, "")
    for i in range(attempts):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as resp:
                return resp.status, resp.read().decode()
        except urllib.error.HTTPError as exc:
            last = (exc.code, exc.read().decode(errors="replace")[:300])
            if exc.code < 500:
                return last
        except (urllib.error.URLError, TimeoutError) as exc:
            last = (0, str(exc))
        if i + 1 < attempts:
            time.sleep(15)
    return last


def app_url(w: WorkspaceClient, name: str) -> str | None:
    try:
        a = w.apps.get(name)
    except Exception as exc:  # noqa: BLE001
        report(f"app {name}", "FAIL", f"{type(exc).__name__}: {exc}"[:200])
        return None
    state = str(getattr(getattr(a.app_status, "state", None), "value", "") or "")
    compute = str(getattr(getattr(a.compute_status, "state", None), "value", "") or "")
    report(f"app {name}", "PASS" if state == "RUNNING" else "FAIL", f"app {state or 'unknown'}, compute {compute or 'unknown'}")
    return a.url


def check_health(base: str, headers: dict[str, str], attempts: int) -> None:
    status, body = get(f"{base}/api/health", headers, attempts)
    if status != 200:
        report("/api/health", "FAIL", f"HTTP {status} {body[:200]}")
        return
    h = json.loads(body)
    broken = [m for m, ok in (h.get("modules") or {}).items() if not ok]
    ok = h.get("ok") is True and not broken and h.get("storage") == "lakebase"
    report("/api/health", "PASS" if ok else "FAIL",
           f"storage {h.get('storage')}, {len(h.get('modules') or {})} modules"
           + (f", failed imports: {', '.join(broken)}" if broken else "") + f", copy model {h.get('models', {}).get('copy')}")


def check_platform(base: str, headers: dict[str, str], attempts: int, expect_genie: bool) -> None:
    status, body = get(f"{base}/api/platform?refresh=true", headers, attempts)
    if status != 200:
        report("/api/platform", "FAIL", f"HTTP {status} {body[:200]}")
        return
    for c in json.loads(body)["components"]:
        required = c["key"] in REQUIRED or (c["key"] == "genie" and expect_genie)
        verdict = VERDICT.get(c["status"], "FAIL" if required else "SKIPPED")
        detail = c["state"] + (f" ({c['error'][:160]})" if c.get("error") else "")
        report(f"platform {c['key']}", verdict, detail)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--app", required=True, help="Campaign Studio app name")
    ap.add_argument("--agent-app", required=True, help="Campaign Agent app name")
    ap.add_argument("--expect-genie", action="store_true", help="a Genie space that is off counts as FAIL")
    ap.add_argument("--attempts", type=int, default=12, help="tries per app call, 15 s apart")
    args = ap.parse_args()
    w = WorkspaceClient(profile=args.profile)

    studio = app_url(w, args.app)
    agent = app_url(w, args.agent_app)
    if w.config.auth_type == "pat":
        for name in ("/api/health", "/api/platform", "agent /"):
            report(name, "SKIPPED", "the profile uses a PAT; apps need OAuth: databricks auth login --profile " + args.profile)
    else:
        headers = w.config.authenticate()
        if studio:
            check_health(studio, headers, args.attempts)
            check_platform(studio, headers, args.attempts, args.expect_genie)
        if agent:
            status, body = get(f"{agent}/", headers, args.attempts)
            report("agent /", "PASS" if status == 200 else "FAIL", f"HTTP {status}" + ("" if status == 200 else f" {body[:200]}"))

    failed = [r for r in results if r[1] == "FAIL"]
    counts = {v: sum(1 for r in results if r[1] == v) for v in ("PASS", "FAIL", "SKIPPED")}
    print(f"health: {counts['PASS']} PASS, {counts['FAIL']} FAIL, {counts['SKIPPED']} SKIPPED")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
