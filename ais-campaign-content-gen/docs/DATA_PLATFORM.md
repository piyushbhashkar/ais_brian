# Data platform: offer catalog and campaign results

AIS's product catalog exports offers per segment as a large Excel workbook. A Lakeflow Spark Declarative Pipeline
loads each drop into Unity Catalog, types and checks every row, and publishes `gold_campaign_offers`, which the
Campaign Studio app reads to create briefs. A second feed loads send results for performance measurement.

## Flow

```
data/catalog/ais_offer_catalog_2026W48.xlsx  (scripts/gen_offer_catalog.py, or a real catalog export)
        |  upload (app POST /api/offers/import, or databricks fs cp)
        v
/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/offer_drops/*.xlsx | *.csv
        |  Auto Loader (read_files format=excel, plus a csv flow)
        v
bronze_offer_drops  ->  silver_campaign_offers  ->  gold_campaign_offers  ->  gold_segment_summary
                        (typed, checks, ai_translate)  (latest row per offer x segment)

/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/campaign_results/*.csv
        v
bronze_campaign_results  ->  gold_campaign_results
```

Pipeline: `ais_offer_catalog_pipeline` (bundle resource `offer_catalog` in `resources/pipeline.yml`), id
`2fca2191-f643-48b6-a454-3047285fe2f5`, serverless, triggered. In the dev target the name shows as
`[dev deepak_jayakumaran] ais_offer_catalog_pipeline`. Source: `pipelines/transformations/*.sql`. Volume paths come
from the pipeline configuration keys `offer_drops_path` and `campaign_results_path`.

## Excel ingest

Databricks reads `.xlsx` natively. `read_files(..., format => 'excel', headerRows => 1)` works on the SQL warehouse
and inside the pipeline's Auto Loader stream, so the app does not need to convert workbooks to CSV. The pipeline
reads the first sheet. CSV drops are also accepted through a second flow into the same bronze table.

## Drop format (what the app must write)

- Write the uploaded file unchanged to `/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/offer_drops/`.
  Extension `.xlsx` or `.csv`. Other extensions are ignored.
- Give every upload a new file name, for example `<original-stem>_<YYYYMMDDHHMMSS>.xlsx`. Auto Loader processes each
  file name once, so overwriting a name with new content is not picked up.
- Row 1 is the header. Column names are snake_case and match the list below. Columns may come in any order. A
  missing column loads as NULL; an unknown column lands in `bronze_offer_drops._rescued_data`.
- One row per offer x segment. The key is `(offer_code, segment_code)`. A later drop with the same key replaces the
  earlier row in gold, so a correction drop can carry only the fixed rows.
- After writing, start an update: `WorkspaceClient().pipelines.start_update(pipeline_id="2fca2191-f643-48b6-a454-3047285fe2f5")`.
  The app service principal has `CAN_RUN` on the pipeline. Return the update id as `run_id`; poll
  `pipelines.get_update(pipeline_id, update_id).update.state` until `COMPLETED` or `FAILED`. A run on a warm
  pipeline takes about 2 minutes.

Columns (all read as text in bronze, typed in silver):

| Column | Format |
|---|---|
| `offer_code`, `package_name_en`, `package_name_th` | text; a blank Thai name is filled by `ai_translate` |
| `product_line` | `prepaid` or `postpaid` |
| `current_price_thb`, `target_price_thb` | number, THB |
| `vat_mode` | `incl` or `excl` |
| `data_tier_{1..3}_gb`, `data_tier_{1..3}_speed` | GB (blank = unlimited), speed text such as `5G max`, `20Mbps` |
| `voice_all_networks_min`, `voice_per_call_cap_min`, `voice_onnet_per_call_cap_min` | integer minutes |
| `voice_onnet_free_24h` | `Y` or `N` |
| `voice_excess_rate_thb_per_min` | number |
| `freebie_{1,2}_kind`, `_name_en`, `_name_th`, `_data_gb`, `_validity_days`, `_validity_hours`, `_free_months`, `_price_after_thb` | kind is `data`, `content` or `wifi` |
| `validity_days` | integer |
| `ussd`, `action_link` | text |
| `segment_code`, `segment_name`, `segment_description` | text |
| `segment_size` | integer subscriber count |
| `granularity` | `micro` or `broad` |
| `channels` | values separated by `\|`, `,` or `;`, for example `SMS\|MMS\|PNS` |
| `launch_date`, `offer_end_date` | `YYYY-MM-DD` |
| `priority` | integer, 1 is highest |

Results feed: CSV in `assets/campaign_results/` with header
`brief_id,channel,variant,send_date,sends,opens,clicks,conversions,revenue_thb`, one row per brief x channel x
variant x send day.

## Tables

All in `ais_nbo_demo_catalog.campaign_studio`.

| Table | Type | Grain | Rows (2026W48 synthetic drop) |
|---|---|---|---|
| `bronze_offer_drops` | streaming table | one per sheet row, every drop kept | 1,500 |
| `silver_campaign_offers` | streaming table | one per sheet row, typed, with `quality_issues` | 1,500 |
| `gold_campaign_offers` | materialized view | latest row per `(offer_code, segment_code)`; CONTRACT_V2 columns | 1,500 (300 offers x 5 segments) |
| `gold_segment_summary` | materialized view | one per segment: offer count, size, price range, window, rows needing facts | 39 |
| `bronze_campaign_results` | streaming table | one per brief x channel x variant x day | 252 |
| `gold_campaign_results` | materialized view | one per brief x channel x variant: totals and rates | 18 |

