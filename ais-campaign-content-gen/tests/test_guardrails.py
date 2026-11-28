"""Guardrails: prohibited terms (G1), SMS length (S1), channel-aware mandatory facts and the 320 px line-break check (L1)."""
import json
import os
import sys
import types

import pytest

from campaign_core import guardrails as gr
from campaign_core.guardrails import default_guardrails, grapheme_count, length_of, load_guardrails
from campaign_core.models import CreativeCopy, MessageCopy
from campaign_core.validator import line_break_issues, validate_creative_copy, validate_message

SEG3, PRE = "postpaid-seg3-399", "prepaid-seg1-220"
G = default_guardrails()

SHORT_TH = "พิเศษ! เน็ต 3GB 5G 399 บ. (ไม่รวม VAT) กด *788*1061# ภายใน 9 ต.ค. 2569"
SHORT_EN = "Exclusively for you: 3GB bonus data on 5G at THB 399/month (excl. VAT). Dial *788*1061# by 9 Oct 2026."


def sms(th=SHORT_TH, en=SHORT_EN, channel="SMS", stage="S1", header=None):
    return MessageCopy(message_id=f"{channel}-{stage}", channel=channel, stage_key=stage, send_offset="D1",
                       tone="Gift-led offer", header_th=header, body_th=th, header_en=header, body_en=en)


def rules(report, severity="error"):
    return {(i.rule, i.language) for i in report.issues if i.severity == severity}


def test_grapheme_count_counts_thai_clusters_not_code_points():
    assert grapheme_count("ที่") == 1 and len("ที่") == 3
    assert grapheme_count("น้ำ") == 1
    assert grapheme_count("ไม่รวม VAT") == 9
    assert length_of("ไม่รวม", "th") == 5 and length_of("ไม่รวม", "en") == 6


def test_grapheme_count_matches_uax29_on_seeded_thai_copy(golden):
    regex = pytest.importorskip("regex")
    for _, m in golden:
        assert grapheme_count(m.body_th) == len(regex.findall(r"\X", m.body_th)), m.message_id


def test_short_sms_passes_every_rule(briefs):
    assert length_of(SHORT_TH, "th") <= 70 and 100 <= length_of(SHORT_EN, "en") <= 120
    report = validate_message(briefs[SEG3], sms(), G)
    assert report.passed, [i for i in report.issues if i.severity == "error"]


def test_s1_errors_over_max_and_warns_under_min(briefs):
    long_th = SHORT_TH.replace("กด", "เน็ต 5G เต็มสปีด 20GB จากนั้นเล่นเน็ตต่อเนื่องไม่อั้นที่ 1Mbps กด")
    over = validate_message(briefs[SEG3], sms(th=long_th), G)
    s1 = next(i for i in over.issues if i.rule == "S1" and i.language == "th")
    assert s1.severity == "error" and "grapheme clusters" in s1.message and "50-70" in s1.message
    tiny = sms(th="รับเน็ต 3GB กด *788*1061#")
    assert length_of(tiny.body_th, "th") < 50
    under = validate_message(briefs[SEG3], tiny, G)
    assert ("S1", "th") in rules(under, "warning") and ("S1", "th") not in rules(under)


def test_s1_follows_the_configured_target(briefs):
    loose = G.model_copy(update={"sms_length": {"th": gr.LengthRange(min=10, max=400),
                                                "en": gr.LengthRange(min=10, max=400)}})
    long_th = SHORT_TH + " ไม่ต้องเปลี่ยนซิม" * 3
    assert ("S1", "th") in rules(validate_message(briefs[SEG3], sms(th=long_th), G))
    assert ("S1", "th") not in rules(validate_message(briefs[SEG3], sms(th=long_th), loose))


def test_sms_needs_only_price_benefit_cta_and_end_date(briefs):
    """Data tiers, voice and activation are MMS/PNS facts; the same short body raises them on MMS."""
    on_sms = validate_message(briefs[SEG3], sms(), G)
    assert not [i for i in on_sms.issues if i.rule in ("R3", "R6")]
    on_mms = validate_message(briefs[SEG3], sms(channel="MMS", stage="S3", header="5G"), G)
    flagged = {i.message.split(" ")[0] for i in on_mms.issues if i.rule in ("R3", "R6") and i.language == "en"}
    assert {"Data", "Voice", "State"} <= flagged


@pytest.mark.parametrize("fact, th, en, rule", [
    ("price", SHORT_TH.replace("5G 399 บ. (ไม่รวม VAT) ", ""), SHORT_EN.replace(" on 5G at THB 399/month (excl. VAT)", ""), "R3"),
    ("benefit", SHORT_TH.replace("เน็ต 3GB ", ""), SHORT_EN.replace("3GB bonus data ", ""), "R2"),
    ("cta", SHORT_TH.replace("กด *788*1061# ", ""), SHORT_EN.replace(" Dial *788*1061#", ""), "R8"),
    ("end date", SHORT_TH.replace(" ภายใน 9 ต.ค. 2569", ""), SHORT_EN.replace(" by 9 Oct 2026", ""), "R7"),
])
def test_each_sms_mandatory_fact_is_an_error_when_missing(briefs, fact, th, en, rule):
    assert (rule, "th") in rules(validate_message(briefs[SEG3], sms(th=th, en=en), G)), fact


