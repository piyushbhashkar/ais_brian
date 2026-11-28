from datetime import date

import pytest

from campaign_core.guardrails import default_guardrails
from campaign_core.models import CreativeCopy
from campaign_core.prompts import delta_stages, sends_on_last_day, strategy_for
from campaign_core.validator import (
    extract_tokens,
    spelling_issues,
    validate_creative_copy,
    validate_extracted_creative_text,
    validate_message,
    validate_plan,
)

PRE, SEG2, SEG3 = "prepaid-seg1-220", "postpaid-seg2-fixxy499", "postpaid-seg3-399"

_REELSHORT_NO_CANCEL = ["SMS-S2", "MMS-S3", "SMS-S4", "MMS-S5", "SMS-S6", "MMS-S7",
                        "PNS-S2", "PNS-S4", "PNS-S5", "PNS-S6", "PNS-S7"]

# Genuine defects in the Deloitte-approved copy, as (brief, message, rule, language).
EXPECTED_GOLDEN_ERRORS = {
    # Blank English body.
    (PRE, "PNS-S3", "R9", "en"),
    # "เพิ่มเพียง 70 บาท" / "JUST THB 70 more" without the VAT phrase.
    (PRE, "MMS-S5", "R5", "th"), (PRE, "MMS-S5", "R5", "en"),
    (PRE, "PNS-S5", "R5", "th"), (PRE, "PNS-S5", "R5", "en"),
    # ReelShort trial never says the customer can cancel (AIS reviewer rule R11).
    *{(PRE, m, "R11", lang) for m in _REELSHORT_NO_CANCEL for lang in ("th", "en")},
    (PRE, "PNS-S3", "R11", "th"),
    # TH "(ครั้งละ 30 นาที)" is missing from the English copy.
    (SEG2, "MMS-S3", "F2", "en"),
    # Gift-led value push has no end date in either language.
    (SEG2, "PNS-S3", "R7", "th"), (SEG2, "PNS-S3", "R7", "en"),
    (SEG3, "PNS-S3", "R7", "th"), (SEG3, "PNS-S3", "R7", "en"),
    # "เพิ่ม 100 บ." has no VAT phrase and is absent from the English copy.
    (SEG3, "MMS-S2", "R5", "th"), (SEG3, "MMS-S2", "F2", "en"),
    # Thai states the current price "299 บ./เดือน"; the English copy does not.
    (SEG3, "MMS-S3", "F2", "en"),
    # S1 (Deloitte row 5): every postpaid Deloitte SMS runs 181-298 Thai characters and 228-367 English characters
    # against the 50-70 / 100-120 targets, because it carries data tiers, voice and activation detail SMS no longer
    # needs. The prepaid SMS name the ReelShort trial, whose R11 disclosure outranks the length target, so theirs is
    # a warning.
    *{(b, m, "S1", lang) for b, m in ((SEG2, "SMS-S1"), (SEG2, "SMS-S4"), (SEG3, "SMS-S1"), (SEG3, "SMS-S4"))
      for lang in ("th", "en")},
    # G1 (Deloitte row 6, "ห้ามเร่งเกินไป"): the prepaid urgency and final stages use "Don't miss (out)" / "รีบ".
    *{(PRE, m, "G1", "en") for m in ("MMS-S3", "MMS-S5", "MMS-S7", "PNS-S5", "PNS-S6", "PNS-S7", "SMS-S6")},
    *{(PRE, m, "G1", "th") for m in ("MMS-S3", "PNS-S6", "SMS-S6")},
}

G = default_guardrails()
# For tests of other rules on Deloitte's long SMS copy: no SMS length target.
NO_LENGTH = G.model_copy(update={"sms_length": {}})


@pytest.fixture(autouse=True)
def shipped_guardrails(monkeypatch):
    """Pin these tests to data/guardrails.json, whatever a Lakebase config says."""
    monkeypatch.setattr("campaign_core.validator.load_guardrails", lambda **_: G)


def _errors(report):
    return [i for i in report.issues if i.severity == "error"]


def test_golden_copy_raises_only_the_known_deloitte_defects(briefs, golden):
    found = {
        (brief_id, msg.message_id, issue.rule, issue.language)
        for brief_id, msg in golden
        for issue in _errors(validate_message(briefs[brief_id], msg, G))
    }
    assert found == EXPECTED_GOLDEN_ERRORS


def test_golden_set_covers_every_deloitte_message(golden):
    ids = {(b, m.message_id) for b, m in golden}
    assert len(golden) == len(ids) == 37
    assert all(m.header_th is None and m.header_en is None for _, m in golden if m.channel == "SMS")


