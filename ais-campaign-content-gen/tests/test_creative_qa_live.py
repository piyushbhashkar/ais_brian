import os
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from campaign_core import creative_qa  # noqa: E402
from campaign_core.models import CampaignBrief, DataTier, Freebie, Offer, Stage, Voice  # noqa: E402

pytestmark = pytest.mark.skipif(os.getenv("LIVE") != "1", reason="set LIVE=1 to call Databricks serving endpoints")

SAMPLES = Path("/tmp/ais_inputs/samples/Campaign Assets/Postpaid/Images")
EN_DEFECTS = SAMPLES / "MMS" / "MMS_P230820119_5G_MaxSP_399_V2_EN.jpg"
TH_DEFECTS = SAMPLES / "PNS" / "PNS_P230820119_5G_MaxSP_399_V4_TH.jpg"


def _segment3_brief() -> CampaignBrief:
    return CampaignBrief(
        brief_id="seg3-test",
        campaign_name="Segment 3 299 to 399",
        segment_name="Segment 3 | THB 299 | 4G Fixed Speed UL 1-20Mbps",
        segment_description="Postpaid 4G fixed-speed users",
        launch_date=date(2026, 9, 10),
        stages=[
            Stage(key="S1", send_offset="D1", tone="Gift-led offer", objective="Free 3GB gift",
                  cta_strength="soft", channels=["MMS", "PNS"]),
        ],
        offer=Offer(
            offer_id="5G_MaxSpeed399_100Min20GB1Mbps_SWifi_CVM",
            plan_code="5G_MaxSpeed399_100Min20GB1Mbps_SWifi_CVM",
            plan_name_en="5G",
            plan_name_th="5G",
            product_line="postpaid",
            current_price_thb=299,
            target_price_thb=399,
            vat_mode="excl",
            data_tiers=[DataTier(amount_gb=20, speed="5G max"), DataTier(amount_gb=None, speed="1Mbps")],
            voice=Voice(all_networks_min=100),
            freebies=[Freebie(kind="data", name_en="3GB high-speed data", name_th="เน็ตความเร็วสูง 3GB",
                              data_gb=3, validity_days=30)],
            activation_next_billing_cycle=True,
            ussd="*788*1061#",
            action_link=None,
            offer_end_date=date(2026, 10, 9),
        ),
    )


def _needs(path: Path) -> bytes:
    if not path.exists():
        pytest.skip(f"sample creative missing: {path}")
    return path.read_bytes()


def test_extract_text_transcribes_english_typo_and_date_as_printed():
    out = creative_qa.extract_text(_needs(EN_DEFECTS))

    assert out["language"] == "en"
    assert "Hight-speed" in out["full_text"]
    assert "29 Sep 2026" in out["full_text"]
    assert "*788*1061#" in out["full_text"]
    assert {b["role"] for b in out["blocks"]} <= set(creative_qa.BlockRole.__args__)


def test_extract_text_keeps_thai_tone_marks():
    out = creative_qa.extract_text(_needs(TH_DEFECTS))

    assert "รับสิทธิ์ภายใน 29 ก.ย. 2569" in out["full_text"]
    assert "เพิ่มเพียง 100 บ." in out["full_text"]
    assert "(ไม่รวม VAT)" in out["full_text"]


def test_qa_creative_flags_wrong_end_date_and_validity():
    finding = creative_qa.qa_creative(_segment3_brief(), _needs(TH_DEFECTS), TH_DEFECTS.name)

    assert finding.language == "th"
    assert not finding.report.passed
    errors = " ".join(i.message for i in finding.report.issues if i.severity == "error")
    assert "29" in errors
    assert "3" in errors
