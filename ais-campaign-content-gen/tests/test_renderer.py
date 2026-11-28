from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright")
# pyproject puts only app/ on the test path; the renderer package sits at the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image

from renderer import STATIC_DIR, Renderer, find_creative, load_placement
from renderer.__main__ import main as cli

FIXTURES = STATIC_DIR / "fixtures"
PLAN = json.loads((FIXTURES / "plan_prepaid-seg1-220.json").read_text())
BACKGROUND = (FIXTURES / "backgrounds" / "cyber_cubes.jpg").read_bytes()


@pytest.fixture(scope="module")
def renderer():
    with Renderer() as r:
        yield r


def first(template: str) -> dict:
    return next(c for c in PLAN["creatives"] if c["template"] == template)


def size(png: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(png)).size


@pytest.mark.parametrize("template", ["hero_stat", "lifestyle", "gift_card", "phone_hero"])
@pytest.mark.parametrize("lang", ["th", "en"])
def test_every_template_renders_a_complete_square(renderer, template, lang):
    creative = first(template)
    out = renderer.render(creative, lang)
    assert size(out.png) == (1040, 1040)
    assert out.file_name == f"{creative['file_stem']}_{lang.upper()}.png"
    blocks = {r["block"] for r in out.report}
    assert {"headline", "cta", "brand_logo"} <= blocks, blocks


def test_same_input_gives_identical_png(renderer):
    creative = first("hero_stat")
    assert renderer.render(creative, "th").png == renderer.render(creative, "th").png


def test_missing_language_copy_raises(renderer):
    with pytest.raises(ValueError, match="no en copy"):
        renderer.render({**first("hero_stat"), "copy_en": None}, "en")


def test_wide_placement_uses_its_own_size(renderer):
    out = renderer.render(first("lifestyle"), "th", placement=load_placement("mobile_banner"))
    assert size(out.png) == (1200, 628)
    assert out.file_name.endswith("_TH_mobile_banner.png")


def test_unknown_creative_and_placement_are_rejected():
    with pytest.raises(KeyError):
        find_creative(PLAN, "nope")
    with pytest.raises(ValueError, match="unknown placement"):
        load_placement("billboard")


def test_background_comes_from_the_asset_reader():
    seen = []

    def reader(path: str) -> bytes:
        seen.append(path)
        return BACKGROUND

    creative = {**first("hero_stat"), "background_path": "/Volumes/x/backgrounds/a.png"}
    with Renderer(asset_reader=reader) as r:
        with_bg = r.render(creative, "th").png
        procedural = r.render({**creative, "background_path": None}, "th").png
    assert seen == ["/Volumes/x/backgrounds/a.png"]
    assert with_bg != procedural


def test_cli_writes_the_png(tmp_path: Path, capsys):
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(PLAN, ensure_ascii=False))
    out = tmp_path / "x.png"
    creative = first("gift_card")
    assert cli(["--brief", str(plan), "--creative", creative["creative_id"], "--lang", "th", "--out", str(out)]) == 0
    assert size(out.read_bytes()) == (1040, 1040)
    assert json.loads(capsys.readouterr().out)["file_name"] == f"{creative['file_stem']}_TH.png"


def test_job_task_renders_and_records_every_creative(tmp_path, monkeypatch):
    from campaign_core.models import CommPlan
    from campaign_core.storage import LocalStore, rendered_path

    from renderer import job_task

    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    plan = CommPlan.model_validate({**PLAN, "creatives": PLAN["creatives"][:2]})
    LocalStore(tmp_path).save_plan(plan)
    job_task.main(["--brief_id", plan.brief_id, "--languages", "th,en"])
    store = LocalStore(tmp_path)
    rendered = json.loads((tmp_path / "rendered.json").read_text())
    for c in plan.creatives:
        for lang in ("th", "en"):
            assert size(store.read_file(rendered_path(c, lang))) == (1040, 1040)
            assert rendered[c.creative_id][lang] == rendered_path(c, lang)


def test_render_spec_returns_png_bytes():
    import renderer

    creative = first("phone_hero")
    png = renderer.render({"brief_id": PLAN["brief_id"], "creative": creative, "language": "th"})
    assert size(png) == (1040, 1040)
    with pytest.raises(ValueError, match="belongs to"):
        renderer.render({"brief_id": "other-brief", "creative": creative, "language": "th"})


def test_campaign_run_seam_renders_a_typed_creative():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    from campaign_core import render as seam
    from campaign_core.models import Creative

    creative = Creative.model_validate(first("phone_hero"))
    png = seam.render(seam.RenderSpec(brief_id=PLAN["brief_id"], creative=creative, language="th"))
    assert size(png) == (1040, 1040)
