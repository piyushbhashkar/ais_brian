from datetime import date

import pytest

from campaign_core.facts import build_fact_sheet, fact_sheet_text
from campaign_core.thai import (
    find_vat_phrases,
    format_date_en,
    format_date_th,
    format_number,
    sms_segments,
    vat_phrase,
)


@pytest.mark.parametrize("d, th, en", [
    (date(2026, 10, 9), "9 ต.ค. 2569", "9 Oct 2026"),
    (date(2026, 10, 17), "17 ต.ค. 2569", "17 Oct 2026"),
    (date(2027, 1, 1), "1 ม.ค. 2570", "1 Jan 2027"),
    (date(2026, 2, 28), "28 ก.พ. 2569", "28 Feb 2026"),
])
def test_dates_render_buddhist_era_in_thai_and_ce_in_english(d, th, en):
    assert format_date_th(d) == th
    assert format_date_en(d) == en


@pytest.mark.parametrize("x, out", [(220.0, "220"), (0.99, "0.99"), (1299, "1,299"), (2.5, "2.5")])
def test_format_number(x, out):
    assert format_number(x) == out


def test_sms_segments_gsm7_vs_ucs2():
    assert sms_segments("a" * 160).segments == 1
    assert sms_segments("a" * 161).segments == 2
    assert sms_segments("a" * 306).segments == 2
    assert sms_segments("a" * 307).segments == 3
    thai = sms_segments("ก" * 70)
    assert (thai.encoding, thai.segments) == ("UCS-2", 1)
    assert sms_segments("ก" * 71).segments == 2
    assert sms_segments("ก" * 134).segments == 2
    assert sms_segments("ก" * 135).segments == 3
    assert sms_segments("Dial *788*1061# " + "ก").encoding == "UCS-2"
    assert sms_segments("[" * 80).segments == 1
    assert sms_segments("[" * 81).segments == 2


def test_vat_phrases_and_tolerated_variants():
    assert vat_phrase("incl", "th") == "(รวม VAT)"
    assert vat_phrase("excl", "en") == "(excl. VAT)"
    found = [(v.mode, v.lang) for v in find_vat_phrases("220บ.(รวมVAT) THB 220 (incl.VAT) 499 บ. (ไม่รวม VAT) (excl. VAT)")]
    assert found == [("incl", "th"), ("incl", "en"), ("excl", "th"), ("excl", "en")]


def test_fact_sheet_mirrors_deloitte_wording(briefs):
    seg3 = briefs["postpaid-seg3-399"].offer
    data = next(b for b in build_fact_sheet(seg3).benefits if b.key == "data")
    assert data.th == "เน็ต 5G เต็มสปีด 20GB จากนั้นเล่นเน็ตต่อเนื่องไม่อั้นที่ 1Mbps"
    assert data.en == "20GB at 5G max speed, then unlimited at 1Mbps"
    prepaid = briefs["prepaid-seg1-220"].offer
    data = next(b for b in build_fact_sheet(prepaid).benefits if b.key == "data")
    assert data.th == "เน็ต 5G เต็มสปีด 5GB จากนั้น 15Mbps 50GB และเล่นเน็ตต่อเนื่องไม่อั้นที่ 1Mbps"


def test_fact_sheet_text_lists_offer_numbers(briefs):
    seg2 = briefs["postpaid-seg2-fixxy499"].offer
    th = fact_sheet_text(seg2, "th")
    en = fact_sheet_text(seg2, "en")
    assert "499 บ./เดือน (ไม่รวม VAT)" in th and "9 ต.ค. 2569" in th and "*788*7601#" in th
    assert "THB 499/month (excl. VAT)" in en and "9 Oct 2026" in en
    assert "free AIS calls 24hrs (30mins/time)" in en
