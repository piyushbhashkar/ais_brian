"""Offer catalog routes: import a catalog workbook, list gold offers, and turn offer x segment rows into briefs."""
from __future__ import annotations

import os
import time
from datetime import date

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from pydantic import BaseModel

router = APIRouter()

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
PIPELINE_POLL_S = 5
PIPELINE_TIMEOUT_S = 30 * 60
TERMINAL = {"COMPLETED", "FAILED", "CANCELED"}
# The Lakeflow pipeline reads CSV from offer_drops/; set OFFER_DROP_FORMAT=xlsx if it ingests Excel directly.
DROP_AS_CSV = os.getenv("OFFER_DROP_FORMAT", "csv").lower() == "csv"


def _pipeline_work(drop_path: str, pipeline_id: str | None):
    def work(progress):
        if not pipeline_id:
            progress("Saved the file. OFFER_PIPELINE_ID is not set, so no pipeline update was started")
            return {"drop_path": drop_path, "pipeline_id": None, "update_id": None, "state": "NOT_CONFIGURED"}
        from campaign_core.storage import get_store

        w = get_store().w
        update_id = w.pipelines.start_update(pipeline_id).update_id
        progress(f"Pipeline update {update_id} started")
        deadline = time.monotonic() + PIPELINE_TIMEOUT_S
        state = "QUEUED"
        while time.monotonic() < deadline:
            info = w.pipelines.get_update(pipeline_id, update_id).update
            state = info.state.value if info and info.state else state
            progress(f"Pipeline {state.lower().replace('_', ' ')}")
            if state in TERMINAL:
                break
            time.sleep(PIPELINE_POLL_S)
        if state != "COMPLETED":
            raise RuntimeError(f"Pipeline update {update_id} ended {state}")
        return {"drop_path": drop_path, "pipeline_id": pipeline_id, "update_id": update_id, "state": state}

    return work


@router.post("/api/offers/import")
async def import_offers(file: UploadFile = File(...)):
    """Validates the header, returns a parsed preview at once, saves the file to offer_drops/ and starts the
    pipeline update as a run (poll GET /api/runs/{run_id})."""
    import app as main
    from campaign_core import offers
    from campaign_core.runs import registry

    name = file.filename or "catalog.xlsx"
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "The file is larger than 25 MB.")
    try:
        preview = offers.parse_catalog(data, name)
    except offers.CatalogHeaderError as exc:
        raise HTTPException(400, {"message": str(exc), "missing": exc.missing, "found": exc.found,
                                  "expected": list(offers.EXPECTED_COLUMNS)})
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(400, f"Could not read {name}: {exc}")
    drop_path = offers.drop_file(main.get_store(), data, name, DROP_AS_CSV)
    run_id = registry.submit("offer_import", None, _pipeline_work(drop_path, os.getenv("OFFER_PIPELINE_ID")), target=name)
    preview["rows"] = [offers.public_row(r) for r in preview["rows"]]
    return {"run_id": run_id, "drop_path": drop_path, "preview": preview}


@router.get("/api/offers")
def list_catalog_offers(segment: str | None = None, q: str | None = None, granularity: str | None = None,
                        limit: int = Query(200, ge=1, le=2000)):
    import app as main
    from campaign_core import offers
    from campaign_core.storage import StorageError

    try:
        return offers.list_gold(main.get_store(), segment, q, granularity, limit)
    except StorageError as exc:
        raise HTTPException(503, f"The offer catalog table is not readable: {exc}")


class OfferKey(BaseModel):
    offer_code: str
    segment_code: str


class ToBriefsRequest(BaseModel):
    offer_keys: list[OfferKey]
    drop_path: str | None = None
    lock_facts: bool = False


@router.post("/api/offers/to-briefs")
def offers_to_briefs(req: ToBriefsRequest):
    """Builds one brief per offer x segment from the structured columns, with no model call, and saves them in one
    batched write. Rows come from the dropped file when drop_path is given (so it works before the pipeline
    finishes), else from the gold table."""
    import app as main
    from campaign_core import offers
    from campaign_core.storage import StorageError, is_volume_path

    if not req.offer_keys:
        raise HTTPException(400, "Select at least one offer row.")
    store = main.get_store()
    today = date.today()
    wanted = {offers.offer_key(k.offer_code, k.segment_code) for k in req.offer_keys}
    try:
        if req.drop_path:
            if not is_volume_path(req.drop_path):
                raise HTTPException(400, "drop_path must be a file under the app volume")
            rows = offers.parse_catalog(store.read_file(req.drop_path), req.drop_path.rsplit("/", 1)[-1], today)["rows"]
            first = {}
            for r in rows:
                first.setdefault(r["key"], r)
            rows = [r for k, r in first.items() if k in wanted]
        else:
            rows = offers.gold_rows(store, sorted(wanted), today)
    except FileNotFoundError:
        raise HTTPException(404, f"{req.drop_path} not found")
    except StorageError as exc:
        raise HTTPException(503, f"The offer catalog table is not readable: {exc}")
    found = {offers.offer_key(r["offer_code"] or "", r["segment_code"] or "") for r in rows}
    existing = {b.brief_id: b for b in store.list_briefs()}
    briefs, skipped = offers.build_briefs(rows, existing, today, req.lock_facts)
    skipped += [{"key": k, "reason": "Not in the catalog"} for k in sorted(wanted - found)]
    offers.save_briefs(store, briefs)
    return {"created": [b.model_dump(mode="json") for b in briefs], "skipped": skipped}
