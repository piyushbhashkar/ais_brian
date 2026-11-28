"""Generate the synthetic AIS offer catalog workbook and campaign-results feed.

Deterministic (fixed seed). Writes:
  data/catalog/ais_offer_catalog_2026W48.xlsx   one row per offer x segment, sheet "offers"
  data/catalog/campaign_results_2026W48.csv     per brief x channel x variant x day send metrics

The three Deloitte offers from data/sample_briefs.json are included with Dec 2026 to Jan 2027 windows.
Rows that the pipeline's quality checks must flag are listed in BAD_ROWS.

Usage: uv run python scripts/gen_offer_catalog.py
"""

from __future__ import annotations

import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "catalog"
XLSX = OUT_DIR / "ais_offer_catalog_2026W48.xlsx"
RESULTS_CSV = OUT_DIR / "campaign_results_2026W48.csv"

SEGMENTS_PER_OFFER = 5
OFFER_COUNT = 300
MAX_TIERS = 3
MAX_FREEBIES = 2

COLUMNS = [
    "offer_code", "package_name_en", "package_name_th", "product_line",
    "current_price_thb", "target_price_thb", "vat_mode",
    *[f"data_tier_{i}_{f}" for i in range(1, MAX_TIERS + 1) for f in ("gb", "speed")],
    "voice_all_networks_min", "voice_per_call_cap_min", "voice_onnet_free_24h",
    "voice_onnet_per_call_cap_min", "voice_excess_rate_thb_per_min",
    *[f"freebie_{i}_{f}" for i in range(1, MAX_FREEBIES + 1) for f in (
        "kind", "name_en", "name_th", "data_gb", "validity_days", "validity_hours", "free_months", "price_after_thb")],
    "validity_days", "ussd", "action_link",
    "segment_code", "segment_name", "segment_description", "segment_size", "granularity",
    "channels", "launch_date", "offer_end_date", "priority",
]

FREEBIES = [
    ("data", "3GB high-speed data", "เน็ตความเร็วสูง 3GB", 3.0, 30, None, None, None),
    ("data", "5GB bonus data", "เน็ตโบนัส 5GB", 5.0, 30, None, None, None),
    ("data", "3GB 5G full-speed data trial", "เน็ต 5G เต็มสปีดฟรี 3GB", 3.0, None, 24, None, None),
    ("content", "ReelShort", "ReelShort", None, None, None, 3, 39.0),
    ("content", "VIU Premium", "VIU Premium", None, None, None, 1, 119.0),
    ("content", "AIS PLAY Premium", "AIS PLAY Premium", None, None, None, 2, 99.0),
    ("content", "YouTube Premium", "YouTube Premium", None, None, None, 1, 179.0),
    ("wifi", "AIS Super WiFi unlimited", "AIS Super WiFi ไม่จำกัด", None, 30, None, None, None),
]

PACKAGE_FAMILIES = {
    "postpaid": [
        ("5G Max Speed", "5G แม็กซ์สปีด"), ("5G Fixxy", "5G Fixxy"), ("5G Unlimited", "5G ไม่อั้น"),
        ("5G Together", "5G ทูเก็ตเตอร์"), ("5G Family Share", "5G แชร์ทั้งบ้าน"), ("4G Smart Plus", "4G สมาร์ทพลัส"),
    ],
    "prepaid": [
        ("5G Net Monthly", "5G เน็ตรายเดือน"), ("5G Combo", "5G คอมโบ"), ("Net Non-Stop", "เน็ตไม่หยุด"),
        ("Social Pack", "แพ็กโซเชียล"), ("Gamer Pack", "แพ็กเกมเมอร์"), ("Weekly Net", "เน็ตรายสัปดาห์"),
    ],
}

POSTPAID_PRICES = [299, 349, 399, 499, 599, 699, 799, 999, 1199, 1499]
PREPAID_PRICES = [99, 120, 150, 190, 220, 250, 299, 350, 399]


def _segments() -> list[dict]:
    """A fixed segment library: broad base segments plus micro segments carved from them."""
    rng = random.Random(7)
    out = []
    n = 0
    for line, prices, packs in (
        ("postpaid", POSTPAID_PRICES[:6], ["4G Fixed Speed UL 1-20Mbps", "4G Max Speed", "5G Max Speed"]),
        ("prepaid", PREPAID_PRICES[:6], ["Both Data and Combo Pack", "Data Only Pack", "Voice Heavy Pack"]),
    ):
        for price in prices:
            for pack in packs:
                n += 1
                broad = n % 3 != 0
                label = f"Segment {n} | THB {price} | {pack}"
                desc = f"{line.capitalize()} customers on THB {price} | {pack}"
                if not broad:
                    behaviour = rng.choice(["heavy video streamers", "night-time gamers", "low-ARPU churn risk",
                                            "5G device, 4G plan", "frequent top-up", "roaming last 90 days"])
                    label += f" | {behaviour}"
                    desc += f"; micro cohort of {behaviour}"
                out.append({
                    "segment_code": f"{'PO' if line == 'postpaid' else 'PE'}-SEG{n:03d}",
                    "segment_name": label,
                    "segment_description": desc + ".",
                    "segment_size": rng.randint(8_000, 60_000) if not broad else rng.randint(120_000, 1_400_000),
                    "granularity": "broad" if broad else "micro",
                    "product_line": line,
                    "current_price_thb": float(price),
                })
    return out