def test_clean_golden_messages_pass(briefs, golden):
    defective = {(b, m) for b, m, _, _ in EXPECTED_GOLDEN_ERRORS}
    clean = [(b, m) for b, m in golden if (b, m.message_id) not in defective]
    assert len(clean) == 16
    for brief_id, msg in clean:
        assert validate_message(briefs[brief_id], msg, G).passed, msg.message_id


def test_tokens_cover_deloitte_number_formats():
    text = ("220บ.(รวมVAT) THB 220 499 บ./เดือน 15Mbps 3GB 0.99บ./นาที *788*1061# 17 ต.ค. 2569 "
            "9 Oct 2026 5G https://m.ais.co.th/220B_5G_5GB {{first_name}} 30 วัน 24ชม. เดือนที่ 4 3 WHOLE MONTHS")
    got = [(t.kind, t.value) for t in extract_tokens(text)]
    assert got == [
        ("thb", 220), ("thb", 220), ("thb", 499), ("mbps", 15), ("gb", 3), ("thb", 0.99), ("ussd", "*788*1061#"),
        ("date", (17, 10, 2569)), ("date", (9, 10, 2026)), ("link", "https://m.ais.co.th/220B_5G_5GB"),
        ("hours", 720), ("hours", 24), ("month_ordinal", 4), ("months", 3),
    ]


def _mutated(golden_message, brief_id, message_id, old, new, lang="th"):
    msg = golden_message(brief_id, message_id)
    field = f"body_{lang}"
    body = getattr(msg, field)
    assert old in body, f"{old!r} not in {message_id} {field}"
    return msg.model_copy(update={field: body.replace(old, new, 1)})


@pytest.mark.parametrize("brief_id, message_id, old, new, lang, rule", [
    (SEG3, "SMS-S1", "399 บ./เดือน", "349 บ./เดือน", "th", "F1"),
    (SEG3, "SMS-S1", "THB 399/month", "THB 349/month", "en", "F1"),
    (SEG3, "SMS-S1", "20GB", "25GB", "th", "F1"),
    (SEG3, "SMS-S1", "100 mins", "300 mins", "en", "F1"),
    (SEG3, "SMS-S1", "30 days", "3 days", "en", "F1"),
    (SEG3, "SMS-S1", "9 ต.ค. 2569", "29 ก.ย. 2569", "th", "F1"),
    (SEG3, "SMS-S1", "9 ต.ค. 2569", "9 ต.ค. 2026", "th", "F1"),
    (SEG3, "SMS-S1", "9 Oct 2026", "9 Oct 2569", "en", "F1"),
    (SEG3, "SMS-S1", "*788*1061#", "*788*1062#", "th", "F1"),
    (SEG3, "SMS-S1", "1Mbps", "2Mbps", "en", "F1"),
    (SEG3, "SMS-S1", "(ไม่รวม VAT)", "(รวม VAT)", "th", "R5"),
    (SEG3, "SMS-S1", "(ไม่รวม VAT)", "", "th", "R5"),
    (SEG3, "SMS-S1", "(excl. VAT)", "(incl. VAT)", "en", "R5"),
    (SEG3, "SMS-S1", "*788*1061#", "", "th", "R8"),
    (SEG3, "SMS-S1", " ภายใน 9 ต.ค. 2569", "", "th", "R7"),
    (SEG3, "SMS-S1", "399 บ./เดือน (ไม่รวม VAT)", "", "th", "R3"),
    (SEG3, "SMS-S1", "รอบบิลถัดไป", "ทันที", "th", "R6"),
    (SEG2, "SMS-S1", "70GB", "80GB", "en", "F1"),
    (SEG2, "SMS-S1", "(30mins/time)", "(45mins/time)", "en", "F1"),
    (PRE, "SMS-S2", "220บ.(รวมVAT)", "220บ.(ไม่รวมVAT)", "th", "R5"),
    (PRE, "SMS-S2", "39 บ./เดือน", "49 บ./เดือน", "th", "F1"),
    (PRE, "SMS-S2", "0.99บ.", "1.99บ.", "th", "F1"),
    (PRE, "MMS-S3", "https://m.ais.co.th/220B_5G_5GB", "https://m.ais.co.th/199B", "en", "F1"),
    (PRE, "SMS-S6", "17 Oct 2026", "17 Nov 2026", "en", "F1"),
])
def test_mutating_a_golden_fact_raises_an_error(briefs, golden_message, brief_id, message_id, old, new, lang, rule):
    msg = _mutated(golden_message, brief_id, message_id, old, new, lang)
    report = validate_message(briefs[brief_id], msg)
    assert not report.passed
    assert any(i.rule == rule and i.severity == "error" for i in report.issues), report.issues