def test_channel_mandatory_facts_come_from_the_config(briefs):
    strict = G.model_copy(update={"channel_mandatory_facts": {**G.channel_mandatory_facts,
                                                              "SMS": [*G.channel_mandatory_facts["SMS"], "voice"]}})
    report = validate_message(briefs[SEG3], sms(), strict)
    assert any(i.rule == "R3" and "Voice" in i.message for i in report.issues)


@pytest.mark.parametrize("th, en, term", [
    (SHORT_TH.replace("พิเศษ!", "ดีกว่าดีแทค!"), SHORT_EN, "ดีแทค"),
    (SHORT_TH, SHORT_EN.replace("Exclusively for you:", "Better than DTAC:"), "DTAC"),
    (SHORT_TH, SHORT_EN.replace("Exclusively for you:", "Leave TrueMove H:"), "TrueMove H"),
    (SHORT_TH.replace("พิเศษ!", "รีบเลย!"), SHORT_EN, "รีบ"),
    (SHORT_TH, SHORT_EN.replace("Exclusively for you:", "Don’t miss out:"), "Don’t miss out"),
    (SHORT_TH, SHORT_EN.replace("Exclusively for you:", "HURRY:"), "HURRY"),
    (SHORT_TH.replace("พิเศษ!", "ไม่มีเงื่อนไข!"), SHORT_EN, "ไม่มีเงื่อนไข"),
    (SHORT_TH, SHORT_EN.replace("bonus", "lifetime"), "lifetime"),
])
def test_g1_flags_configured_terms_with_reason_and_rewrite(briefs, th, en, term):
    report = validate_message(briefs[SEG3], sms(th=th, en=en), G)
    g1 = [i for i in report.issues if i.rule == "G1"]
    assert g1 and g1[0].severity == "error" and not report.passed
    assert f"'{term}'" in g1[0].message and "Suggested rewrite:" in g1[0].message


def test_g1_pressure_rewrite_states_the_real_deadline(briefs):
    report = validate_message(briefs[SEG3], sms(th=SHORT_TH.replace("พิเศษ!", "อย่าพลาด!")), G)
    msg = next(i.message for i in report.issues if i.rule == "G1")
    assert "หมดเขต 9 ต.ค. 2569" in msg and "Offer ends 9 Oct 2026" in msg


def test_g1_leaves_ordinary_words_alone(briefs):
    """'true', 'nt' and 'free' inside other words, and lowercase 'true', are not competitor or claim hits."""
    en = SHORT_EN.replace("Exclusively for you:", "It is true, exclusively for you:").replace("bonus", "freedom")
    assert not [i for i in validate_message(briefs[SEG3], sms(en=en), G).issues if i.rule == "G1"]


def test_g1_free_needs_the_paid_condition_in_the_same_copy(briefs):
    no_price_th = "พิเศษ! ฟรีเน็ต 3GB กด *788*1061# ภายใน 9 ต.ค. 2569"
    report = validate_message(briefs[SEG3], sms(th=no_price_th), G)
    assert any(i.rule == "G1" and "'ฟรี'" in i.message for i in report.issues)
    with_price = validate_message(briefs[SEG3], sms(th=SHORT_TH.replace("เน็ต", "ฟรีเน็ต")), G)
    assert not [i for i in with_price.issues if i.rule == "G1"]


def test_g1_free_is_fine_for_a_granted_freebie(briefs, golden_message):
    msg = golden_message(PRE, "MMS-S1")
    assert "ฟรี" in msg.body_th or "FREE" in msg.body_en.upper()
    assert not [i for i in validate_message(briefs[PRE], msg, G).issues if i.rule == "G1"]


def test_g1_on_creative_names_the_field_and_judges_free_over_all_fields(briefs):
    cc = CreativeCopy(language="en", headline="FREE 3GB, better than dtac", subheadline="5G that keeps up", hero_value="3",
                      hero_unit="GB", badge="", price_main="THB 399/month (excl. VAT)", price_sub="",
                      benefit_main="20GB at 5G max speed", benefit_sub="", footer="Offer ends 9 Oct 2026",
                      cta="Dial *788*1061#")
    g1 = [i for i in validate_creative_copy(briefs[SEG3], cc, "MMS", G).issues if i.rule == "G1"]
    assert [(i.field, i.message.split("'")[1]) for i in g1] == [("headline", "dtac")]


def test_l1_flags_a_price_split_by_the_320px_preview(briefs):
    text = "Exclusively for you, new 5G at THB 399/month (excl. VAT)."
    hits = line_break_issues(briefs[SEG3], text, G, "en")
    assert [i.severity for i in hits] == ["warning"] and "THB 399" in hits[0].message and "320 px" in hits[0].message
    assert not line_break_issues(briefs[SEG3], "Exclusively for you:\nTHB 399/month (excl. VAT).", G, "en")


