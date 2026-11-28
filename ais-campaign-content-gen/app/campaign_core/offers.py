"""Offer catalog import: parse the product-catalog workbook, drop it for the Lakeflow pipeline, and build briefs.

A catalog row is one offer x segment. The raw workbook has flat columns (data_tier_1_gb, freebie_1_kind, ...);
the gold table `gold_campaign_offers` folds them into data_tiers_json, voice_json and freebies_json. `catalog_row`
turns either shape into one dict, and `brief_from_row` turns that dict into a CampaignBrief with no LLM call.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .models import CampaignBrief, CatalogSource, DataTier, Freebie, Offer, Stage, Voice
from .storage import FQ, DeltaStore, LocalStore, now_utc, volume_path

GOLD_TABLE = f"{FQ}.gold_campaign_offers"
DROP_DIR = os.getenv("OFFER_DROP_DIR", volume_path("offer_drops"))
SEED_FILE = Path(__file__).resolve().parents[1] / "data" / "sample_briefs.json"
JOURNEY_SEED = {"postpaid": "postpaid-seg3-399", "prepaid": "prepaid-seg1-220"}
SUPPORTED_CHANNELS = ("SMS", "MMS", "PNS")
MAX_TIERS = 3
MAX_FREEBIES = 2
FREEBIE_FIELDS = ("kind", "name_en", "name_th", "data_gb", "validity_days", "validity_hours", "free_months", "price_after_thb")
VOICE_FIELDS = ("all_networks_min", "per_call_cap_min", "onnet_free_24h", "onnet_per_call_cap_min", "excess_rate_thb_per_min")

REQUIRED_COLUMNS = ("offer_code", "package_name_en", "product_line", "target_price_thb", "segment_code",
                    "segment_name", "channels", "offer_end_date")
EXPECTED_COLUMNS = (
    "offer_code", "package_name_en", "package_name_th", "product_line", "current_price_thb", "target_price_thb", "vat_mode",
    *[f"data_tier_{i}_{f}" for i in range(1, MAX_TIERS + 1) for f in ("gb", "speed")],
    *[f"voice_{f}" for f in VOICE_FIELDS],
    *[f"freebie_{i}_{f}" for i in range(1, MAX_FREEBIES + 1) for f in FREEBIE_FIELDS],
    "validity_days", "ussd", "action_link", "segment_code", "segment_name", "segment_description", "segment_size",
    "granularity", "channels", "launch_date", "offer_end_date", "priority",
)


class CatalogHeaderError(ValueError):
    def __init__(self, missing: list[str], found: list[str]):
        self.missing = missing
        self.found = found
        super().__init__(f"The catalog is missing required columns: {', '.join(missing)}")


def offer_key(offer_code: str, segment_code: str) -> str:
    return f"{offer_code}||{segment_code}"


def brief_id_for(offer_code: str, segment_code: str) -> str:
    """Stable per offer x segment, so importing the same row twice updates one brief instead of making two."""
    slug = re.sub(r"[^a-z0-9]+", "-", f"{offer_code}-{segment_code}".lower()).strip("-")[:48].rstrip("-")
    digest = hashlib.sha1(offer_key(offer_code, segment_code).encode()).hexdigest()[:6]
    return f"cat-{slug}-{digest}"


def _header(name: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower()).strip("_")


def read_table(data: bytes, filename: str) -> tuple[list[str], list[dict[str, Any]]]:
    """Header names (normalised) and raw cell values per row. xlsx reads sheet "offers", else the first sheet."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook

        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb["offers"] if "offers" in wb.sheetnames else wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        header = [_header(h) for h in next(rows, ())]
        body = [dict(zip(header, r)) for r in rows if any(v not in (None, "") for v in r)]
        wb.close()
        return header, body
    if filename.lower().endswith(".csv"):
        reader = csv.reader(io.StringIO(data.decode("utf-8-sig")))
        header = [_header(h) for h in next(reader, [])]
        return header, [dict(zip(header, r)) for r in reader if any(v.strip() for v in r)]
    raise ValueError("Upload an .xlsx or .csv file.")


