"""Create or update the Campaign Studio Genie Agent (formerly Genie Space). Safe to rerun.

    uv run python scripts/setup_genie.py --profile <p> --catalog <c> --schema <s> --warehouse <id> --app <app_name>
        [--title "AIS Campaign Studio"] [--wait-minutes 20] [--dry-run]

Waits for the gold tables from the Lakeflow pipeline in <catalog>.<schema>, checks every example SQL with
EXPLAIN, then creates the space (or updates the one with the same title) and grants CAN_RUN to the app service
principal. Prints the space id. --dry-run stops after EXPLAIN and prints the serialized space instead.
"""
from __future__ import annotations

import argparse
import re
import hashlib
import json
import time

from databricks.sdk import WorkspaceClient

DESCRIPTION = (
    "Ask about AIS (Thailand) campaign offers, target segments, generated comm plans, creatives, run history and "
    "campaign results. Covers the offer catalog per segment, lifecycle status of each campaign brief, message "
    "checks, Brand QA runs, and conversion by channel and variant."
)
GOLD = ["gold_campaign_offers", "gold_segment_summary", "gold_campaign_results"]
APP_TABLES = ["campaign_briefs", "comm_plans", "creatives", "generation_log"]
# With the app on Lakebase these tables are read through the current-state views the sync pipeline builds.
APP_TABLE_SUFFIX = ""


def physical(name: str) -> str:
    return name + APP_TABLE_SUFFIX if name in APP_TABLES else name


def qualify_app_tables(text: str) -> str:
    if not APP_TABLE_SUFFIX:
        return text
    pattern = r"(?<=\.)(" + "|".join(APP_TABLES) + r")\b(?!" + re.escape(APP_TABLE_SUFFIX) + ")"
    return re.sub(pattern, lambda m: m.group(1) + APP_TABLE_SUFFIX, text)


def sid(*parts: str) -> str:
    """Stable 32-hex id so reruns produce the same serialized space."""
    return hashlib.md5("|".join(parts).encode()).hexdigest()


def col(name, description=None, synonyms=None, match=False, exclude=False):
    c = {"column_name": name}
    if description:
        c["description"] = [description]
    if synonyms:
        c["synonyms"] = synonyms
    if match:
        c["enable_format_assistance"] = True
        c["enable_entity_matching"] = True
    if exclude:
        c["exclude"] = True
    return c