def test_changing_one_language_only_breaks_bilingual_agreement(briefs, golden_message):
    msg = _mutated(golden_message, SEG3, "SMS-S1", "100 นาที", "", "th")
    rules = {i.rule for i in _errors(validate_message(briefs[SEG3], msg))}
    assert "F2" in rules


def test_bilingual_check_ignores_the_calendar_year(briefs, golden_message):
    report = validate_message(briefs[SEG3], golden_message(SEG3, "SMS-S1"), NO_LENGTH)
    assert report.passed and not any(i.rule == "F2" for i in report.issues)


def test_final_call_may_drop_the_date(briefs, golden_message):
    msg = golden_message(SEG3, "MMS-S6")
    msg = msg.model_copy(update={
        "header_th": "โอกาสสุดท้าย!", "header_en": "Final call!",
        "body_th": msg.body_th.replace(" ภายใน 9 ต.ค. 2569", ""),
        "body_en": msg.body_en.replace(" before 9 Oct 2026", ""),
    })
    report = validate_message(briefs[SEG3], msg)
    assert report.passed, _errors(report)


def test_free_trial_stage_must_not_sell(briefs, golden_message):
    clean = golden_message(PRE, "MMS-S1")
    assert validate_message(briefs[PRE], clean).passed
    selling = clean.model_copy(update={"body_en": clean.body_en + " Sign up now, dial *788*8520#"})
    assert any(i.rule == "R10" and i.severity == "error" for i in validate_message(briefs[PRE], selling).issues)


def test_reelshort_charge_must_be_disclosed(briefs, golden_message):
    msg = _mutated(golden_message, PRE, "SMS-S6", "เดือนที่ 4 ค่าบริการ 39 บ./เดือน ", "", "th")
    messages = [i.message for i in _errors(validate_message(briefs[PRE], msg)) if i.rule == "R11"]
    assert any("เดือนที่ 4 ค่าบริการ 39 บ./เดือน" in m for m in messages)


def test_adding_cancel_disclosure_clears_r11(briefs, golden_message):
    msg = golden_message(PRE, "PNS-S2")
    assert not validate_message(briefs[PRE], msg, G).passed
    msg = msg.model_copy(update={"body_th": msg.body_th + " ยกเลิกได้ภายหลัง", "body_en": msg.body_en + " You can cancel later."})
    assert validate_message(briefs[PRE], msg, G).passed


def test_merge_tags_are_not_numbers(briefs, golden_message):
    msg = golden_message(SEG3, "SMS-S1")
    msg = msg.model_copy(update={"body_th": "{{first_name}} " + msg.body_th, "body_en": "{{first_name}}, " + msg.body_en})
    assert validate_message(briefs[SEG3], msg, NO_LENGTH).passed


def test_english_typo_is_flagged(briefs, golden_message):
    msg = _mutated(golden_message, SEG3, "SMS-S1", "FREE high-speed", "FREE Hight-speed", "en")
    issues = [i for i in validate_message(briefs[SEG3], msg).issues if i.rule == "R12"]
    assert issues and issues[0].severity == "error" and "'High'" in issues[0].message


def test_error_messages_tell_the_writer_what_to_do(briefs, golden_message):
    msg = _mutated(golden_message, SEG3, "SMS-S1", "9 ต.ค. 2569", "9 ต.ค. 2026", "th")
    issue = next(i for i in _errors(validate_message(briefs[SEG3], msg)) if i.rule == "F1")
    assert "9 ต.ค. 2569" in issue.message and "Buddhist Era" in issue.message


SEG3_CREATIVE_TH = CreativeCopy(
    language="th", headline="สัมผัสประสบการณ์ ที่ดียิ่งขึ้นกับ 5G", subheadline="ฟรี เน็ตความเร็วสูง",
    hero_value="3GB", hero_unit="30 วัน", badge="เมื่ออัปแพ็กเกจหลัก", price_main="เพิ่มเพียง 100 บ.",
    price_sub="เป็น 399 บ./เดือน (ไม่รวม VAT)", benefit_main="เน็ต 5G เต็มสปีด 20GB",
    benefit_sub="จากนั้น 1Mbps โทร 100 นาที", footer="รับสิทธิ์ภายใน 9 ต.ค. 2569", cta="กด *788*1061#",
)
SEG3_CREATIVE_EN = CreativeCopy(
    language="en", headline="Unlock", subheadline="your phone's 5G potential.", hero_value="3GB",
    hero_unit="30 days", badge="exclusively for you", price_main="For an extra 100 THB",
    price_sub="to 399 THB/month (excl. VAT)", benefit_main="20GB of 5G data at top speed",
    benefit_sub="then 1Mbps, plus 100 voice mins", footer="Offer ends 9 Oct 2026", cta="CLICK",
)