def check_header(header: list[str]) -> list[str]:
    """Raises on a missing required column; returns warnings for missing optional and unknown columns."""
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise CatalogHeaderError(missing, header)
    warnings = [f"Column {c} is missing; its values are left blank" for c in EXPECTED_COLUMNS if c not in header]
    warnings += [f"Column {c} is not part of the catalog format and is ignored" for c in header if c and c not in EXPECTED_COLUMNS]
    return warnings


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _text(v: Any) -> str | None:
    return None if _blank(v) else str(v).strip()


class _Bad(ValueError):
    pass


def _num(v: Any) -> float | None:
    if _blank(v):
        return None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    try:
        return float(str(v).replace(",", "").strip())
    except ValueError:
        raise _Bad(str(v)) from None


def _int(v: Any) -> int | None:
    n = _num(v)
    return None if n is None else int(n)


def _bool(v: Any) -> bool:
    return str(v).strip().lower() in ("y", "yes", "true", "1") if not _blank(v) else False


def _date(v: Any) -> date | None:
    if _blank(v):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip()[:10]
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise _Bad(str(v))


def _list(v: Any) -> list:
    if _blank(v):
        return []
    if isinstance(v, str):
        s = v.strip()
        if s.startswith("["):
            return json.loads(s)
        return [p.strip() for p in re.split(r"[|,;/]", s) if p.strip()]
    return list(v)


def _obj(v: Any) -> Any:
    return json.loads(v) if isinstance(v, str) and v.strip() else v