def _real_offers() -> list[dict]:
    """The three Deloitte sample offers, re-dated into the Dec 2026 to Jan 2027 window."""
    briefs = json.loads((ROOT / "data" / "sample_briefs.json").read_text())
    windows = {
        "postpaid-seg2-fixxy499": (date(2026, 12, 1), date(2026, 12, 31)),
        "postpaid-seg3-399": (date(2026, 12, 1), date(2026, 12, 31)),
        "prepaid-seg1-220": (date(2026, 12, 15), date(2027, 1, 14)),
    }
    real = []
    for b in briefs:
        if b["brief_id"] not in windows:
            continue
        o = b["offer"]
        launch, end = windows[b["brief_id"]]
        seg_no = b["segment_name"].split("|")[0].strip().split()[-1]
        real.append({
            "offer_code": o["offer_id"],
            "package_name_en": f"{o['plan_name_en']} {int(o['target_price_thb'])}",
            "package_name_th": f"{o['plan_name_th']} {int(o['target_price_thb'])} บาท",
            "product_line": o["product_line"],
            "current_price_thb": o["current_price_thb"],
            "target_price_thb": o["target_price_thb"],
            "vat_mode": o["vat_mode"],
            "data_tiers": [(t["amount_gb"], t["speed"]) for t in o["data_tiers"]],
            "voice": o["voice"],
            "freebies": [(f["kind"], f["name_en"], f["name_th"], f["data_gb"], f["validity_days"],
                          f["validity_hours"], f["free_months"], f["price_after_thb"]) for f in o["freebies"]],
            "validity_days": 30,
            "ussd": o["ussd"],
            "action_link": o["action_link"],
            "segment": {
                "segment_code": f"DLT-{o['product_line'][:2].upper()}-SEG{int(seg_no):03d}",
                "segment_name": b["segment_name"],
                "segment_description": b["segment_description"],
                "segment_size": {"postpaid-seg2-fixxy499": 184_220, "postpaid-seg3-399": 412_870,
                                 "prepaid-seg1-220": 1_026_400}[b["brief_id"]],
                "granularity": "broad",
            },
            "channels": "SMS|MMS|PNS",
            "launch_date": launch,
            "offer_end_date": end,
            "priority": 1,
        })
    return real


def _synthetic_offer(i: int, rng: random.Random) -> dict:
    line = "postpaid" if i % 2 == 0 else "prepaid"
    en, th = rng.choice(PACKAGE_FAMILIES[line])
    price = rng.choice(POSTPAID_PRICES[2:] if line == "postpaid" else PREPAID_PRICES[2:])
    hi_gb = rng.choice([5, 10, 15, 20, 30, 50, 100])
    tiers = [(float(hi_gb), "5G max")]
    if rng.random() < 0.6:
        tiers.append((float(rng.choice([20, 50, 70, 100])), rng.choice(["10Mbps", "15Mbps", "20Mbps"])))
    tiers.append((None, rng.choice(["1Mbps", "2Mbps", "4Mbps"])))
    voice = {
        "all_networks_min": rng.choice([None, 100, 150, 200, 300]) if line == "postpaid" else None,
        "per_call_cap_min": None if line == "postpaid" else rng.choice([None, 15, 30]),
        "onnet_free_24h": rng.random() < 0.4,
        "onnet_per_call_cap_min": None,
        "excess_rate_thb_per_min": None if line == "postpaid" else 0.99,
    }
    if voice["onnet_free_24h"]:
        voice["onnet_per_call_cap_min"] = 30
    freebies = rng.sample(FREEBIES, rng.choice([0, 1, 1, 2]))
    code_core = f"{price}B_{hi_gb}GB"
    launch = date(2026, 12, 1) + timedelta(days=rng.randrange(0, 45))
    return {
        "offer_code": f"{'5G' if 'G' in en[:2] else 'AIS'}_{code_core}_{'CVM' if line == 'postpaid' else 'PE'}_{i:04d}",
        "package_name_en": f"{en} {price}",
        "package_name_th": f"{th} {price} บาท",
        "product_line": line,
        "current_price_thb": None,
        "target_price_thb": float(price),
        "vat_mode": "excl" if line == "postpaid" else "incl",
        "data_tiers": tiers,
        "voice": voice,
        "freebies": freebies,
        "validity_days": 30 if line == "postpaid" else rng.choice([7, 30]),
        "ussd": f"*788*{rng.randint(1000, 9999)}#",
        "action_link": f"https://m.ais.co.th/{code_core}" if rng.random() < 0.5 else None,
        "segment": None,
        "channels": "|".join(rng.sample(["SMS", "MMS", "PNS", "LINE", "myAIS"], rng.randint(2, 4))),
        "launch_date": launch,
        "offer_end_date": launch + timedelta(days=rng.choice([14, 30, 45])),
        "priority": rng.randint(1, 5),
    }