`gold_campaign_offers` columns: `offer_code, package_name_en, package_name_th, product_line, current_price_thb,
target_price_thb, vat_mode, data_tiers_json, voice_json, freebies_json, validity_days, ussd, action_link,
segment_code, segment_name, segment_description, segment_size, granularity, channels (array<string>), launch_date,
offer_end_date, priority, source_file, ingested_at, quality_issues (array<string>)`. The JSON columns use the app's
offer model keys: `data_tiers_json` is `[{amount_gb, speed}]`, `voice_json` is `{all_networks_min, per_call_cap_min,
onnet_free_24h, onnet_per_call_cap_min, excess_rate_thb_per_min}`, `freebies_json` is `[{kind, name_en, name_th,
data_gb, validity_days, validity_hours, free_months, price_after_thb}]`. Null fields are kept as `null`.

`gold_campaign_results` columns: `brief_id, channel, variant, sends, opens, clicks, conversions, revenue_thb,
open_rate, click_rate, conversion_rate, first_send_date, last_send_date`. SMS has no open tracking, so its `opens` is 0.

## Quality rules

Silver runs warn-only expectations (visible in the pipeline UI and event log) and writes the same checks into
`quality_issues`, so no row is dropped. An empty array means the row is campaign-ready; the Import agent maps a
non-empty array to `needs_facts`.

| `quality_issues` value | Rule | Expectation |
|---|---|---|
| `missing_offer_code` | offer_code blank | `offer_code_present` |
| `missing_ussd` | ussd blank | `ussd_present` |
| `missing_current_price`, `current_price_not_numeric: <raw>` | price blank, or not a number | `current_price_numeric` |
| `missing_target_price`, `target_price_not_numeric: <raw>` | same for target price | `target_price_numeric` |
| `missing_offer_end_date`, `offer_end_date_invalid: <raw>` | end date blank or not a date | `end_date_valid` |
| `offer_end_date_in_past: <date>` | end date before the ingest date | `end_date_after_ingest` |
| `offer_end_before_launch` | end date before launch date | `end_after_launch` |
| `unknown_product_line`, `unknown_granularity`, `unknown_vat_mode` | value outside the allowed set | `*_known` |
| `package_name_th_model_filled` | Thai name was blank; `ai_translate(package_name_en, 'th')` filled it | none (label, not a failure) |

The date check uses the ingest date, so a row that expires after it was loaded keeps an empty list until the next
drop re-ingests it.

Current counts in gold (synthetic drop): 9 rows carry issues. The four seeded bad rows on offer
`AIS_399B_50GB_PE_0003` are caught: `missing_ussd` (PE-SEG029), `offer_end_date_in_past: 2026-10-31` plus
`offer_end_before_launch` (PE-SEG030), `current_price_not_numeric: 399 บาท (TBC)` (PE-SEG021) and
`target_price_not_numeric: TBD` (PE-SEG036). Five rows carry `package_name_th_model_filled`. Silver expectation
failures: `ussd_present` 1, `current_price_numeric` 1, `target_price_numeric` 1, `end_date_after_ingest` 1,
`end_after_launch` 1; the rest 0. Both `gold_campaign_results` expectations (`clicks_not_above_sends`,
`conversions_not_above_clicks`) pass on all 18 rows.

## Governance

`scripts/setup_governance.sql` sets column comments on `gold_campaign_offers` and `gold_campaign_results`, tags every
table, and grants the app service principal `d5be91b9-aee2-4ce8-9280-1de1191c5c9e` `SELECT` on the three gold tables
plus `READ VOLUME` and `WRITE VOLUME` on `assets`. Table comments live in the pipeline SQL. Comments and tags survive
pipeline refreshes, including a full refresh.

The workspace enforces governed tag policies, so tags use the allowed values: `domain=sales`,
`source_system=product|marketing`, `data_quality=bronze|silver|gold`, `sensitivity=internal`. The governed `pii` key
only accepts `ssn` or `address`, so the free key `contains_pii=false` records that these tables hold no
subscriber-level data. Other free keys: `layer`, `consumer=campaign_studio_app`, and `model_filled=possible` on
`gold_campaign_offers.package_name_th`.

## Rerun

```bash
uv run python scripts/gen_offer_catalog.py            # deterministic; rewrites data/catalog/*
databricks bundle deploy --profile fevm-nbo           # pipeline code and settings
databricks fs cp data/catalog/ais_offer_catalog_2026W48.xlsx \
  dbfs:/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/offer_drops/ --profile fevm-nbo
databricks fs cp data/catalog/campaign_results_2026W48.csv \
  dbfs:/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/campaign_results/ --profile fevm-nbo
databricks pipelines start-update 2fca2191-f643-48b6-a454-3047285fe2f5 --profile fevm-nbo
APP=ais-campaign-studio SCHEMA=campaign_studio scripts/run_sql.sh scripts/setup_governance.sql
```

To drop every loaded row and reload only the files now in the folders, run
`databricks pipelines start-update <id> --full-refresh`. This rebuilds the streaming tables from scratch.