def catalog_row(raw: dict[str, Any], today: date) -> dict[str, Any]:
    """One normalised offer x segment row plus its quality issues. Accepts the raw workbook columns or a gold row."""
    issues: list[str] = []
    row: dict[str, Any] = {}

    def take(key: str, conv, label: str | None = None):
        try:
            return conv(raw.get(key))
        except (_Bad, json.JSONDecodeError):
            issues.append(f"{label or key} is not a valid value ({str(raw.get(key))[:40]})")
            return None

    for k in ("offer_code", "package_name_en", "package_name_th", "ussd", "action_link", "segment_code", "segment_name",
              "segment_description", "source_file"):
        row[k] = _text(raw.get(k))
    row["product_line"] = (_text(raw.get("product_line")) or "").lower() or None
    row["vat_mode"] = (_text(raw.get("vat_mode")) or "").lower() or None
    row["granularity"] = (_text(raw.get("granularity")) or "").lower() or None
    row["current_price_thb"] = take("current_price_thb", _num, "Current price")
    row["target_price_thb"] = take("target_price_thb", _num, "Target price")
    row["validity_days"] = take("validity_days", _int)
    row["segment_size"] = take("segment_size", _int)
    row["priority"] = take("priority", _int)
    row["launch_date"] = take("launch_date", _date, "Launch date")
    row["offer_end_date"] = take("offer_end_date", _date, "End date")
    row["channels"] = [str(c).strip() for c in take("channels", _list) or []]

    if "data_tiers_json" in raw:
        row["data_tiers"] = take("data_tiers_json", _obj) or []
        row["voice"] = take("voice_json", _obj) or {}
        row["freebies"] = take("freebies_json", _obj) or []
    else:
        row["data_tiers"] = []
        for i in range(1, MAX_TIERS + 1):
            gb, speed = take(f"data_tier_{i}_gb", _num, f"Data tier {i}"), _text(raw.get(f"data_tier_{i}_speed"))
            if speed or gb is not None:
                row["data_tiers"].append({"amount_gb": gb, "speed": speed or ""})
        row["voice"] = {f: (_bool(raw.get(f"voice_{f}")) if f == "onnet_free_24h" else take(f"voice_{f}", _int if f.endswith("_min") else _num))
                        for f in VOICE_FIELDS}
        row["freebies"] = []
        for i in range(1, MAX_FREEBIES + 1):
            name = _text(raw.get(f"freebie_{i}_name_en"))
            if not name:
                continue
            fb = {"kind": (_text(raw.get(f"freebie_{i}_kind")) or "content").lower(), "name_en": name,
                  "name_th": _text(raw.get(f"freebie_{i}_name_th")) or name}
            for f in ("data_gb", "price_after_thb"):
                fb[f] = take(f"freebie_{i}_{f}", _num)
            for f in ("validity_days", "validity_hours", "free_months"):
                fb[f] = take(f"freebie_{i}_{f}", _int)
            row["freebies"].append(fb)

    for k, label in (("offer_code", "Offer code"), ("segment_code", "Segment code"), ("package_name_en", "Package name (EN)")):
        if not row[k]:
            issues.append(f"{label} is missing")
    if row["product_line"] not in ("prepaid", "postpaid"):
        issues.append(f"Product line must be prepaid or postpaid (got {row['product_line'] or 'blank'})")
    if not row["package_name_th"]:
        issues.append("Thai package name is missing; the English name is used")
    if row["granularity"] not in (None, "micro", "broad"):
        issues.append(f"Granularity must be micro or broad (got {row['granularity']})")
    if _blank(raw.get("target_price_thb")) or (row["target_price_thb"] is not None and row["target_price_thb"] <= 0):
        issues.append("Target price is missing")
    supported = [c for c in SUPPORTED_CHANNELS if c in {x.upper() for x in row["channels"]}]
    unsupported = [c for c in row["channels"] if c.upper() not in SUPPORTED_CHANNELS]
    if not supported:
        issues.append("No SMS, MMS or PNS channel")
    if not row["ussd"] and any(c in supported for c in ("SMS", "MMS")):
        issues.append("USSD code is missing")
    end, launch = row["offer_end_date"], row["launch_date"]
    if end is None and raw.get("offer_end_date") in (None, ""):
        issues.append("End date is missing")
    elif end is not None and end < today:
        issues.append(f"End date {end.isoformat()} is in the past")
    elif end is not None and launch is not None and end < launch:
        issues.append("End date is before the launch date")
    if isinstance(raw.get("quality_issues"), (list, str)):
        for q in _list(raw["quality_issues"]):
            if q not in issues:
                issues.append(str(q))
    row["channels_supported"] = supported
    row["channels_other"] = unsupported
    row["issues"] = issues
    row["buildable"] = bool(row["offer_code"] and row["segment_code"] and row["package_name_en"]
                            and row["product_line"] in ("prepaid", "postpaid"))
    return row


def parse_catalog(data: bytes, filename: str, today: date | None = None) -> dict[str, Any]:
    header, raws = read_table(data, filename)
    warnings = check_header(header)
    today = today or date.today()
    rows, seen = [], set()
    for n, raw in enumerate(raws, start=2):
        row = catalog_row({**raw, "source_file": raw.get("source_file") or filename}, today)
        key = offer_key(row["offer_code"] or "", row["segment_code"] or "")
        if row["offer_code"] and row["segment_code"] and key in seen:
            row["issues"].append("Duplicate offer x segment; the first row wins")
            row["buildable"] = False
        seen.add(key)
        row["row_number"] = n
        row["key"] = key
        rows.append(row)
    return {"file_name": filename, "columns": header, "header_warnings": warnings, "rows": rows,
            "row_count": len(rows), "rows_with_issues": sum(1 for r in rows if r["issues"])}


