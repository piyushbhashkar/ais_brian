"""Trace export failures reach /api/health through the real mlflow exporters, with only the store's network call faked."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

mlflow = pytest.importorskip("mlflow")
SqlAlchemyStore = pytest.importorskip("mlflow.store.tracking.sqlalchemy_store").SqlAlchemyStore

from campaign_core import llm, tracing_health  # noqa: E402,F401  (llm installs the hook)


@pytest.fixture()
def tracing(tmp_path, monkeypatch):
    for name, value in (("_ok_at", None), ("_error", None), ("_error_at", None), ("_error_count", 0)):
        monkeypatch.setattr(tracing_health, name, value)
    monkeypatch.setenv("MLFLOW_EXPERIMENT_ID", "")
    previous_uri = mlflow.get_tracking_uri()
    mlflow.set_tracking_uri(f"sqlite:///{tmp_path}/mlflow.db")
    mlflow.set_experiment("health")
    mlflow.tracing.reset()
    mlflow.tracing.enable()
    yield
    mlflow.tracing.disable()
    mlflow.set_tracking_uri(previous_uri)


def refuse(self, *args, **kwargs):
    raise ConnectionError("Connection refused: presigned upload to workspace storage")


def one_trace():
    with llm.trace_run("generate_plan", brief_id="b1", run_id="r1"):
        with mlflow.start_span("chat_json"):
            pass
    mlflow.flush_trace_async_logging()


def test_export_failure_shows_in_health_until_an_export_succeeds(tracing, monkeypatch):
    one_trace()
    healthy = tracing_health.status()
    assert healthy["ok"] and healthy["last_export_ok_at"] and healthy["error_count"] == 0
    assert healthy["destination"] == "mlflow_experiment"

    with monkeypatch.context() as m:
        m.setattr(SqlAlchemyStore, "log_spans", refuse)
        m.setattr(SqlAlchemyStore, "start_trace", refuse)
        one_trace()
        one_trace()
    failing = tracing_health.status()
    assert failing["ok"] is False
    assert "Connection refused" in failing["last_export_error"]
    assert failing["error_count"] >= 2, "every failed export counts, not only the first one mlflow logs at WARNING"
    assert failing["last_export_ok_at"] == healthy["last_export_ok_at"]

    one_trace()
    recovered = tracing_health.status()
    assert recovered["ok"] and recovered["last_export_ok_at"] > failing["last_export_error_at"]
    assert recovered["error_count"] == failing["error_count"]


def test_uc_table_exporter_failures_are_counted_after_the_first(tracing, monkeypatch, tmp_path):
    """DatabricksUCTableSpanExporter logs the first failure at WARNING and the rest at DEBUG; health sees all of them."""
    from mlflow.entities.span import Span
    from mlflow.tracing.export.uc_table import DatabricksUCTableSpanExporter

    exporter = DatabricksUCTableSpanExporter(tracking_uri=f"sqlite:///{tmp_path}/mlflow.db")
    monkeypatch.setattr(SqlAlchemyStore, "log_spans", refuse)
    with mlflow.start_span("x") as span:
        pass
    for _ in range(3):
        exporter._log_spans("cat.sch.traces_otel_spans", [Span(span._span)])
    failing = tracing_health.status()
    assert failing["ok"] is False and failing["error_count"] == 3


def test_install_is_idempotent():
    from mlflow.tracing.client import TracingClient

    before = TracingClient.log_spans
    tracing_health.install()
    assert TracingClient.log_spans is before


def test_health_reports_tracing(monkeypatch):
    monkeypatch.setenv("MLFLOW_EXPERIMENT_ID", "1234")
    status = tracing_health.status()
    assert status["enabled"] is True and status["experiment_id"] == "1234"