def _row(offer: dict, seg: dict) -> dict:
    row = {k: offer.get(k) for k in COLUMNS}
    row.update({k: seg[k] for k in ("segment_code", "segment_name", "segment_description", "segment_size", "granularity")})
    if row["current_price_thb"] is None:
        row["current_price_thb"] = seg["current_price_thb"]
    for i, (gb, speed) in enumerate(offer["data_tiers"][:MAX_TIERS], 1):
        row[f"data_tier_{i}_gb"], row[f"data_tier_{i}_speed"] = gb, speed
    v = offer["voice"]
    row["voice_all_networks_min"] = v["all_networks_min"]
    row["voice_per_call_cap_min"] = v["per_call_cap_min"]
    row["voice_onnet_free_24h"] = "Y" if v["onnet_free_24h"] else "N"
    row["voice_onnet_per_call_cap_min"] = v["onnet_per_call_cap_min"]
    row["voice_excess_rate_thb_per_min"] = v["excess_rate_thb_per_min"]
    for i, fb in enumerate(offer["freebies"][:MAX_FREEBIES], 1):
        for name, val in zip(("kind", "name_en", "name_th", "data_gb", "validity_days", "validity_hours",
                              "free_months", "price_after_thb"), fb):
            row[f"freebie_{i}_{name}"] = val
    row["launch_date"] = offer["launch_date"].isoformat()
    row["offer_end_date"] = offer["offer_end_date"].isoformat()
    return row


# Rows the pipeline must flag. Keyed by row index after generation.
BAD_ROWS = {
    30: ("ussd", None, "missing USSD"),
    31: ("offer_end_date", "2026-10-31", "end date in the past"),
    32: ("current_price_thb", "399 บาท (TBC)", "non-numeric price"),
    33: ("target_price_thb", "TBD", "non-numeric price"),
}
MISSING_TH_ROWS = (40, 41, 42, 120, 121)


def build_rows() -> list[dict]:
    rng = random.Random(48)
    segments = _segments()
    by_line = {line: [s for s in segments if s["product_line"] == line] for line in ("postpaid", "prepaid")}
    rows = []
    for offer in _real_offers():
        rows.append(_row(offer, offer["segment"]))
        for seg in rng.sample(by_line[offer["product_line"]], SEGMENTS_PER_OFFER - 1):
            rows.append(_row(offer, seg))
    for i in range(OFFER_COUNT - 3):
        offer = _synthetic_offer(i, rng)
        for seg in rng.sample(by_line[offer["product_line"]], SEGMENTS_PER_OFFER):
            rows.append(_row(offer, seg))
    for idx, (col, val, _) in BAD_ROWS.items():
        rows[idx][col] = val
    for idx in MISSING_TH_ROWS:
        rows[idx]["package_name_th"] = None
    return rows


def build_results() -> list[dict]:
    """Synthetic send results for the seeded briefs: brief x channel x variant x send day."""
    rng = random.Random(1123)
    briefs = ["postpaid-seg2-fixxy499", "postpaid-seg3-399", "prepaid-seg1-220"]
    open_rate = {"SMS": None, "MMS": 0.22, "PNS": 0.11}
    out = []
    for brief in briefs:
        arpu_uplift = 100.0 if brief.startswith("postpaid") else 70.0
        for channel in ("SMS", "MMS", "PNS"):
            for variant in ("A", "B"):
                lift = 1.15 if variant == "B" else 1.0
                for day in range(14):
                    sends = rng.randint(9_000, 14_000)
                    opens = int(sends * open_rate[channel] * rng.uniform(0.85, 1.15)) if open_rate[channel] else 0
                    clicks = int(sends * {"SMS": 0.021, "MMS": 0.034, "PNS": 0.018}[channel] * lift * rng.uniform(0.8, 1.2))
                    conversions = int(clicks * 0.09 * lift * rng.uniform(0.7, 1.3))
                    out.append({
                        "brief_id": brief, "channel": channel, "variant": variant,
                        "send_date": (date(2026, 12, 1) + timedelta(days=day)).isoformat(),
                        "sends": sends, "opens": opens, "clicks": clicks, "conversions": conversions,
                        "revenue_thb": round(conversions * arpu_uplift * 3, 2),
                    })
    return out


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = build_rows()
    wb = Workbook()
    ws = wb.active
    ws.title = "offers"
    ws.append(COLUMNS)
    for r in rows:
        ws.append([r.get(c) for c in COLUMNS])
    wb.save(XLSX)
    results = build_results()
    with RESULTS_CSV.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(results[0]))
        w.writeheader()
        w.writerows(results)
    print(f"{XLSX.relative_to(ROOT)}: {len(rows)} rows, {len({r['offer_code'] for r in rows})} offers")
    print(f"{RESULTS_CSV.relative_to(ROOT)}: {len(results)} rows")
    for idx, (_, _, why) in BAD_ROWS.items():
        print(f"  bad row {idx} ({rows[idx]['offer_code']} / {rows[idx]['segment_code']}): {why}")


if __name__ == "__main__":
    main()
