import io
import os
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from campaign_core import art_direction as ad  # noqa: E402
from campaign_core.models import CampaignBrief, Creative, DataTier, Freebie, Offer, Stage, Voice  # noqa: E402

live = pytest.mark.skipif(os.getenv("LIVE") != "1", reason="set LIVE=1 to call Databricks serving endpoints")


def _brief() -> CampaignBrief:
    return CampaignBrief(
        brief_id="t1",
        campaign_name="Seg3 299 to 399",
        segment_name="Segment 3 | THB 299",
        segment_description="4G postpaid",
        launch_date=date(2026, 9, 1),
        stages=[
            Stage(key="S1", send_offset="D0", tone="Gift-led offer", objective="Free 3GB gift",
                  cta_strength="soft", channels=["MMS"]),
            Stage(key="S7", send_offset="D1+6", tone="Urgency - final call", objective="Last day",
                  cta_strength="final", channels=["PNS"]),
        ],
        offer=Offer(
            offer_id="P1", plan_code="5G_399", plan_name_en="5G", plan_name_th="5G", product_line="postpaid",
            current_price_thb=299, target_price_thb=399, vat_mode="excl",
            data_tiers=[DataTier(amount_gb=20, speed="5G max"), DataTier(amount_gb=None, speed="1Mbps")],
            voice=Voice(all_networks_min=100),
            freebies=[Freebie(kind="data", name_en="3GB high-speed data", name_th="เน็ต 3GB", data_gb=3, validity_days=30)],
            activation_next_billing_cycle=True, ussd="*788*1061#", action_link=None, offer_end_date=date(2026, 10, 9),
        ),
    )


def _creative(**kw) -> Creative:
    base = dict(creative_id="c1", brief_id="t1", message_id="MMS-S1", channel="MMS", variant=1, template="hero_stat",
                theme="sky", copy_th=None, copy_en=None, background_path=None, scene_prompt="", file_stem="MMS_5G_399_V1")
    return Creative(**{**base, **kw})


def test_pick_concepts_matches_stage_tone():
    brief = _brief()
    assert ad.pick_concepts(brief.stages[0], "postpaid", 2)[0] in {"neon_gift_box", "cloud_lounger", "cyber_cubes"}
    final = ad.pick_concepts(brief.stages[1], "postpaid", 2)
    assert set(final) <= {"final_day_magnifier", "balloon_release"}
    assert "final_day_magnifier" not in ad.pick_concepts(brief.stages[1], "postpaid", 2, exclude=["final_day_magnifier"])


def test_concepts_reference_known_templates_and_themes():
    for c in ad.CONCEPTS.values():
        assert set(c.templates) <= set(ad.LAYOUTS)
        assert set(c.themes) <= set(ad.THEMES)


def test_scene_prompt_falls_back_and_ends_with_constraints(monkeypatch):
    def boom():
        raise RuntimeError("no endpoint")

    monkeypatch.setattr(ad, "_client", boom)
    prompt = ad.scene_prompt(_brief(), _creative(template="gift_card", theme="neon"))
    assert prompt.endswith(ad.HARD_CONSTRAINTS)
    assert "glowing" in prompt and "right 50%" in prompt


@live
def test_scene_prompt_live():
    prompt = ad.scene_prompt(_brief(), _creative())
    assert prompt.endswith(ad.HARD_CONSTRAINTS)
    assert "left 45%" in prompt


@live
def test_clean_background_live():
    from PIL import Image

    from campaign_core import image_gen as ig

    prompt = ad.scene_prompt(_brief(), _creative(template="lifestyle", theme="sky", concept="balloon_release"))
    png, meta = ig.generate_clean_background(prompt, fast=True)
    assert Image.open(io.BytesIO(png)).size == (1040, 1040)
    assert 1 <= meta["attempts"] <= 2
    assert meta["model"] == ig.image_model(True)
    assert len(meta["leaks"]) == meta["attempts"]


@live
def test_detect_text_leak_flags_sample_creative():
    from campaign_core import image_gen as ig

    samples = sorted(Path("/tmp/ais_inputs/samples/Campaign Assets").glob("*/Images/MMS/*.jpg"))
    if not samples:
        pytest.skip("sample creatives not present")
    assert ig.detect_text_leak(samples[0].read_bytes()) is True
