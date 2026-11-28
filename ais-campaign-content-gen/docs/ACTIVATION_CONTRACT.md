# Activation contract

Campaign Studio publishes approved content as Unity Catalog objects in `ais_nbo_demo_catalog.campaign_studio`. An audience tool such as CustomerLake Campaign Agents, Braze Cloud Data Ingestion, or any reverse ETL job reads them with SQL, and no Campaign Studio code runs on its side. Agents get the same rows over MCP with `get_activation_pack(brief_id)`.

Labels. **[ran]** means I ran it against workspace `fevm-nbo`, warehouse `cd0a61e991771eba`, on 2026-11-23. **[read]** means I read it in code or in a public doc linked here. **[assumed]** means nobody has confirmed it.

CustomerLake is not in this workspace and has no documented extension point [read: `docs/CUSTOMERLAKE_CAMPAIGN_AGENT_FIT.md`], so these tables and views are the whole interface.

## Objects

`scripts/setup_activation.sql` creates all five. It is rerun safe, and a second full run changed nothing [ran].

| Object | Kind | Grain | Rows on 2026-11-23 |
|---|---|---|---|
| `content_activation` | view | approved or exported brief x message x creative x language | 268 over 6 briefs, 268 distinct `content_key` [ran] |
| `audience_content` | view | customer x message | 0, see open gaps [ran] |
| `merge_variable_map` | table | destination x merge variable | 2 [ran] |
| `creative_publications` | table | creative x language | 0, no publish step yet [ran] |
| `audience_segment_members` | table, synthetic | customer x segment_code | 500: 300 in `PO-SEG003`, 200 in `PO-SEG002`, 20% `en` [ran] |

The earlier view `activation_messages` (one row per message x language, 148 rows) is still in the workspace [ran]. The app, MCP tool and tests no longer read it [read]. It can be dropped once the app is redeployed.

## content_activation columns

A message with creatives gives one row per creative and language. A message with no creative (every SMS) gives one `text` row per language. Of the 268 rows, 28 are `text` rows and 240 have a rendered PNG in the volume [ran].

| Column | Meaning |
|---|---|
| `content_key` | `brief_id:message_id:creative_slot:language`, for example `postpaid-seg3-399:PNS-S1:pns_v1:th`. Stable across reruns. Outcomes join on it |
| `brief_id`, `campaign_name` | The Campaign Studio campaign |
| `offer_code`, `segment_code`, `granularity` | From the catalog row. `segment_code` is the audience join key and is NULL for briefs not imported from the catalog |
| `message_id`, `channel`, `stage_key` | `channel` is SMS, MMS or PNS |
| `send_offset`, `send_date`, `offer_end_date` | Send window. `send_date` is `launch_date` shifted by `send_offset` (D1 is launch day, D0 the day before, D1+5 five days after). Do not send after `offer_end_date` |
| `language` | `th` or `en` |
| `creative_slot`, `variant`, `audience_variant` | `mms_v1`, `pns_v3`, `mms_v1_youth`, or `text` |
| `header`, `body` | Copy with Campaign Studio merge tags, normalised to `{{first_name}}`. This is also the CustomerLake form [assumed] |
| `header_braze`, `body_braze` | Same copy with tags rendered as Braze Liquid |
| `merge_variables` | Tag names used in `header` and `body` |
| `cta_ussd`, `action_link` | Call to action from the offer facts |
| `creative_id`, `creative_volume_path` | Rendered PNG in the volume. Not public |
| `creative_asset_url` | Public HTTPS URL from `creative_publications`. NULL until a publish step runs |
| `status`, `approved_by`, `approved_at` | Only `approved` and `exported` briefs appear |
| `updated_at` | Latest change to the brief, plan, creative or publication. Incremental syncs read it |

## Merge tags per destination

`merge_variable_map` holds one row per destination and variable. Campaign Studio prompts write one tag, `{{first_name}}` [read: `app/campaign_core/prompts.py`].

