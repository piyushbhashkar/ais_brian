"""campaign_run job tasks against a LocalStore with fake model calls: the full chain, and retries that converge."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_export import make_plan  # noqa: E402

from campaign_core import campaign_run, render  # noqa: E402
from campaign_core.campaign_run import Deps, RunLog, RunRecord, StepFailed  # noqa: E402
from campaign_core.models import CreativeQAFinding, ValidationReport  # noqa: E402
from campaign_core.storage import now_utc  # noqa: E402

BRIEF = "postpaid-seg3-399"


class Fakes:
    def __init__(self):
        self.generated, self.painted, self.rendered, self.checked = [], [], [], []
        self.fail_render: set[str] = set()
        self.fail_paint: set[str] = set()

    def deps(self) -> Deps:
        return Deps(generate_comm_plan=self.generate, scene_prompt=lambda brief, c: f"scene for {c.creative_id}",
                    paint_background=self.paint, render=self.render, qa_creative=self.qa)

    def generate(self, brief, **kw):
        self.generated.append(brief.brief_id)
        kw["progress"]("writing copy")
        return make_plan(brief).model_copy(update={"generated_at": now_utc()})

    def paint(self, prompt):
        cid = prompt.removeprefix("scene for ")
        if cid in self.fail_paint:
            raise RuntimeError("image endpoint 429")
        self.painted.append(cid)
        return b"bg:" + cid.encode()

    def render(self, spec):
        if spec.creative.creative_id in self.fail_render:
            raise RuntimeError("renderer crashed")
        self.rendered.append((spec.creative.creative_id, spec.language))
        return f"png:{spec.creative.creative_id}:{spec.language}".encode()

    def qa(self, brief, data, file_name, creative=None):
        self.checked.append(file_name)
        return CreativeQAFinding(file_name=file_name, language="th", extracted_text=data.decode(),
                                 report=ValidationReport(passed=True, issues=[]))


@pytest.fixture()
def env(tmp_path, monkeypatch, briefs):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    from campaign_core import storage

    storage.get_store.cache_clear()
    store = storage.get_store()
    brief = briefs[BRIEF].model_copy(update={"status": "ready", "creative_languages": ["th"]})
    store.upsert_brief(brief)
    request = campaign_run.request_for(brief)
    RunLog(store).save(RunRecord(request=request, created_at=now_utc() - timedelta(seconds=1)))
    fakes = Fakes()

    def task(step):
        return campaign_run.run_task(step, request.run_key, BRIEF, store=store, deps=fakes.deps(), job_run_id=77)

    yield store, request, fakes, task
    storage.get_store.cache_clear()


def record(store, key):
    return RunLog(store).find(key, BRIEF)


def test_run_key_names_one_run_per_brief_version_and_schedule(briefs):
    brief = briefs[BRIEF]
    at = datetime(2026, 11, 23, 9, 30, 12, tzinfo=timezone.utc)
    key = campaign_run.request_for(brief, scheduled_for=at).run_key
    assert campaign_run.is_run_key(key)
    assert campaign_run.request_for(brief, scheduled_for=at + timedelta(seconds=40)).run_key == key, "same minute"
    assert campaign_run.request_for(brief.model_copy(update={"status": "in_review"}), scheduled_for=at).run_key == key
    others = {
        campaign_run.request_for(brief, scheduled_for=at + timedelta(minutes=1)).run_key,
        campaign_run.request_for(brief, scheduled_for=at, variants_per_message=3).run_key,
        campaign_run.request_for(brief.model_copy(update={"brand_notes": "new tone"}), scheduled_for=at).run_key,
        campaign_run.request_for(brief.model_copy(update={"offer": brief.offer.model_copy(
            update={"target_price_thb": 349.0})}), scheduled_for=at).run_key,
    }
    assert key not in others and len(others) == 4


def test_full_chain_saves_plan_pngs_and_verdicts_then_holds_for_review(env):
    store, request, fakes, task = env
    for step in campaign_run.STEPS:
        task(step)

    plan = store.load_plan(BRIEF)
    assert fakes.generated == [BRIEF]
    assert all(c.background_path for c in plan.creatives)
    assert sorted(fakes.rendered) == sorted((c.creative_id, "th") for c in plan.creatives)
    for c in plan.creatives:
        [(_, path)] = campaign_run.render_targets(store.get_brief(BRIEF), c)
        assert store.read_file(path) == f"png:{c.creative_id}:th".encode()
        assert c.qa is not None and c.qa.verdict == "checked"
    assert store.get_brief(BRIEF).status == "in_review"
    done = record(store, request.run_key)
    assert done.state == "held" and done.finished_at is not None and done.job_run_id == 77
    assert "passed" in done.progress


def test_every_task_run_twice_does_no_work_the_second_time(env):
    store, request, fakes, task = env
    for step in campaign_run.STEPS:
        task(step)
    calls = (list(fakes.generated), list(fakes.painted), list(fakes.rendered), list(fakes.checked))
    for step in campaign_run.STEPS:
        outcome = task(step)
        assert outcome.done == 0, f"{step} redid work on a retry"
    assert (fakes.generated, fakes.painted, fakes.rendered, fakes.checked) == calls


def test_failed_render_records_failure_and_the_retry_renders_only_what_is_missing(env):
    store, request, fakes, task = env
    task("generate")
    task("paint")
    creatives = store.load_plan(BRIEF).creatives
    broken = creatives[-1].creative_id
    fakes.fail_render = {broken}

    with pytest.raises(RuntimeError, match="renderer crashed"):
        task("render")
    failed = record(store, request.run_key)
    assert failed.state == "failed" and "render" in failed.error
    before = len(fakes.rendered)
    assert before == len(creatives) - 1

    fakes.fail_render = set()
    outcome = task("render")
    assert fakes.rendered[before:] == [(broken, "th")]
    assert (outcome.done, outcome.skipped) == (1, len(creatives) - 1)
    assert record(store, request.run_key).state == "rendering"


def test_failed_paint_keeps_the_painted_backgrounds(env):
    store, request, fakes, task = env
    task("generate")
    first = store.load_plan(BRIEF).creatives[0].creative_id
    fakes.fail_paint = {first}
    with pytest.raises(StepFailed, match="1 of"):
        task("paint")
    painted = list(fakes.painted)
    assert first not in painted and painted

    fakes.fail_paint = set()
    task("paint")
    assert fakes.painted[len(painted):] == [first]


def test_an_edit_after_render_renders_a_new_png_and_a_new_verdict(env):
    store, request, fakes, task = env
    for step in campaign_run.STEPS:
        task(step)
    c = store.load_plan(BRIEF).creatives[0]
    edited = c.copy_th.model_copy(update={"headline": "new headline"})
    store.upsert_creative(c.model_copy(update={"copy_th": edited, "qa": None}))
    rendered, checked = len(fakes.rendered), len(fakes.checked)

    assert task("render").done == 1
    assert task("qa").done == 1
    assert fakes.rendered[rendered:] == [(c.creative_id, "th")]
    assert len(fakes.checked) == checked + 1


def test_render_seam_names_the_missing_renderer(briefs):
    plan = make_plan(briefs[BRIEF])
    spec = render.RenderSpec(BRIEF, plan.creatives[0], "th")
    try:
        import renderer  # noqa: F401
    except ImportError:
        with pytest.raises(NotImplementedError, match="prod-renderer"):
            render.render(spec)
    else:
        pytest.skip("a renderer package is installed")


def test_job_entry_runs_each_task_from_its_bundle_parameters(env, monkeypatch, capsys):
    store, request, fakes, _ = env
    monkeypatch.setattr(campaign_run.Deps, "default", classmethod(lambda cls: fakes.deps()))
    sys.path.insert(0, str(ROOT / "jobs"))
    import importlib

    entry = importlib.import_module("campaign_run")
    assert entry is not campaign_run
    for step in campaign_run.STEPS:
        entry.main(["--task", step, "--run_key", request.run_key, "--brief_id", BRIEF, "--job_run_id", "912",
                    "--app_dir", str(ROOT / "app")])
    assert f"[{BRIEF}] publish: 1 done" in capsys.readouterr().out
    done = record(store, request.run_key)
    assert done.state == "held" and done.job_run_id == 912