def test_correct_creative_copy_passes(briefs):
    assert validate_creative_copy(briefs[SEG3], SEG3_CREATIVE_TH, "MMS").passed
    assert validate_creative_copy(briefs[SEG3], SEG3_CREATIVE_EN, "PNS").passed


@pytest.mark.parametrize("cc, update, channel, rule", [
    (SEG3_CREATIVE_TH, {"hero_unit": "3 วัน"}, "MMS", "R13"),
    (SEG3_CREATIVE_TH, {"benefit_main": "เน็ต 5G เต็มสปีด 25GB"}, "MMS", "R13"),
    (SEG3_CREATIVE_TH, {"footer": "รับสิทธิ์ภายใน 29 ก.ย. 2569"}, "MMS", "R13"),
    (SEG3_CREATIVE_TH, {"price_sub": "เป็น 399 บ./เดือน"}, "MMS", "R5"),
    (SEG3_CREATIVE_TH, {"cta": "กดเลย"}, "MMS", "R8"),
    (SEG3_CREATIVE_EN, {"benefit_sub": "then 1Mbps, plus 300 voice mins"}, "PNS", "R13"),
    (SEG3_CREATIVE_EN, {"subheadline": "Free Hight-speed data"}, "PNS", "R12"),
    (SEG3_CREATIVE_EN, {"footer": "Offer ends 9 Oct 2569"}, "PNS", "R13"),
])
def test_creative_copy_mutations_raise_errors(briefs, cc, update, channel, rule):
    report = validate_creative_copy(briefs[SEG3], cc.model_copy(update=update), channel)
    assert any(i.rule == rule and i.severity == "error" for i in report.issues), report.issues


@pytest.mark.parametrize("update, severity", [
    ({"price_main": "399 บ./เดือน (ไม่รวม VAT)", "price_sub": "แพ็กเกจ 5G 399 บ./เดือน (ไม่รวม VAT)"}, "error"),
    ({"benefit_main": "แพ็กเกจ 399 บ. เน็ต 5G เต็มสปีด 20GB"}, "warning"),
    ({"badge": "ฟรี เน็ตความเร็วสูง"}, "warning"),
])
def test_a_field_repeating_another_fields_price_or_wording_is_flagged(briefs, update, severity):
    report = validate_creative_copy(briefs[SEG3], SEG3_CREATIVE_TH.model_copy(update=update), "MMS")
    r14 = [i for i in report.issues if i.rule == "R14"]
    assert [i.severity for i in r14] == [severity], report.issues
    assert severity == "warning" or not report.passed
    assert "rewrite" in r14[0].message.lower() and r14[0].field in r14[0].message


def test_creative_copy_without_repeats_raises_no_r14(briefs):
    assert not [i for i in validate_creative_copy(briefs[SEG3], SEG3_CREATIVE_TH, "MMS").issues if i.rule == "R14"]


