"""Creates the trace experiment bound to Unity Catalog tables <catalog>.<schema>.traces_otel_*, and prints its id.

Databricks Apps cannot reach the presigned cloud-storage URLs an artifact-backed experiment uploads spans to, so the app's
spans must go to UC tables through the workspace OTLP endpoint. A binding can only be set when the experiment is created,
so each deployment gets its own experiment. set_experiment is an upsert, so reruns are safe and print the same id.

    DATABRICKS_CONFIG_PROFILE=<p> uv run python scripts/setup_traces.py --catalog <c> --schema <s> --name /Shared/<app>-traces

The last line of output is the experiment id; scripts/bootstrap.sh stores it as the bundle variable experiment_id.
"""

import argparse

import mlflow
from mlflow.entities.trace_location import UnityCatalog

parser = argparse.ArgumentParser()
parser.add_argument("--catalog", required=True)
parser.add_argument("--schema", required=True)
parser.add_argument("--name", required=True, help="experiment workspace path, for example /Shared/campaign-studio-traces")
args = parser.parse_args()

mlflow.set_tracking_uri("databricks")
experiment = mlflow.set_experiment(args.name, trace_location=UnityCatalog(args.catalog, args.schema, table_prefix="traces"))
print(experiment.trace_location)
print(experiment.experiment_id)
