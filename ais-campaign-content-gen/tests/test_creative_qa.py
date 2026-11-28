import json
from pathlib import Path

import pytest

from campaign_core.creative_qa import classify, repair_finding
from campaign_core.models import Creative, CreativeQAFinding, Issue
from campaign_core.validator import validate_extracted_creative_text

SEG3 = "postpaid-seg3-399"
FIXTURE = Path(__file__).resolve().parent.parent / "app" / "static" / "fixtures" / f"plan_{SEG3}.json"

# Vision-model transcript of MMS_5G_MaxSpeed399_100Min20GB1Mbps_SWifi_CVM_V1_EN.png (Segment 3 re-run, 23 Nov 2026).
REAL_EN = ("5G, right within reach\nOne dial, no SIM change\n20GB\nat 5G max speed\n3GB FREE data, 30 days\n"
           "THB 399/month (excl. VAT)\nYour 5G plan upgrade\nthen unlimited at 1Mbps\n100 mins for all networks\n"
           "Offer ends 9 Oct 2026\nDial *788*1061#")
# Same creative, TH side.
REAL_TH = ("พร้อมสัมผัสความต่างของ 5G หรือยัง?\nฟรีเน็ตความเร็วสูง\n399 บ./เดือน (ไม่รวม VAT) · ไม่ต้องเปลี่ยนซิม\n"
           "เน็ต 5G เต็มสปีด 20GB\nจากนั้น 1Mbps โทร 100 นาที\n3GB\n30 วัน\nรับสิทธิ์ภายใน 9 ต.ค. 2569\nกด *788*1061#")


def _errors(report):
    return [i for i in report.issues if i.severity == "error"]


@pytest.fixture(scope="module")
def creative() -> Creative:
    return Creative.model_validate(json.loads(FIXTURE.read_text())["creatives"][0])


@pytest.mark.parametrize("ussd", ["*788*1061 #", "* 788 * 1061 #", "788*1061#", "*788*1061", "*788 1061#"])
def test_ocr_spacing_of_the_offer_ussd_is_not_a_stray_number(briefs, ussd):
    report = validate_extracted_creative_text(briefs[SEG3], REAL_EN.replace("*788*1061#", ussd), "en")
    assert _errors(report) == []


@pytest.mark.parametrize("cta", ["กด*788*1061#", "กด *๗๘๘*๑๐๖๑#", "กด * 788 * 1061 #"])
def test_thai_cta_variants_of_the_offer_ussd_pass(briefs, cta):
    report = validate_extracted_creative_text(briefs[SEG3], REAL_TH.replace("กด *788*1061#", cta), "th")
    assert _errors(report) == []


def test_thai_digit_price_and_date_are_checked_as_numbers(briefs):
    thai = REAL_TH.replace("399 บ.", "๓๙๙ บ.").replace("9 ต.ค. 2569", "๙ ต.ค. ๒๕๖๙")
    assert _errors(validate_extracted_creative_text(briefs[SEG3], thai, "th")) == []
    wrong = REAL_TH.replace("399 บ.", "๔๙๙ บ.").replace("9 ต.ค. 2569", "๑๙ ต.ค. ๒๕๖๙")
    messages = " | ".join(i.message for i in _errors(validate_extracted_creative_text(briefs[SEG3], wrong, "th")))
    assert "Price '499 บ.'" in messages and "Date '19 ต.ค. 2569'" in messages


def test_a_different_ussd_is_still_reported_as_a_wrong_ussd(briefs):
    report = validate_extracted_creative_text(briefs[SEG3], REAL_EN.replace("*788*1061#", "* 788 * 9999 #"), "en")
    assert [i.message for i in _errors(report)] == ["USSD '*788*9999#' is wrong; use *788*1061#."]


def test_wrong_value_in_the_copy_is_a_copy_mismatch_on_that_field(briefs, creative):
    bad = creative.model_copy(update={"copy_en": creative.copy_en.model_copy(update={"cta": "Dial *788*9999#"})})
    issue = _errors(validate_extracted_creative_text(briefs[SEG3], REAL_EN.replace("*788*1061#", "*788*9999#"), "en"))[0]
    assert classify(issue, briefs[SEG3], bad) == {"kind": "copy_mismatch", "field": "cta",
                                                  "expected": "*788*1061#", "found": "*788*9999#"}


def test_misread_of_correct_copy_is_ocr_noise(briefs, creative):
    issue = Issue(severity="error", rule="R13", message="Number '1067' is not part of the offer. Remove it.", language="en")
    assert classify(issue, briefs[SEG3], creative)["kind"] == "ocr_noise"


def test_end_date_in_copy_but_missing_on_image_is_render_clipped(briefs, creative):
    report = validate_extracted_creative_text(briefs[SEG3], REAL_EN.replace("Offer ends 9 Oct 2026\n", ""), "en")
    issue = next(i for i in report.issues if i.message.startswith("No offer end date"))
    assert classify(issue, briefs[SEG3], creative) == {"kind": "render_clipped", "field": "footer",
                                                       "expected": "9 Oct 2026"}


def test_without_the_creative_a_finding_needs_a_human(briefs):
    issue = Issue(severity="error", rule="R13", message="Number '1067' is not part of the offer.", language="en")
    assert classify(issue, briefs[SEG3], None)["kind"] == "needs_human"


def test_repair_list_lines_up_with_report_issues(briefs, creative):
    text = REAL_EN.replace("Offer ends 9 Oct 2026\n", "")
    finding = CreativeQAFinding(file_name=f"{creative.file_stem}_EN.png", language="en", extracted_text=text,
                                report=validate_extracted_creative_text(briefs[SEG3], text, "en"))
    out = repair_finding(finding, briefs[SEG3], creative).model_dump(mode="json")
    assert out["creative_id"] == creative.creative_id
    assert len(out["repair"]) == len(out["report"]["issues"]) and out["repair"][0]["kind"] == "render_clipped"
