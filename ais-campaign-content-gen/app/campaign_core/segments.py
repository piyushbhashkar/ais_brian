"""Segment codes a binding may name, and how many customers each has.

Catalog codes come from the briefs the offer catalog created (CampaignBrief.catalog.segment_code) and, when the
warehouse is reachable, the gold offer table. Membership is a count over the audience table that audience_content
joins on (scripts/setup_activation.sql). Both reads fail soft: a missing table or STORAGE=local gives no warehouse
codes and an unknown (None) member count, which the release rule treats as a hold.
"""
from __future__ import annotations

import logging

from .storage import FQ, StorageError

log = logging.getLogger(__name__)
GOLD_SEGMENTS_SQL = f"SELECT DISTINCT segment_code FROM {FQ}.gold_campaign_offers WHERE segment_code IS NOT NULL"
MEMBERS_SQL = f"SELECT count(*) AS n FROM {FQ}.audience_segment_members WHERE segment_code = :code"


def catalog_codes(store) -> set[str]:
    codes = {b.catalog.segment_code for b in store.list_briefs() if b.catalog and b.catalog.segment_code}
    try:
        codes |= {r["segment_code"] for r in store.query(GOLD_SEGMENTS_SQL)}
    except StorageError as exc:
        log.info("gold segment codes unavailable: %s", exc)
    return codes


def member_count(store, segment_code: str) -> int | None:
    try:
        rows = store.query(MEMBERS_SQL, {"code": segment_code})
    except StorageError as exc:
        log.info("audience membership unavailable for %s: %s", segment_code, exc)
        return None
    return int(rows[0]["n"]) if rows else 0
