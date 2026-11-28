import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "jobs"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402


@pytest.fixture()
def job(tmp_path, monkeypatch, briefs):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    from campaign_core import pipeline, storage

    storage.get_store.cache_clear()
    store = storage.get_store()
    for b in briefs.values():
        store.upsert_brief(b)
    generated = []

    def generate_comm_plan(brief, **kw):
        generated.append(brief.brief_id)
        return make_plan(brief, tag=f"job{len(generated)}")

    monkeypatch.setattr(pipeline, "generate_comm_plan", generate_comm_plan)
    import generate_campaigns

    def run(*argv):
        generate_campaigns.main(["--app_dir", str(ROOT / "app"), "--with_images", "false", "--with_judge", "false",
                                 *argv])

    yield store, run, generated
    storage.get_store.cache_clear()


def test_job_never_replaces_a_plan_without_force(job, briefs, capsys):
    from campaign_core import plan_history

    store, run, generated = job
    reviewed = make_plan(briefs["postpaid-seg3-399"], tag="reviewed")
    store.save_plan(reviewed)
    store.upsert_brief(briefs["prepaid-seg1-220"].model_copy(update={"status": "in_review"}))

    run()
    assert generated == ["postpaid-seg2-fixxy499"], "generated briefs are not selected; a ready brief with a plan is skipped"
    assert "[postpaid-seg3-399] skipped" in capsys.readouterr().out
    assert store.load_plan("postpaid-seg3-399") == reviewed
    assert store.get_brief("postpaid-seg2-fixxy499").status == "in_review"

    run()
    assert generated == ["postpaid-seg2-fixxy499"], "a second run over the same briefs does nothing"

    run("--brief_id", "postpaid-seg3-399", "--force", "true")
    assert generated[-1] == "postpaid-seg3-399"
    assert store.load_plan("postpaid-seg3-399") != reviewed
    [entry] = plan_history.history(store, "postpaid-seg3-399")
    assert entry["messages"] == len(reviewed.messages)