COLUMNS = {
    "gold_campaign_offers": [
        col("offer_code", "AIS catalog offer code (plan code).", ["plan code", "package code"]),
        col("package_name_en", "Package name in English.", ["package", "plan name"]),
        col("package_name_th", "Package name in Thai."),
        col("product_line", "prepaid or postpaid.", ["product line", "line"], match=True),
        col("current_price_thb", "Price of the customer's current plan in THB, VAT handled per vat_mode."),
        col("target_price_thb", "Price of the offered plan in THB, VAT handled per vat_mode.", ["offer price", "price"]),
        col("vat_mode", "incl = price already includes 7% VAT (prepaid). excl = price before 7% VAT (postpaid).",
            ["VAT", "tax mode"], match=True),
        col("segment_code", "Target segment code; one row per offer x segment.", ["segment id"], match=True),
        col("segment_name", "Target segment name.", ["segment", "audience"], match=True),
        col("segment_size", "Number of subscribers in the segment.", ["audience size", "subscribers"]),
        col("granularity", "micro = granular segment, broad = broad segment.", match=True),
        col("channels", "Array of channels the offer can be sent on (SMS, MMS, PNS, ...)."),
        col("launch_date", "Campaign launch date (Gregorian calendar)."),
        col("offer_end_date", "Last day the offer is valid (Gregorian calendar).", ["end date", "expiry", "expires"]),
        col("ussd", "USSD code customers dial to accept the offer.", ["dial code", "short code"]),
        col("quality_issues", "Array of data quality problems found during import; empty array means clean."),
        col("source_file", exclude=True),
        col("ingested_at", exclude=True),
    ],
    "gold_segment_summary": [
        col("segment_code", "Target segment code.", ["segment id"], match=True),
        col("segment_name", "Target segment name.", ["segment", "audience"], match=True),
        col("product_line", "prepaid or postpaid.", match=True),
        col("granularity", "micro = granular segment, broad = broad segment.", match=True),
        col("segment_size", "Number of subscribers in the segment.", ["audience size", "subscribers"]),
        col("offer_count", "Number of catalog offers targeting the segment."),
        col("last_offer_end_date", "Latest offer end date across the segment's offers."),
        col("rows_with_quality_issues", "Offer rows for the segment with at least one quality issue."),
    ],
    "gold_campaign_results": [
        col("brief_id", "Campaign brief id; joins to campaign_briefs.", ["campaign id"]),
        col("channel", "SMS, MMS or PNS.", match=True),
        col("variant", "A/B test variant label.", ["arm", "version"], match=True),
        col("sends", "Messages delivered.", ["delivered", "volume"]),
        col("conversions", "Customers who took the offer.", ["takers", "uptake"]),
        col("revenue_thb", "Incremental revenue in THB."),
        col("open_rate", "opens / sends. SMS has no open tracking, so SMS open_rate is 0."),
        col("click_rate", "clicks / sends."),
        col("conversion_rate", "conversions / clicks.", ["CVR", "take rate"]),
    ],
    "campaign_briefs": [
        col("brief_id", "Campaign brief id; joins to comm_plans, creatives and generation_log.", ["campaign id"]),
        col("status", "Lifecycle status. Legacy values: draft means needs_facts, generated means in_review.",
            ["lifecycle", "stage", "state"], match=True),
        col("payload", "Full brief as JSON: campaign_name, segment_name, launch_date, offer.{plan_code, "
            "target_price_thb, vat_mode, offer_end_date, ussd}, stages."),
    ],
    "comm_plans": [
        col("brief_id", "Campaign brief id."),
        col("message_id", "Row key. Message rows: channel plus stage, e.g. SMS-S6. Creative check rows: the creative_id. "
            "PLAN: the plan-level check."),
        col("channel", "SMS, MMS or PNS.", ["channel"], match=True),
        col("stage_key", "Journey stage S1..S6."),
        col("payload", "Message copy as JSON (body_th, body_en, header_th, ...). NULL on creative check rows and PLAN."),
        col("report", "Check report as JSON: passed (bool) and issues[] of {severity, rule, message}. On creative "
            "check rows this is the Brand QA result.", ["Brand QA", "checks"]),
        col("model", "LLM endpoint that wrote the copy."),
    ],
    "creatives": [
        col("creative_id", "Creative id: brief, message and variant, e.g. postpaid-seg3-399-MMS-S3-V4."),
        col("brief_id", "Campaign brief id."),
        col("payload", "Creative as JSON: channel, variant, template, theme, copy_th, copy_en."),
        col("rendered_paths", exclude=True),
        col("background_path", exclude=True),
    ],
    "generation_log": [
        col("kind", "Run type: generate_plan, regenerate_message, draft_brief, background, qa_creative and "
            "qa_samples (both shown as Brand QA in the app), batch_generate, genie_ask.", ["run type"], match=True),
        col("status", "queued, running, done or error.", match=True),
        col("brief_id", "Campaign brief id, null for runs not tied to a campaign."),
        col("detail", "Run detail JSON: progress, error, model, usage."),
    ],
}

INSTRUCTIONS = """## PURPOSE
- Answer questions from AIS (Thailand mobile operator) marketing and campaign ops about campaign offers, segments, comm plans, creatives, Brand QA and campaign results.

## DISAMBIGUATION
- Dates in every table are Gregorian. Thai users often write Buddhist Era (BE) years: BE = CE + 543, so 2569 means 2026. Convert any year of 2500 or above before filtering, and show both, e.g. 22 Dec 2026 (22 ธ.ค. 2569).
- "This month" and "this week" are relative to current_date().
- Lifecycle order: imported, needs_facts, ready (Ready to compose), in_review, approved, exported. campaign_briefs.status may hold legacy values: draft means needs_facts, generated means in_review.
- comm_plans holds three row kinds: messages (payload not null), creative checks (payload null, message_id is a creative_id) and one PLAN row per campaign.
- "Failed Brand QA" means creative check rows whose report has passed = false. "Failed message checks" means message rows whose report has passed = false.
- A campaign, a brief and a brief_id are the same thing.

## DATA QUALITY NOTES
- vat_mode incl means the price already includes 7% VAT (prepaid). excl means the price is before 7% VAT (postpaid). Never compare prices across vat_modes without stating the mode; the VAT-inclusive price for excl rows is price x 1.07.
- gold_campaign_offers.quality_issues is an empty array for clean rows.
- gold_campaign_results stores rates per row; when grouping, recompute rates from summed counts instead of averaging them. conversion_rate is conversions / clicks.
- Brief ids ending in -rerun-YYYYMMDD are re-runs of the seeded campaign of the same prefix.

## Instructions you must follow when providing summaries
- Prices in THB with the VAT mode, e.g. THB 499 (excl. VAT).
- Rates as percentages with one decimal place.
- State the date range used."""


def example(q: str, sql: str) -> dict:
    return {"id": sid("ex", q), "question": [q], "sql": [sql]}


