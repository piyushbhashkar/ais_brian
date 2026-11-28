"""Run one goal through the Campaign Agent from the command line, without the HTTP server.

    cd agents/campaign_agent
    DATABRICKS_CONFIG_PROFILE=fevm-nbo MLFLOW_EXPERIMENT_ID=1782834575335231 \
      uv run --project ../.. python scripts/run_goal.py "Design a 5G upsell campaign for Bangkok metro"

Resume after a reviewer sets the brief to Ready (the id must be one this agent created):

    ... python scripts/run_goal.py --created-brief-id cat-... "Continue: generate the comm plan for cat-..."

Writes the tool log and final answer to runs/<timestamp>.json. Auth comes from the CLI profile at runtime; no token is
written anywhere.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("goal")
    p.add_argument("--created-brief-id", dest="created_brief_ids", action="append", default=[],
                   help="A brief this agent created in an earlier run; repeat for several")
    p.add_argument("--approval-wait", type=int, default=0, help="Max seconds wait_for_approval may poll")
    a = p.parse_args()
    os.environ["APPROVAL_WAIT_MAX_SECONDS"] = str(a.approval_wait)

    from mlflow.types.responses import ResponsesAgentRequest

    from agent_server import start_server  # noqa: F401  sets up tracing
    from agent_server.agent import custom_outputs, default_runtime, run_agent

    import mlflow

    req = ResponsesAgentRequest(input=[{"role": "user", "content": a.goal}],
                                custom_inputs={"created_brief_ids": a.created_brief_ids})
    toolbox, llm = default_runtime(req)
    started = time.monotonic()
    items = []
    with mlflow.start_span(name="campaign_agent_cli") as span:
        span.set_inputs({"goal": a.goal})
        for item in run_agent(req, toolbox, llm):
            items.append(item)
            if item["type"] == "function_call":
                print(f"-> {item['name']} {item['arguments'][:300]}", flush=True)
            elif item["type"] == "function_call_output":
                print(f"<- {str(item['output'])[:300]}", flush=True)
        final = next((c["text"] for i in reversed(items) if i["type"] == "message" for c in i["content"]), "")
        span.set_outputs({"answer": final})
        trace_id = span.trace_id
    elapsed = round(time.monotonic() - started, 1)
    print("\n" + final)
    out = ROOT / "runs" / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"goal": a.goal, "elapsed_seconds": elapsed, "trace_id": trace_id,
                               "custom_outputs": custom_outputs(toolbox), "tool_log": toolbox.log,
                               "items": items, "answer": final}, ensure_ascii=False, indent=2, default=str))
    print(f"\nelapsed {elapsed}s, trace {trace_id}, log {out}")


if __name__ == "__main__":
    main()
