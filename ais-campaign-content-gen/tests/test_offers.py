import importlib
import io
import json
import sys
import time
from datetime import date
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from campaign_core import offers  # noqa: E402
from campaign_core.models import LIFECYCLE_TRANSITIONS, STATUS_LABELS, CampaignBrief, can_transition  # noqa: E402

TODAY = date(2026, 11, 23)
GOOD = {
    "offer_code": "5G_399B_20GB_CVM_0001", "package_name_en": "5G Max Speed 399", "package_name_th": "5G แม็กซ์สปีด 399 บาท",
    "product_line": "postpaid", "current_price_thb": 299, "target_price_thb": 399, "vat_mode": "excl",
    "data_tier_1_gb": 20, "data_tier_1_speed": "5G max", "data_tier_2_gb": None, "data_tier_2_speed": "1Mbps",
    "voice_all_networks_min": 100, "voice_onnet_free_24h": "N",
    "freebie_1_kind": "data", "freebie_1_name_en": "3GB high-speed data", "freebie_1_name_th": "เน็ตความเร็วสูง 3GB",
    "freebie_1_data_gb": 3, "freebie_1_validity_days": 30,
    "validity_days": 30, "ussd": "*788*1061#", "segment_code": "PO-SEG003", "segment_name": "Segment 3 | THB 299 | 5G Max Speed",
    "segment_description": "Postpaid customers on THB 299", "segment_size": 412870, "granularity": "broad",
    "channels": "SMS|MMS|PNS|LINE", "launch_date": "2026-12-01", "offer_end_date": "2026-12-31", "priority": 1,
}


def workbook(rows, columns=offers.EXPECTED_COLUMNS) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "offers"
    ws.append(list(columns))
    for r in rows:
        ws.append([r.get(c) for c in columns])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def fixture_rows():
    micro = {**GOOD, "segment_code": "PO-SEG009", "segment_name": "Segment 9 | night-time gamers", "granularity": "micro",
             "segment_size": 12000}
    no_ussd = {**GOOD, "segment_code": "PO-SEG010", "ussd": None}
    past = {**GOOD, "segment_code": "PO-SEG011", "offer_end_date": "2026-10-31"}
    tbd = {**GOOD, "segment_code": "PO-SEG012", "target_price_thb": "TBD"}
    no_code = {**GOOD, "offer_code": None, "segment_code": "PO-SEG013"}
    dup = {**GOOD}
    return [GOOD, micro, no_ussd, past, tbd, no_code, dup]


def test_parses_flat_catalog_columns_into_offer_facts():
    p = offers.parse_catalog(workbook([GOOD]), "cat.xlsx", TODAY)
    row = p["rows"][0]
    assert p["row_count"] == 1 and p["header_warnings"] == [] and row["issues"] == []
    assert row["data_tiers"] == [{"amount_gb": 20.0, "speed": "5G max"}, {"amount_gb": None, "speed": "1Mbps"}]
    assert row["channels_supported"] == ["SMS", "MMS", "PNS"] and row["channels_other"] == ["LINE"]
    assert row["freebies"][0]["data_gb"] == 3.0 and row["launch_date"] == date(2026, 12, 1)


def test_csv_parses_the_same_as_xlsx():
    header = list(offers.EXPECTED_COLUMNS)
    csv_bytes = offers.to_csv(header, [GOOD])
    from_csv = offers.parse_catalog(csv_bytes, "cat.csv", TODAY)["rows"][0]
    from_xlsx = offers.parse_catalog(workbook([GOOD]), "cat.xlsx", TODAY)["rows"][0]
    for k in ("offer_code", "target_price_thb", "data_tiers", "voice", "freebies", "offer_end_date", "issues"):
        assert from_csv[k] == from_xlsx[k], k


def test_header_missing_a_required_column_is_rejected_with_the_names():
    cols = [c for c in offers.EXPECTED_COLUMNS if c not in ("ussd", "offer_end_date", "segment_code")]
    with pytest.raises(offers.CatalogHeaderError) as exc:
        offers.parse_catalog(workbook([GOOD], cols), "cat.xlsx", TODAY)
    assert exc.value.missing == ["segment_code", "offer_end_date"]


def test_header_with_optional_gaps_and_extra_columns_warns_but_parses():
    cols = [c for c in offers.EXPECTED_COLUMNS if c != "ussd"] + ["Owner Team"]
    p = offers.parse_catalog(workbook([GOOD], cols), "cat.xlsx", TODAY)
    assert any("ussd" in w for w in p["header_warnings"]) and any("owner_team" in w for w in p["header_warnings"])
    assert "USSD code is missing" in p["rows"][0]["issues"]


def test_bad_rows_carry_quality_issues_and_unbuildable_rows_are_marked():
    rows = offers.parse_catalog(workbook(fixture_rows()), "cat.xlsx", TODAY)["rows"]
    by_seg = {r["segment_code"]: r for r in rows[:6]}
    assert "USSD code is missing" in by_seg["PO-SEG010"]["issues"]
    assert "End date 2026-10-31 is in the past" in by_seg["PO-SEG011"]["issues"]
    assert any("Target price is not a valid value (TBD)" in i for i in by_seg["PO-SEG012"]["issues"])
    assert "Offer code is missing" in by_seg["PO-SEG013"]["issues"] and not by_seg["PO-SEG013"]["buildable"]
    assert rows[6]["issues"] == ["Duplicate offer x segment; the first row wins"] and not rows[6]["buildable"]
    assert rows[0]["row_number"] == 2