| Destination | `{{first_name}}` becomes | A tag missing from the map becomes | Source |
|---|---|---|---|
| Braze | `{{${first_name}}}` | `{{custom_attribute.${name}}}` | [read: [supported personalization tags](https://www.braze.com/docs/user_guide/personalization_and_dynamic_content/liquid/supported_personalization_tags), [using Liquid](https://www.braze.com/docs/user_guide/personalization_and_dynamic_content/liquid/using_liquid)] |
| CustomerLake | `{{first_name}}`, mapped to profile column `first_name` | `{{name}}` | [assumed]. The DAIS session says agents "map personalization variables" and no doc describes the input format |

A live query rendered `คุณ{{ first_name }} ได้ {{points}} แต้ม` as `คุณ{{${first_name}}} ได้ {{custom_attribute.${points}}} แต้ม` through the map [ran]. None of the 6 approved briefs uses a merge tag yet, so `body_braze` equals `body` on live rows today [ran]. To add a destination or a tag, insert rows into the map. The view needs no change.

## Audience join

No table in `ais_nbo_demo_catalog` assigns customers to catalog segment codes. The per-customer segment tables use other code sets, for example `v2_lakeflow.silver_segment_assignments` uses `SEG-DIG-001` and `true_gold.customers` uses names like `5G Upgrade Potentials`, while the catalog uses `PO-SEG003` [ran]. So `audience_segment_members` is a synthetic table in the expected input shape.

| Input column | Meaning |
|---|---|
| `customer_id` | Stable id from the one-row-per-customer profile |
| `segment_code` | Catalog segment code, same values as `content_activation.segment_code` |
| `preferred_language` | `th` or `en`. NULL means `th` |
| `as_of_date` | When the membership was computed |

`audience_content` joins it to `content_activation` on `segment_code` and language. It gives each customer one core variant per message from a stable hash of `customer_id`, `brief_id` and `message_id`, and drops rows past `offer_end_date`. To use a real audience, replace `audience_segment_members` with a view of the same shape over the CustomerLake audience or the NBO output.

The live view returns 0 rows, because no approved brief has a `segment_code` [ran]. The same SQL run with `postpaid-seg3-399` treated as `PO-SEG003` returned 3,600 rows: 300 customers x 12 messages, one row per customer and message [ran].

## Flow for CustomerLake or Braze

1. A reviewer approves the brief in Campaign Studio. Its rows appear in `content_activation`.
2. CustomerLake builds the audience and exposes it in the `audience_segment_members` shape. Braze can query the same view directly as a CDI connected source, which "directly queries your data warehouse to create new segments" [read: [connected sources](https://www.braze.com/docs/user_guide/data/cloud_ingestion/connected_sources)].
3. CustomerLake reads `audience_content`, maps each name in `merge_variables` to a profile column, and schedules each row on `send_date` [assumed].
4. For Braze, sync `content_activation` as a catalog through Cloud Data Ingestion. Databricks is a supported warehouse source, and catalog syncs need `ID`, `UPDATED_AT` and a JSON `PAYLOAD` column [read: [CDI integrations](https://www.braze.com/docs/user_guide/data/cloud_ingestion/integrations), [sync catalogs](https://www.braze.com/docs/user_guide/data/cloud_ingestion/sync_catalogs_data)]. Use `content_key` as `ID`, `updated_at` as `UPDATED_AT`, and pack `body_braze`, `header_braze`, `channel`, `send_date` and `creative_asset_url` into `PAYLOAD`. Sync `content_key` per user from `audience_content` as a custom attribute, and the message template reads `{% catalog_items <catalog> {{custom_attribute.${content_key}}} %}` [read: [catalog Liquid syntax](https://www.braze.com/docs/user_guide/data/activation/catalogs/using_catalogs)]. That CDI layout is not built here [assumed].
5. The destination sends `content_key` with every delivery, and outcomes come back keyed by it (next section).

## Outcomes

Outcomes land as CSV in `/Volumes/ais_nbo_demo_catalog/campaign_studio/assets/campaign_results/`. The pipeline reads them into `bronze_campaign_results` and rolls them up to `gold_campaign_results`.

| Column | Meaning |
|---|---|
| `brief_id`, `channel`, `variant`, `send_date` | As before |
| `sends`, `opens`, `clicks`, `conversions`, `revenue_thb` | Counts for that day |
| `content_key` | Last column. NULL in files written before this change |

Before this change the Launch "Record results" form wrote only to Lakebase, keyed by channel and a `V1`-style variant, while the pipeline read volume CSVs keyed by channel and an `A`/`B` variant. The two never met [read: `app/routes_workflow.py`, `app/campaign_core/lakebase.py`, `pipelines/transformations/`]. Now the form lists the brief's `content_activation` rows. `POST /api/campaigns/{brief_id}/results` takes `content_key` and checks it against the brief. It sets channel, variant and send date from the content row, writes Lakebase, and drops a CSV into the volume folder that the pipeline reads [read]. A local run through the browser produced `postpaid-seg3-399,PNS,V1,2026-09-10,500,0,20,0,0.0,postpaid-seg3-399:PNS-S1:pns_v1:th` [ran: STORAGE=local]. The new bronze schema reads the 252 existing rows unchanged, with `content_key` NULL and nothing rescued [ran: `read_files` query]. The pipeline itself has not been redeployed [read].

## Open gaps

1. **Public image URLs, the main open gap.** Braze and most customer engagement platforms need a public HTTPS image URL, and a UC volume path is not public. `creative_asset_url` stays NULL until something writes to `creative_publications`. There are three ways to fill it:
   - Braze media library. `POST /media_library/create` takes `asset_file` (binary) or a public `asset_url`, and returns a `url` per asset [read: [Braze API](https://www.braze.com/docs/api/endpoints/media_library/manage_assets/create)]. A job could read the PNG from the volume and upload the bytes. The docs do not say whether that URL can be used outside Braze [read]. MMS images should be 600 KB or less [read: [media library](https://www.braze.com/docs/user_guide/engagement_tools/templates_and_media/media_library)].
   - A signed URL service that reads the volume and returns time-limited links. The URL would have to outlive the send window.
   - An external location on cloud storage behind a CDN, with the app copying PNGs there on export.
2. **Hand-made briefs have no `segment_code`.** All 6 approved briefs were made by hand, so no audience joins them [ran]. Briefs created from the catalog carry the code. Either require a catalog segment on every brief, or let a reviewer pick one.
3. **CustomerLake input format** is unconfirmed, and the `{{first_name}}` form is an assumption.
4. **Variant labels differ.** The seeded results CSV uses `A`/`B`, and the form uses `V1`/`TEXT`. Rows with a `content_key` join exactly, so this only affects older rows grouped by `variant`.
5. **Callers still on `activation_messages`.** `app/routes_platform.py` (`READ_TABLES`) and `tests/test_platform.py` still name the old view.