# On-image text from the Deloitte Segment 3 samples (transcribed from the JPGs, line breaks as laid out).
SEG3_SAMPLE_TEXTS = {
    "MMS_P230820119_5G_MaxSP_399_V2_TH.jpg": ("th",
        "สัมผัสประสบการณ์ ที่ดียิ่งขึ้นกับ 5G\nฟรี เน็ตความเร็วสูง\n3GB\n30 วัน\nเมื่ออัปแพ็กเกจหลัก\n"
        "เพิ่มเพียง 100 บ.\nเป็น 399 บ./เดือน (ไม่รวม VAT)\nเน็ต 5G เต็มสปีด 20GB\nจากนั้น 1Mbps โทร 100 นาที\n"
        "รับสิทธิ์ภายใน 29 ก.ย. 2569\nกด *788*1061#", {"29 ก.ย. 2569"}),
    "PNS_P230820119_5G_MaxSP_399_V4_EN.jpg": ("en",
        "Unlock\nyour phone's 5G potential.\n3 GB\n3 days\nexclusively\nfor you\nFor an extra 100 THB\n"
        "to 399 THB/month(excl. VAT)\n20GB of 5G data at top speed\nthen 1Mbps, plus 100 voice mins\n"
        "Offer ends 29 Sep 2026\nCLICK", {"3 days", "29 Sep 2026"}),
    "25GB_300min_EN": ("en",
        "Exclusive for you\nGet FREE\n3GB\n30 days\nwhen you upgrade your main package.\nFor an extra 100 THB\n"
        "to 399 THB/month(excl. VAT)\n25GB of 5G data at top speed\nthen 1Mbps, plus 300 voice mins\n"
        "Offer ends 29 Sep 2026\nCLICK", {"25GB", "300 voice mins", "29 Sep 2026"}),
    "25GB_300min_TH": ("th",
        "มือถือคุณพร้อมใช้ 5G แล้ว\nฟรี เน็ตความเร็วสูง\n3GB\n30 วัน\nเมื่ออัปแพ็กเกจหลัก\nเพิ่มเพียง 100 บ.\n"
        "เป็น 399 บ./เดือน (ไม่รวม VAT)\nเน็ต 5G เต็มสปีด 25GB\nจากนั้น 1Mbps โทร 300 นาที\n"
        "รับสิทธิ์ภายใน 29 ก.ย. 2569\nสมัครเลย", {"25GB", "300 นาที", "29 ก.ย. 2569"}),
    "Hight_speed_EN": ("en",
        "Step in to a better experience with 5G\nFree Hight-speed data\n3GB\n30 days\n"
        "when you upgrade your main package.\nFor an extra 100 THB\nto 399 THB/month(excl. VAT)\n"
        "20GB of 5G data at top speed\nthen 1Mbps, plus 100 voice mins\nOffer ends 29 Sep 2026\nDial *788*1061#",
        {"29 Sep 2026", "Hight"}),
}


@pytest.mark.parametrize("name", SEG3_SAMPLE_TEXTS)
def test_segment3_sample_creatives_raise_their_discrepancies(briefs, name):
    language, text, culprits = SEG3_SAMPLE_TEXTS[name]
    report = validate_extracted_creative_text(briefs[SEG3], text, language)
    assert not report.passed
    errors = " | ".join(i.message for i in _errors(report))
    for culprit in culprits:
        assert culprit in errors, (culprit, errors)
    assert len(_errors(report)) == len(culprits)


def test_extracted_text_without_language_still_checks_numbers(briefs):
    report = validate_extracted_creative_text(briefs[SEG3], "เน็ต 5G เต็มสปีด 20GB\nOffer ends 9 Oct 2026\n3 days", None)
    assert [i.rule for i in _errors(report)] == ["R13"]


@pytest.mark.parametrize("name", ["MMS_P230820119_5G_MaxSP_399_V2_TH.jpg", "PNS_P230820119_5G_MaxSP_399_V4_EN.jpg"])
def test_wrong_date_on_creative_is_an_r13_error_without_a_missing_date_warning(briefs, name):
    language, text, _ = SEG3_SAMPLE_TEXTS[name]
    report = validate_extracted_creative_text(briefs[SEG3], text, language)
    assert any(i.rule == "R13" and i.severity == "error" and "end date" in i.message for i in report.issues)
    assert not any("No offer end date" in i.message for i in report.issues), report.issues


def test_creative_without_any_date_warns_that_the_end_date_is_missing(briefs):
    language, text, _ = SEG3_SAMPLE_TEXTS["PNS_P230820119_5G_MaxSP_399_V4_EN.jpg"]
    report = validate_extracted_creative_text(briefs[SEG3], text.replace("Offer ends 29 Sep 2026\n", ""), language)
    r7 = [i for i in report.issues if i.rule == "R7"]
    assert [i.severity for i in r7] == ["warning"] and "9 Oct 2026" in r7[0].message


@pytest.mark.parametrize("phrase", ["100 voice mins", "100 free voice minutes", "100 mins", "100 นาที"])
def test_voice_minutes_on_a_creative_are_read_as_minutes(briefs, phrase):
    report = validate_extracted_creative_text(briefs[SEG3], f"then 1Mbps, plus {phrase}\nOffer ends 9 Oct 2026", "en")
    assert not any(i.rule == "R13" for i in report.issues), report.issues


