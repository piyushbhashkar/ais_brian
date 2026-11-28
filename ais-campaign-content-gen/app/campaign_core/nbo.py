"""Next-best-offer source: offers ranked by the NBO engine and LLM-drafted campaign briefs built from them."""
from __future__ import annotations

import json
import os
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from .models import CampaignBrief
from .storage import get_store

CURATED = f"{os.getenv('CATALOG', 'ais_nbo_demo_catalog')}.{os.getenv('NBO_SCHEMA', 'curated')}"
SEED_FILE = Path(__file__).resolve().parents[1] / "data" / "sample_briefs.json"

OFFERS_SQL = f"""
WITH r AS (
  SELECT offering_id, customer_id, concat_ws(' | ', gamer_segment, lifecycle_stage) AS seg
  FROM {CURATED}.nbo_rankings WHERE rank = 1
), seg_counts AS (
  SELECT offering_id, seg, count(*) AS n FROM r GROUP BY offering_id, seg
), segs AS (
  SELECT offering_id,
         transform(slice(array_sort(collect_list(named_struct('k', -n, 'seg', seg))), 1, 3), x -> x.seg) AS top_segments
  FROM seg_counts GROUP BY offering_id
), counts AS (
  SELECT offering_id, count(DISTINCT customer_id) AS ranked_customers FROM r GROUP BY offering_id
)
SELECT o.offering_id, o.offering_name, o.product_type, o.list_price, o.currency, o.description, o.data_gb,
       coalesce(c.ranked_customers, 0) AS ranked_customers, coalesce(s.top_segments, array()) AS top_segments
FROM {CURATED}.curated_product_offering o
LEFT JOIN counts c ON c.offering_id = o.offering_id
LEFT JOIN segs s ON s.offering_id = o.offering_id
{{where}}
ORDER BY ranked_customers DESC, o.offering_id
LIMIT :limit
"""

SEGMENT_SQL = f"""
SELECT gamer_segment, sum(customer_count) AS customers, avg(avg_arpu) AS avg_arpu, avg(churn_risk_pct) AS churn_risk_pct,
       avg(avg_propensity) AS avg_propensity, avg(avg_gaming_minutes) AS avg_gaming_minutes
FROM {CURATED}.segment_analytics WHERE gamer_segment = :seg GROUP BY gamer_segment
"""


def _num(v: Any) -> float | None:
    return None if v in (None, "") else float(v)


def _offer_row(r: dict[str, Any]) -> dict[str, Any]:
    segs = r["top_segments"]
    return {
        "offering_id": r["offering_id"],
        "offering_name": r["offering_name"],
        "product_type": r["product_type"],
        "list_price": _num(r["list_price"]),
        "currency": r["currency"],
        "description": r["description"],
        "data_gb": _num(r["data_gb"]),
        "top_segments": json.loads(segs) if isinstance(segs, str) else list(segs or []),
        "ranked_customers": int(r["ranked_customers"] or 0),
    }


def list_offers(limit: int = 50) -> list[dict[str, Any]]:
    rows = get_store().query(OFFERS_SQL.format(where=""), {"limit": int(limit)})
    return [_offer_row(r) for r in rows]


def get_offer(offering_id: str) -> dict[str, Any] | None:
    rows = get_store().query(OFFERS_SQL.format(where="WHERE o.offering_id = :id"), {"id": offering_id, "limit": 1})
    return _offer_row(rows[0]) if rows else None


def segment_stats(segment: str | None) -> dict[str, Any] | None:
    if not segment:
        return None
    rows = get_store().query(SEGMENT_SQL, {"seg": segment.split("|")[0].strip()})
    return rows[0] if rows else None


DRAFT_SYSTEM = """You are an AIS (Thailand) CVM campaign planner. Turn one next-best-offer into a CampaignBrief JSON for a
bilingual SMS/MMS/PNS journey. Rules:
- Use only facts present in the offering row (price, data, minutes, speed). Do not invent freebies, prices or codes.
- plan_name_en/plan_name_th are the short names that appear in copy. Thai uses Thai script.
- vat_mode: prepaid -> "incl", postpaid -> "excl". activation_next_billing_cycle: true only for postpaid.
- Stages follow the example journey shape (S1.. with send_offset D0, D1, D1+5 ...), tones escalating to a final call,
  cta_strength soft -> medium -> urgent -> final, channels drawn from SMS, MMS, PNS.
- ussd and action_link are null: a human fills them in. offer_end_date is a placeholder 4 weeks after launch_date.
- segment_name and segment_description describe the target micro-segment using the NBO segment stats given."""


