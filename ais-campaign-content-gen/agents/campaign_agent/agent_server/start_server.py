"""Agent server: Responses API on /invocations and /responses (mlflow AgentServer) plus a one-page chat UI on /.

Local:  cd agents/campaign_agent && DATABRICKS_CONFIG_PROFILE=fevm-nbo uv run --project ../.. python -m agent_server.start_server
App:    app.yaml runs the same module.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

import mlflow
from fastapi.responses import FileResponse
from mlflow.genai.agent_server import AgentServer

import agent_server.agent  # noqa: F401  registers @invoke and @stream

log = logging.getLogger(__name__)


def setup_tracing() -> None:
    """Traces go to the Campaign Studio trace experiment. Tracing failures never stop the agent."""
    experiment_id = os.environ.get("MLFLOW_EXPERIMENT_ID")
    if not experiment_id:
        return
    try:
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", "databricks"))
        mlflow.set_experiment(experiment_id=experiment_id)
        mlflow.openai.autolog()
    except Exception as exc:  # noqa: BLE001
        log.warning("MLflow tracing disabled: %s", exc)


setup_tracing()
agent_server = AgentServer("ResponsesAgent")
app = agent_server.app
INDEX = Path(__file__).parent / "static" / "index.html"


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(INDEX)


def main() -> None:
    agent_server.run(app_import_string="agent_server.start_server:app")


if __name__ == "__main__":
    main()