def test_l1_measures_thai_lines_in_clusters(briefs):
    lead = "ที่" * 26  # 26 clusters, 78 code points: fits a 30-cluster Thai line
    assert not line_break_issues(briefs[SEG3], f"{lead} 3GB", G, "th")
    assert line_break_issues(briefs[SEG3], f"{lead} 399 บ.", G, "th")


def test_load_guardrails_prefers_lakebase_then_falls_back(monkeypatch):
    live = json.loads(gr.DEFAULTS_PATH.read_text())
    live["prohibited_terms"] = [{"term": "zzz", "reason": "test", "severity": "warning"}]
    fake = types.ModuleType("campaign_core.lakebase")
    fake.get_guardrails = lambda: live
    monkeypatch.setitem(sys.modules, "campaign_core.lakebase", fake)
    monkeypatch.setattr("campaign_core.lakebase", fake, raising=False)
    import campaign_core
    monkeypatch.setattr(campaign_core, "lakebase", fake, raising=False)
    assert [t.term for t in load_guardrails(refresh=True).prohibited_terms] == ["zzz"]

    def down():
        raise ConnectionError("no lakebase")
    fake.get_guardrails = down
    assert load_guardrails(refresh=True).prohibited_terms == G.prohibited_terms
    gr._cache = None


def test_default_config_has_the_contract_shape():
    raw = json.loads(gr.DEFAULTS_PATH.read_text())
    assert raw["sms_length"] == {"th": {"min": 50, "max": 70}, "en": {"min": 100, "max": 120}}
    assert set(raw["channel_mandatory_facts"]) == {"SMS", "MMS", "PNS"}
    assert raw["channel_mandatory_facts"]["SMS"] == ["price_vat", "key_benefit", "cta", "end_date"]
    assert all({"term", "reason", "severity"} <= set(t) for t in raw["prohibited_terms"])


@pytest.mark.skipif(os.getenv("LIVE") != "1", reason="LIVE=1 runs the real copy model")
def test_live_short_sms_for_segment_3_passes_every_rule(briefs):
    """One SMS for Segment 3 stage S1 on a scratch copy of the brief; nothing is stored."""
    from campaign_core import pipeline
    scratch = briefs[SEG3].model_copy(update={"brief_id": "scratch-copy-sms-check"}, deep=True)
    msg, report = pipeline.regenerate_message(scratch, "SMS-S1", "", with_judge=False, guardrails=G)
    errors = [i for i in report.issues if i.severity == "error"]
    print(f"\nTH ({length_of(msg.body_th, 'th')}): {msg.body_th}\nEN ({length_of(msg.body_en, 'en')}): {msg.body_en}")
    assert report.passed, errors
    assert length_of(msg.body_th, "th") <= 70 and length_of(msg.body_en, "en") <= 120


def test_a_trial_sms_may_run_over_length_to_carry_the_mandatory_disclosure(briefs):
    from campaign_core.models import MessageCopy
    from campaign_core.validator import validate_message
    brief = briefs["prepaid-seg1-220"]
    msg = MessageCopy(
        message_id="SMS-S2", channel="SMS", stage_key="S2", send_offset="D1", tone="Continuity-led",
        header_th=None, header_en=None,
        body_th="5G 220 บ.(รวม VAT) ReelShort ฟรี 3 เดือน เดือนที่ 4 ค่าบริการ 39 บ./เดือน ยกเลิกได้ภายหลัง กด *788*8520# ภายใน 17 ต.ค. 2569",
        body_en="5G at THB 220 (incl. VAT) with FREE ReelShort for 3 months, then THB 39/month from month 4, you can cancel later. Dial *788*8520# by 17 Oct 2026.",
    )
    report = validate_message(brief, msg)
    s1 = [i for i in report.issues if i.rule == "S1"]
    assert s1 and all(i.severity == "warning" for i in s1), "disclosure outranks the length target"
    assert not [i for i in report.issues if i.rule == "R11"], "the disclosure itself is present"


def test_a_non_trial_sms_over_length_is_still_an_error(briefs):
    from campaign_core.models import MessageCopy
    from campaign_core.validator import validate_message
    brief = briefs["postpaid-seg3-399"]
    long_th = "พิเศษเฉพาะคุณ ฟรีเน็ต 3GB นาน 30 วัน 5G 399 บ./เดือน (ไม่รวม VAT) เน็ต 5G เต็มสปีด 20GB จากนั้น 1Mbps โทร 100 นาที กด *788*1061# ภายใน 9 ต.ค. 2569"
    msg = MessageCopy(message_id="SMS-S1", channel="SMS", stage_key="S1", send_offset="D1", tone="Gift-led offer",
                      header_th=None, header_en=None, body_th=long_th,
                      body_en="Exclusively yours: 3GB FREE data for 30 days with 5G at THB 399/month (excl. VAT). Dial *788*1061# by 9 Oct 2026.")
    report = validate_message(brief, msg)
    assert any(i.rule == "S1" and i.severity == "error" and i.language == "th" for i in report.issues)