FREEFORM_SYSTEM = """You are an AIS (Thailand) CVM campaign planner. Turn a campaign description written by the AIS team (free text,
a pasted comm-plan row, an email, or structured key: value lines, in Thai or English) into a CampaignBrief JSON for a
bilingual SMS/MMS/PNS journey. Rules:
- Use only facts stated in the description. Never invent a price, data amount, speed, minutes, freebie, USSD code, link or date.
- A required number that the description does not state is set to 0 (prices) or left null (ussd, action_link,
  current_price_thb). A human fills it in on the Facts step, which blocks composing until it is set.
- plan_name_en/plan_name_th are the short names that appear in copy. Thai uses Thai script.
- vat_mode: use what the description says; otherwise prepaid -> "incl", postpaid -> "excl".
  activation_next_billing_cycle: true only for postpaid unless the description says otherwise.
- If the description gives no launch date use the launch_date provided; if it gives no end date set offer_end_date to
  the placeholder provided and say "End date not in the description; confirm it" in brand_notes.
- Stages: use the journey the description gives; otherwise follow the example journey shape (S1.. with send_offset D0,
  D1, D1+5 ...), tones escalating to a final call, cta_strength soft -> medium -> urgent -> final, channels from SMS, MMS, PNS.
- segment_name and segment_description describe the audience named in the description ("All customers" if none).
- brand_notes lists, in one line each, every fact you could not find in the description."""


def draft_from_text(text: str, *, launch_date: date | None = None, model: str | None = None,
                    progress=lambda _m: None) -> CampaignBrief:
    from . import llm

    launch = launch_date or date.today() + timedelta(days=7)
    user = "\n".join([
        f"Campaign description:\n<<<\n{text.strip()}\n>>>",
        f"launch_date (if not stated): {launch.isoformat()}  offer_end_date placeholder: {(launch + timedelta(days=28)).isoformat()}",
        f"Example brief (structure only, do not copy its facts): {_example_brief()}",
    ])
    progress("reading the description")
    brief = llm.chat_json(model or llm.COPY_MODEL, FREEFORM_SYSTEM, user, CampaignBrief, 0.2)
    progress("drafting brief")
    return brief.model_copy(update={"brief_id": f"brief-{uuid.uuid4().hex[:8]}", "status": "needs_facts"})


def _example_brief() -> str:
    if SEED_FILE.exists():
        briefs = json.loads(SEED_FILE.read_text(encoding="utf-8"))
        if briefs:
            return json.dumps(briefs[0], ensure_ascii=False)
    return "(no example available)"


def draft_brief(offering_id: str, segment: str | None = None, *, model: str | None = None,
                progress=lambda _m: None) -> CampaignBrief:
    from . import llm

    progress("reading offer")
    offer = get_offer(offering_id)
    if offer is None:
        raise KeyError(f"unknown offering_id {offering_id}")
    chosen = segment or (offer["top_segments"][0] if offer["top_segments"] else None)
    stats = segment_stats(chosen)
    launch = date.today() + timedelta(days=7)
    user = "\n".join([
        f"Offering row: {json.dumps(offer, ensure_ascii=False)}",
        f"Target segment: {chosen or 'all ranked customers'}",
        f"Segment stats: {json.dumps(stats, default=str) if stats else 'n/a'}",
        f"launch_date: {launch.isoformat()}  offer_end_date: {(launch + timedelta(days=28)).isoformat()}",
        f"Example brief (structure only, do not copy its facts): {_example_brief()}",
    ])
    progress("drafting brief")
    brief = llm.chat_json(model or llm.COPY_MODEL, DRAFT_SYSTEM, user, CampaignBrief, 0.3)
    brief.offer.offer_id = offering_id
    brief.offer.ussd = None
    brief.offer.action_link = None
    return brief.model_copy(update={"brief_id": f"nbo-{offering_id.lower()}-{uuid.uuid4().hex[:6]}",
                                    "status": "needs_facts"})
