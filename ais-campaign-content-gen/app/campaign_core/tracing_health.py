"""Trace export health for /api/health.

mlflow's exporters catch every export failure and only log it, and the UC table exporter logs the first failure at
WARNING and every later one at DEBUG. So the outcome is recorded where the network call happens, on the
TracingClient methods the exporters call (mlflow-skinny 3.18): MlflowV3SpanExporter._log_trace calls start_trace and
_upload_trace_data, and both exporters' _log_spans call log_spans. Only log_spans and _upload_trace_data carry span
data, so only they mark an export ok; any of the three can record a failure.
"""
from __future__ import annotations

import functools
import os
import threading
from datetime import datetime

from .storage import now_utc

DATA_CALLS = ("log_spans", "_upload_trace_data")
CALLS = (*DATA_CALLS, "start_trace")
# Exporters treat these as "the store has no span-level API" and fall back; they are not failures.
UNSUPPORTED = "REST OTLP span logging is not supported"

_lock = threading.Lock()
_ok_at: datetime | None = None
_error: str | None = None
_error_at: datetime | None = None
_error_count = 0


def record(ok: bool, error: BaseException | None = None) -> None:
    global _ok_at, _error, _error_at, _error_count
    with _lock:
        if ok:
            _ok_at = now_utc()
        else:
            _error, _error_at, _error_count = f"{type(error).__name__}: {error}"[:500], now_utc(), _error_count + 1


def _watch(name: str, fn):
    @functools.wraps(fn)
    def call(self, *args, **kwargs):
        try:
            result = fn(self, *args, **kwargs)
        except NotImplementedError:
            raise
        except Exception as exc:
            if UNSUPPORTED not in str(exc):
                record(False, exc)
            raise
        if name in DATA_CALLS:
            record(True)
        return result

    call.__health_watched__ = True
    return call


def install() -> None:
    """Wraps the TracingClient calls once per process; a second call is a no-op."""
    from mlflow.tracing.client import TracingClient

    for name in CALLS:
        fn = getattr(TracingClient, name)
        if not getattr(fn, "__health_watched__", False):
            setattr(TracingClient, name, _watch(name, fn))


def _destination() -> str | None:
    """The UC spans table when traces go to Unity Catalog, `mlflow_experiment` otherwise, None before the first trace
    (mlflow resolves the experiment's trace location when it starts its tracer)."""
    try:
        from mlflow.tracing import provider

        dest = provider._MLFLOW_TRACE_USER_DESTINATION.get()
        if dest is not None and hasattr(dest, "full_otel_spans_table_name"):
            return dest.full_otel_spans_table_name
        return "mlflow_experiment" if provider.provider.once._done else None
    except Exception:  # mlflow internals moved: report unknown rather than fail /api/health
        return None


def _enabled() -> bool:
    try:
        from mlflow.tracing.provider import is_tracing_enabled

        return is_tracing_enabled()
    except ImportError:
        return False


def status() -> dict:
    """`enabled` is mlflow's own tracer state; experiment_id is MLFLOW_EXPERIMENT_ID (None means mlflow's default)."""
    enabled = _enabled()
    experiment_id = os.getenv("MLFLOW_EXPERIMENT_ID") or None
    with _lock:
        ok_at, error, error_at, count = _ok_at, _error, _error_at, _error_count
    return {
        "enabled": enabled,
        "ok": error_at is None or (ok_at is not None and ok_at > error_at),
        "experiment_id": experiment_id,
        "destination": _destination() if enabled else None,
        "last_export_ok_at": ok_at.isoformat() if ok_at else None,
        "last_export_error": error,
        "last_export_error_at": error_at.isoformat() if error_at else None,
        "error_count": count,
    }
