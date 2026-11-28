from __future__ import annotations

import json
from pathlib import Path

import pytest

from campaign_core.models import CampaignBrief, MessageCopy

DATA = Path(__file__).resolve().parent.parent / "data"

try:
    import mlflow

    mlflow.tracing.disable()  # scripted-endpoint tests would otherwise write traces into ./mlruns
except ImportError:
    pass


@pytest.fixture(scope="session")
def briefs() -> dict[str, CampaignBrief]:
    raw = json.loads((DATA / "sample_briefs.json").read_text())
    return {b["brief_id"]: CampaignBrief.model_validate(b) for b in raw}


@pytest.fixture(scope="session")
def golden() -> list[tuple[str, MessageCopy]]:
    raw = json.loads((DATA / "golden_messages.json").read_text())
    return [(m["brief_id"], MessageCopy.model_validate(m)) for m in raw]


@pytest.fixture
def golden_message(golden):
    def find(brief_id: str, message_id: str) -> MessageCopy:
        return next(m for b, m in golden if b == brief_id and m.message_id == message_id).model_copy()
    return find


@pytest.fixture(params=["local", "lakebase"])
def store_mode(request, tmp_path, monkeypatch):
    """Runs a test once on LocalStore and once on LakebaseStore over the SQLite stand-in for Postgres."""
    monkeypatch.setenv("STORAGE", request.param)
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    if request.param == "lakebase":
        monkeypatch.setenv("LAKEBASE_SQLITE_PATH", str(tmp_path / "store" / "lakebase.sqlite"))
    from campaign_core import lakebase, storage

    storage.get_store.cache_clear()
    lakebase.reset()
    yield request.param
    storage.get_store.cache_clear()
    lakebase.reset()