def to_csv(header: list[str], raws: list[dict[str, Any]]) -> bytes:
    """The workbook as UTF-8 CSV with the same header, for a pipeline that reads CSV."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    for r in raws:
        w.writerow(["" if r.get(h) is None else (r[h].isoformat() if isinstance(r[h], (date, datetime)) else r[h]) for h in header])
    return out.getvalue().encode("utf-8")


def drop_file(store, data: bytes, filename: str, as_csv: bool) -> str:
    stamp = now_utc().strftime("%Y%m%dT%H%M%S")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename).stem)[:60] or "catalog"
    if as_csv and not filename.lower().endswith(".csv"):
        header, raws = read_table(data, filename)
        data, ext = to_csv(header, raws), ".csv"
    else:
        ext = Path(filename).suffix.lower()
    path = f"{DROP_DIR.rstrip('/')}/{stamp}_{stem}{ext}"
    store.write_file(path, data)
    return path


def _journey(product_line: str) -> list[Stage]:
    seeds = {b["brief_id"]: b for b in json.loads(SEED_FILE.read_text(encoding="utf-8"))}
    return [Stage.model_validate(s) for s in seeds[JOURNEY_SEED[product_line]]["stages"]]


def brief_from_row(row: dict[str, Any], today: date, journeys: dict[str, list[Stage]] | None = None,
                   lock_facts: bool = False) -> CampaignBrief:
    """Deterministic: the same row and day always give the same brief. Status is needs_facts when the copy would
    need a fact the row lacks; otherwise imported, or ready when the caller confirms the catalog facts."""
    line = row["product_line"]
    stages = [s.model_copy(deep=True) for s in (journeys or {}).get(line) or _journey(line)]
    chans = row.get("channels_supported") or []
    for s in stages:
        if chans:
            s.channels = [c for c in s.channels if c in chans] or [chans[0]]
    launch = row.get("launch_date") or today + timedelta(days=7)
    missing: list[str] = []
    end = row.get("offer_end_date")
    if end is None:
        end = launch + timedelta(days=row.get("validity_days") or 28)
        missing.append("offer_end_date")
    price = row.get("target_price_thb")
    if not price or price <= 0:
        price = 0.0
        missing.append("target_price_thb")
    uses_ussd = any(c in ("SMS", "MMS") for s in stages for c in s.channels)
    if not row.get("ussd") and uses_ussd:
        missing.append("ussd")
    blocked = bool(missing) or end < today or end < launch
    freebies = [Freebie.model_validate({**f, "kind": f["kind"] if f.get("kind") in ("data", "content") else "content"})
                for f in row.get("freebies") or []]
    offer = Offer(
        offer_id=row["offer_code"], plan_code=row["offer_code"], plan_name_en=row["package_name_en"],
        plan_name_th=row.get("package_name_th") or row["package_name_en"], product_line=line,
        current_price_thb=row.get("current_price_thb"), target_price_thb=price,
        vat_mode=row.get("vat_mode") if row.get("vat_mode") in ("incl", "excl") else ("excl" if line == "postpaid" else "incl"),
        data_tiers=[DataTier.model_validate(t) for t in row.get("data_tiers") or []],
        voice=Voice.model_validate({k: v for k, v in (row.get("voice") or {}).items() if v is not None}),
        freebies=freebies, activation_next_billing_cycle=line == "postpaid", ussd=row.get("ussd"),
        action_link=row.get("action_link"), offer_end_date=end)
    notes = list(row.get("issues") or [])
    if row.get("channels_other"):
        notes.append(f"Also planned on {', '.join(row['channels_other'])}, which the studio does not compose")
    return CampaignBrief(
        brief_id=brief_id_for(row["offer_code"], row["segment_code"]),
        campaign_name=f"{row['package_name_en']} · {row.get('segment_name') or row['segment_code']}",
        segment_name=row.get("segment_name") or row["segment_code"],
        segment_description=row.get("segment_description") or "",
        launch_date=launch, offer=offer, stages=stages,
        brand_notes="\n".join(f"Catalog: {n}" for n in notes),
        status="needs_facts" if blocked else "ready" if lock_facts else "imported",
        catalog=CatalogSource(offer_code=row["offer_code"], segment_code=row["segment_code"],
                              granularity=row.get("granularity") if row.get("granularity") in ("micro", "broad") else None,
                              segment_size=row.get("segment_size"), priority=row.get("priority"),
                              source_file=row.get("source_file"), missing_facts=missing))


REFRESHABLE = ("imported", "needs_facts")


def build_briefs(rows: list[dict[str, Any]], existing: dict[str, CampaignBrief], today: date,
                 lock_facts: bool = False) -> tuple[list[CampaignBrief], list[dict[str, str]]]:
    """Briefs for buildable rows. A brief a human already moved past needs_facts (facts locked, composed, approved)
    is never overwritten by a re-import."""
    journeys = {line: _journey(line) for line in JOURNEY_SEED}
    built, skipped = [], []
    for row in rows:
        if not row.get("buildable", True):
            skipped.append({"key": offer_key(row.get("offer_code") or "", row.get("segment_code") or ""),
                            "reason": "; ".join(row.get("issues") or ["row cannot be built"])})
            continue
        bid = brief_id_for(row["offer_code"], row["segment_code"])
        prior = existing.get(bid)
        if prior is not None and prior.status not in REFRESHABLE:
            skipped.append({"key": offer_key(row["offer_code"], row["segment_code"]), "brief_id": bid,
                            "reason": f"Campaign is already {prior.status}; the catalog row does not overwrite it"})
            continue
        built.append(brief_from_row(row, today, journeys, lock_facts))
    return built, skipped


BATCH_SIZE = 200


def save_briefs(store, briefs: list[CampaignBrief]) -> None:
    """One write per 200 briefs: a single MERGE over a JSON array on Delta, one file rewrite locally."""
    if not briefs:
        return
    if isinstance(store, LocalStore):
        with store._lock:
            current = store._read("briefs.json", {})
            current.update({b.brief_id: b.model_dump(mode="json") for b in briefs})
            store._write("briefs.json", current)
        return
    if not isinstance(store, DeltaStore):
        for b in briefs:
            store.upsert_brief(b)
        return
    for i in range(0, len(briefs), BATCH_SIZE):
        chunk = [{"brief_id": b.brief_id, "payload": b.model_dump_json(), "status": b.status} for b in briefs[i:i + BATCH_SIZE]]
        store.query(
            f"""MERGE INTO {FQ}.campaign_briefs t
            USING (SELECT r.brief_id, r.payload, r.status, :ts AS updated_at
                   FROM (SELECT explode(from_json(:rows, 'array<struct<brief_id:string,payload:string,status:string>>')) AS r)) s
            ON t.brief_id = s.brief_id
            WHEN MATCHED THEN UPDATE SET payload = s.payload, status = s.status, updated_at = s.updated_at
            WHEN NOT MATCHED THEN INSERT (brief_id, payload, status, updated_at)
              VALUES (s.brief_id, s.payload, s.status, s.updated_at)""",
            {"rows": json.dumps(chunk, ensure_ascii=False), "ts": now_utc()})


OFFERS_SQL = f"""SELECT * FROM {GOLD_TABLE}
WHERE (:segment IS NULL OR segment_code = :segment OR segment_name ILIKE concat('%', :segment, '%'))
  AND (:granularity IS NULL OR granularity = :granularity)
  AND (:q IS NULL OR offer_code ILIKE concat('%', :q, '%') OR package_name_en ILIKE concat('%', :q, '%')
       OR package_name_th ILIKE concat('%', :q, '%'))
ORDER BY priority NULLS LAST, offer_code, segment_code
LIMIT :limit"""

KEYS_SQL = f"""SELECT * FROM {GOLD_TABLE}
WHERE array_contains(from_json(:keys, 'array<string>'), concat(offer_code, '||', segment_code))"""


def list_gold(store, segment: str | None, q: str | None, granularity: str | None, limit: int,
              today: date | None = None) -> list[dict[str, Any]]:
    rows = store.query(OFFERS_SQL, {"segment": segment or None, "q": q or None, "granularity": granularity or None,
                                    "limit": int(limit)})
    return [public_row(catalog_row(r, today or date.today())) for r in rows]


def gold_rows(store, keys: list[str], today: date) -> list[dict[str, Any]]:
    rows = store.query(KEYS_SQL, {"keys": json.dumps(keys)})
    return [catalog_row(r, today) for r in rows]


def public_row(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat() if isinstance(v, date) else v) for k, v in row.items()}