def examples(t: str) -> list[dict]:
    return [
        example("Which segments have offers ending this month?", f"""SELECT segment_code, segment_name, offer_code, package_name_en, offer_end_date
FROM {t}.gold_campaign_offers
WHERE offer_end_date BETWEEN date_trunc('MONTH', current_date()) AND last_day(current_date())
ORDER BY offer_end_date, segment_code"""),
        example("How many campaigns are at each lifecycle status?", f"""SELECT CASE status WHEN 'draft' THEN 'needs_facts' WHEN 'generated' THEN 'in_review' ELSE status END AS lifecycle_status,
  COUNT(*) AS campaigns
FROM {t}.campaign_briefs
GROUP BY 1
ORDER BY array_position(array('imported','needs_facts','ready','in_review','approved','exported'), lifecycle_status)"""),
        example("Which campaigns failed their message checks, and on which rules?", f"""SELECT cp.brief_id, issue.rule, COUNT(*) AS error_issues, COUNT(DISTINCT cp.message_id) AS messages
FROM {t}.comm_plans cp
LATERAL VIEW explode(from_json(get_json_object(cp.report, '$.issues'), 'array<struct<severity:string,rule:string,message:string>>')) i AS issue
WHERE cp.payload IS NOT NULL AND get_json_object(cp.report, '$.passed') = 'false' AND issue.severity = 'error'
GROUP BY cp.brief_id, issue.rule
ORDER BY error_issues DESC"""),
        example("Compare offer prices including VAT for prepaid and postpaid", f"""SELECT product_line, vat_mode, offer_code,
  target_price_thb AS listed_price_thb,
  ROUND(CASE WHEN vat_mode = 'excl' THEN target_price_thb * 1.07 ELSE target_price_thb END, 2) AS price_incl_vat_thb
FROM {t}.gold_campaign_offers
GROUP BY ALL
ORDER BY product_line, price_incl_vat_thb"""),
        example("How many messages per channel does each campaign plan have?", f"""SELECT b.brief_id, get_json_object(b.payload, '$.campaign_name') AS campaign_name, cp.channel, COUNT(*) AS messages
FROM {t}.campaign_briefs b
JOIN {t}.comm_plans cp ON cp.brief_id = b.brief_id
WHERE cp.payload IS NOT NULL
GROUP BY ALL
ORDER BY b.brief_id, cp.channel"""),
        example("How many Brand QA and image runs ran per campaign, and how many errored?", f"""SELECT brief_id, kind, COUNT(*) AS runs, COUNT_IF(status = 'error') AS errored
FROM {t}.generation_log
WHERE kind IN ('qa_creative', 'qa_samples', 'background')
GROUP BY ALL
ORDER BY brief_id, kind"""),
        example("Which creative templates were used per channel?", f"""SELECT get_json_object(payload, '$.channel') AS channel, get_json_object(payload, '$.template') AS template, COUNT(*) AS creatives
FROM {t}.creatives
GROUP BY ALL
ORDER BY channel, creatives DESC"""),
        example("Which offer rows have data quality issues?", f"""SELECT offer_code, segment_code, quality_issues
FROM {t}.gold_campaign_offers
WHERE size(quality_issues) > 0
ORDER BY offer_code"""),
    ]


SAMPLE_QUESTIONS = [
    "Which segments have offers ending this month?",
    "Show conversion rate by channel and variant",
    "Which campaigns failed Brand QA?",
    "How many campaigns are in each lifecycle status?",
    "What is the price including VAT of each postpaid offer?",
    "Which offers end before 31 ธ.ค. 2569?",
    "Which micro segments are the largest?",
    "How many SMS, MMS and PNS messages does each campaign have?",
    "Which offer rows have data quality issues?",
]


def build_space(fq: str, extra_examples: list[dict], existing_columns: dict[str, set[str]]) -> str:
    tables = []
    for name in GOLD + APP_TABLES:
        entry = {"identifier": f"{fq}.{physical(name)}"}
        configs = [c for c in COLUMNS.get(name, []) if c["column_name"] in existing_columns[name]]
        if configs:
            entry["column_configs"] = sorted(configs, key=lambda c: c["column_name"])
        tables.append(entry)
    space = {
        "version": 2,
        "config": {"sample_questions": sorted(
            [{"id": sid("sq", q), "question": [q]} for q in SAMPLE_QUESTIONS], key=lambda x: x["id"])},
        "data_sources": {"tables": sorted(tables, key=lambda t: t["identifier"])},
        "instructions": {
            "text_instructions": [{"id": sid("ti"), "content": [line + "\n" for line in INSTRUCTIONS.splitlines()]}],
            "example_question_sqls": sorted(examples(fq) + extra_examples, key=lambda x: x["id"]),
        },
    }
    return qualify_app_tables(json.dumps(space))