@pytest.mark.parametrize("language, phrase", [("en", "300 voice mins"), ("th", "300 นาที")])
def test_wrong_minutes_on_a_creative_name_the_plan_value(briefs, language, phrase):
    footer = "Offer ends 9 Oct 2026" if language == "en" else "รับสิทธิ์ภายใน 9 ต.ค. 2569"
    report = validate_extracted_creative_text(briefs[SEG3], f"1Mbps {phrase}\n{footer}", language)
    errors = [i for i in _errors(report) if i.rule == "R13"]
    assert len(errors) == 1 and phrase in errors[0].message and "100 min" in errors[0].message, errors


def test_a_repeated_price_is_reported_once(briefs):
    text = "Your 5G is\njust THB 70 away\nUpgrade for\njust THB 70 more and get 5G\n+ FREE ReelShort for 3 months."
    issues = validate_extracted_creative_text(briefs[PRE], text, "en").issues
    keys = [(i.rule, i.message, i.field, i.language) for i in issues]
    assert len(keys) == len(set(keys))
    assert sum("'THB 70'" in i.message for i in issues if i.rule == "R5") == 1


def _plan(golden, brief_id):
    return [m for b, m in golden if b == brief_id]


def test_golden_plan_lacks_delta_framing_and_repeats_openings(briefs, golden):
    issues = validate_plan(briefs[SEG3], _plan(golden, SEG3))
    assert all(i.severity == "warning" for i in issues)
    assert [i.rule for i in issues if i.rule == "R4"] == ["R4"]
    assert any(i.rule == "P" and i.message.startswith("PNS-S1 repeats the header of MMS-S3") for i in issues)


def test_end_date_before_launch_is_a_plan_error(briefs, golden):
    brief = briefs[SEG3]
    early = brief.model_copy(update={"offer": brief.offer.model_copy(update={"offer_end_date": date(2026, 9, 1)})})
    r7 = [i for i in validate_plan(early, _plan(golden, SEG3)) if i.rule == "R7"]
    assert [(i.severity, i.message) for i in r7] == [
        ("error", "The offer ends 1 Sep 2026 / 1 ก.ย. 2569, before the launch on 10 Sep 2026. Set an end date on or after launch.")]
    assert not any(i.rule == "R7" for i in validate_plan(brief, _plan(golden, SEG3)))


def test_delta_framing_in_two_stages_satisfies_r4(briefs, golden):
    msgs = []
    for m in _plan(golden, SEG3):
        if m.stage_key in ("S3", "S4"):
            m = m.model_copy(update={"body_th": m.body_th + " เพิ่มเพียง 100 บ. (ไม่รวม VAT)",
                                     "body_en": m.body_en + " Just THB 100 more (excl. VAT)."})
        msgs.append(m)
    assert not any(i.rule == "R4" for i in validate_plan(briefs[SEG3], msgs))


def test_per_message_delta_framing_is_only_info(briefs, golden_message):
    r4 = [i for i in validate_message(briefs[SEG3], golden_message(SEG3, "SMS-S1")).issues if i.rule == "R4"]
    assert r4 and all(i.severity == "info" for i in r4)


def test_alarm_clock_is_not_a_typo_of_click():
    assert spelling_issues("Beat the clock: tap now. Clock is ticking.") == []
    assert spelling_issues("Tap to cliek now")[0].severity == "warning"


@pytest.mark.parametrize("en, th", [("AIS has given you 3GB of FREE 5G.", None),
                                    (None, "AIS มอบเน็ต 5G ฟรี 3GB ให้คุณแล้ว")])
def test_granted_trial_wording_variants_satisfy_r10(briefs, golden_message, en, th):
    msg = golden_message(PRE, "MMS-S1")
    msg = msg.model_copy(update={k: v for k, v in (("body_en", en), ("body_th", th)) if v})
    assert not any(i.rule == "R10" for i in validate_message(briefs[PRE], msg).issues)


def test_every_sample_stage_gets_its_own_strategy_and_two_delta_stages(briefs):
    for brief in briefs.values():
        keys = [strategy_for(s).key for s in brief.stages]
        assert len(set(keys)) == len(keys), keys
        assert len(delta_stages(brief)) == 2
    assert [strategy_for(s).key for s in briefs[PRE].stages] == [
        "free_trial", "continuity", "playful_prompt", "gift_value", "playful_imagery", "urgency", "final_call"]


def test_final_call_before_the_end_date_is_not_the_last_day(briefs):
    brief = briefs[SEG3]
    assert not sends_on_last_day(brief, brief.stages[-1])
    last = brief.stages[-1].model_copy(update={"send_offset": "D30"})
    assert sends_on_last_day(brief, last)