def test_briefs_are_deterministic_with_the_seeded_journey_and_lifecycle_status():
    rows = offers.parse_catalog(workbook(fixture_rows()), "cat.xlsx", TODAY)["rows"]
    first, skipped = offers.build_briefs(rows, {}, TODAY)
    again, _ = offers.build_briefs(rows, {}, TODAY)
    assert [b.model_dump() for b in first] == [b.model_dump() for b in again]
    assert len(first) == 5 and len(skipped) == 2
    status = {b.catalog.segment_code: b.status for b in first}
    assert status == {"PO-SEG003": "imported", "PO-SEG009": "imported", "PO-SEG010": "needs_facts",
                      "PO-SEG011": "needs_facts", "PO-SEG012": "needs_facts"}
    seed = CampaignBrief.model_validate(next(b for b in json.loads((ROOT / "app/data/sample_briefs.json").read_text())
                                             if b["brief_id"] == "postpaid-seg3-399"))
    b = first[0]
    assert [s.tone for s in b.stages] == [s.tone for s in seed.stages] and len(b.stages) == 6
    assert b.offer.target_price_thb == 399 and b.offer.ussd == "*788*1061#" and b.catalog.granularity == "broad"
    assert b.brief_id == offers.brief_id_for(GOOD["offer_code"], "PO-SEG003")
    tbd = next(x for x in first if x.catalog.segment_code == "PO-SEG012")
    assert tbd.offer.target_price_thb == 0 and tbd.catalog.missing_facts == ["target_price_thb"]
    locked, _ = offers.build_briefs(rows[:1], {}, TODAY, lock_facts=True)
    assert locked[0].status == "ready"


def test_reimport_refreshes_untouched_briefs_but_never_overwrites_locked_ones():
    rows = offers.parse_catalog(workbook([GOOD]), "cat.xlsx", TODAY)["rows"]
    [brief], _ = offers.build_briefs(rows, {}, TODAY)
    _, skipped = offers.build_briefs(rows, {brief.brief_id: brief.model_copy(update={"status": "in_review"})}, TODAY)
    assert skipped[0]["brief_id"] == brief.brief_id and "in_review" in skipped[0]["reason"]
    refreshed, _ = offers.build_briefs(rows, {brief.brief_id: brief}, TODAY)
    assert refreshed[0].brief_id == brief.brief_id


@pytest.mark.parametrize("stored,read", [("draft", "needs_facts"), ("ready", "ready"), ("generated", "in_review"),
                                         ("approved", "approved")])
def test_legacy_status_is_read_as_its_lifecycle_state(stored, read):
    raw = json.loads((ROOT / "app/data/sample_briefs.json").read_text())[0]
    assert CampaignBrief.model_validate({**raw, "status": stored}).status == read
    assert CampaignBrief.model_validate_json(json.dumps({**raw, "status": stored})).status == read


def test_lifecycle_table_covers_every_state():
    assert set(LIFECYCLE_TRANSITIONS) == set(STATUS_LABELS)
    assert all(t <= set(STATUS_LABELS) for t in LIFECYCLE_TRANSITIONS.values())
    assert can_transition("draft", "ready") and can_transition("in_review", "approved")
    assert not can_transition("imported", "approved") and not can_transition("exported", "ready")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.delenv("OFFER_PIPELINE_ID", raising=False)
    from campaign_core import storage

    storage.get_store.cache_clear()
    importlib.import_module("app")
    routes = importlib.reload(importlib.import_module("routes_offers"))
    api = FastAPI()
    api.include_router(routes.router)
    yield TestClient(api), storage.get_store()
    storage.get_store.cache_clear()


def test_import_previews_drops_csv_and_creates_briefs_in_one_write(client):
    http, store = client
    res = http.post("/api/offers/import", files={"file": ("cat.xlsx", workbook(fixture_rows()))})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["preview"]["row_count"] == 7 and body["drop_path"].endswith("_cat.csv")
    assert store.read_file(body["drop_path"]).decode().startswith("offer_code,")
    from campaign_core.runs import registry

    for _ in range(50):
        run = registry.get(body["run_id"])
        if run.status in ("done", "error"):
            break
        time.sleep(0.05)
    assert run.status == "done" and run.result["state"] == "NOT_CONFIGURED"

    keys = [{"offer_code": r["offer_code"], "segment_code": r["segment_code"]}
            for r in body["preview"]["rows"] if r["buildable"]] + [{"offer_code": "NOPE", "segment_code": "X"}]
    made = http.post("/api/offers/to-briefs", json={"offer_keys": keys, "drop_path": body["drop_path"]}).json()
    assert len(made["created"]) == 5 and made["skipped"] == [{"key": "NOPE||X", "reason": "Not in the catalog"}]
    assert {b.brief_id for b in store.list_briefs()} == {b["brief_id"] for b in made["created"]}


def test_import_rejects_a_bad_header_with_the_missing_columns(client):
    http, _ = client
    cols = [c for c in offers.EXPECTED_COLUMNS if c != "channels"]
    res = http.post("/api/offers/import", files={"file": ("cat.xlsx", workbook([GOOD], cols))})
    assert res.status_code == 400 and res.json()["detail"]["missing"] == ["channels"]
    assert http.post("/api/offers/import", files={"file": ("cat.pdf", b"%PDF")}).status_code == 400