def results_examples(fq: str) -> list[dict]:
    return [
        example("Show conversion rate by channel and variant", f"""SELECT channel, variant,
  SUM(sends) AS sends, SUM(clicks) AS clicks, SUM(conversions) AS conversions,
  ROUND(100.0 * SUM(conversions) / NULLIF(SUM(clicks), 0), 1) AS conversion_rate_pct
FROM {fq}.gold_campaign_results
GROUP BY channel, variant
ORDER BY channel, variant"""),
        example("Which micro segments are the largest?", f"""SELECT segment_code, segment_name, product_line, segment_size, offer_count
FROM {fq}.gold_segment_summary
WHERE granularity = 'micro'
ORDER BY segment_size DESC
LIMIT 10"""),
    ]


def table_columns(w: WorkspaceClient, fq: str, name: str) -> set[str] | None:
    try:
        return {c.name for c in w.tables.get(f"{fq}.{physical(name)}").columns or []}
    except Exception:
        return None


def wait_for_tables(w: WorkspaceClient, fq: str, minutes: float) -> dict[str, set[str]]:
    deadline = time.time() + minutes * 60
    while True:
        cols = {n: table_columns(w, fq, n) for n in GOLD + APP_TABLES}
        missing = [n for n, c in cols.items() if c is None]
        if not missing:
            return cols
        if time.time() > deadline:
            raise SystemExit(f"tables still missing in {fq} after {minutes} min: {missing}")
        print(f"waiting for {missing}", flush=True)
        time.sleep(30)


def explain_all(w: WorkspaceClient, warehouse: str, items: list[dict]) -> None:
    bad = []
    for ex in items:
        r = w.statement_execution.execute_statement(warehouse_id=warehouse, statement="EXPLAIN " + ex["sql"][0],
                                                    wait_timeout="30s")
        text = json.dumps(r.result.data_array if r.result else None)
        if r.status.error or "AnalysisException" in text or "[UNRESOLVED" in text:
            bad.append((ex["question"][0], r.status.error.message if r.status.error else text[:300]))
    if bad:
        raise SystemExit("example SQL failed EXPLAIN:\n" + "\n".join(f"- {q}: {e}" for q, e in bad))


def find_space(w: WorkspaceClient, title: str) -> str | None:
    token = None
    while True:
        page = w.genie.list_spaces(page_size=100, page_token=token)
        for s in page.spaces or []:
            if s.title == title:
                return s.space_id
        token = page.next_page_token
        if not token:
            return None


def grant_app(w: WorkspaceClient, space_id: str, app_name: str) -> str:
    sp = w.apps.get(app_name).service_principal_client_id
    w.api_client.do("PATCH", f"/api/2.0/permissions/genie/{space_id}",
                    body={"access_control_list": [{"service_principal_name": sp, "permission_level": "CAN_RUN"}]})
    return sp


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True)
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--schema", required=True, help="schema in --catalog the space reads")
    ap.add_argument("--title", default="AIS Campaign Studio", help="space title; an existing space with it is updated")
    ap.add_argument("--warehouse", required=True)
    ap.add_argument("--wait-minutes", type=float, default=20)
    ap.add_argument("--app", required=True, help="app whose service principal gets CAN_RUN")
    ap.add_argument("--app-table-suffix", default="", help="read the app tables as <name><suffix>, e.g. _current on Lakebase")
    ap.add_argument("--dry-run", action="store_true", help="print the serialized space; create and grant nothing")
    args = ap.parse_args()
    global APP_TABLE_SUFFIX
    APP_TABLE_SUFFIX = args.app_table_suffix
    w = WorkspaceClient(profile=args.profile)
    fq = f"{args.catalog}.{args.schema}"

    cols = wait_for_tables(w, fq, args.wait_minutes)
    extra = results_examples(fq)
    explain_all(w, args.warehouse, examples(fq) + extra)
    serialized = build_space(fq, extra, cols)
    if args.dry_run:
        print(json.dumps(json.loads(serialized), indent=2))
        return

    space_id = find_space(w, args.title)
    if space_id:
        w.genie.update_space(space_id, serialized_space=serialized, title=args.title, description=DESCRIPTION,
                             warehouse_id=args.warehouse)
        print(f"updated {space_id}")
    else:
        space_id = w.genie.create_space(args.warehouse, serialized, title=args.title,
                                        description=DESCRIPTION).space_id
        print(f"created {space_id}")
    try:
        print(f"granted CAN_RUN to app SP {grant_app(w, space_id, args.app)}")
    except Exception as exc:
        print(f"could not grant the app SP: {exc}")
    host = w.config.host.rstrip("/")
    print(json.dumps({"space_id": space_id, "url": f"{host}/genie/rooms/{space_id}"}))


if __name__ == "__main__":
    main()
