# Campaign Studio production architecture

Target for hundreds of NBO-driven campaigns a year, some weekly, in Thai, English, or both. Labels: [read] from code or docs, [ran] checked on profile `fevm-nbo`, [assumed] not verified.

## What breaks at scale today

- `DeltaStore` (`app/campaign_core/storage.py`) saves briefs, plans, and creatives with one `MERGE INTO` per save through the SQL warehouse and retries `DELTA_CONCURRENT_*` errors. Concurrent saves conflicted [read]. Lakebase holds only review metadata [read].
- `RunRegistry` (`app/campaign_core/runs.py`) runs work in a 4-thread pool inside the app. A restart loses queued and running work [read].
- Approval is per brief (offer x segment). `segment_code` exists only on catalog briefs, so `content_activation` and `audience_content` find no customers for the rest [read].
- Final PNGs render only in the browser [read].

## Domain model

| Object | Key | Holds |
|---|---|---|
| Offer | `offer_code`, `fact_hash` | Facts (price, USSD, end date). Synced from UC. |
| Campaign template | `template_id` | Journey stages, channels, tone, brand notes. |
| Template version | `template_id`, `version` | Frozen copy and creative layouts with fact slots (`{price}`, `{ussd}`, `{end_date}`), `languages`, `body_hash` of all non-slot text and layout. |
| Segment binding | `binding_id` | Template, `segment_code` (NOT NULL), language mode, schedule (once or weekly). |
| Run | `run_key` | One generation for a binding, a template version, and an offer fact snapshot. |
| Creative | `run_key`, `message_id`, `slot`, `language` | Filled copy, PNG path, `content_hash`, Brand QA verdict. |
| Approval | `template_id`, `version` | Human actor, time, approved languages, note. |

Approval attaches to the template version, which is immutable once it leaves `draft`. Any edit creates the next version.

Template version states:

- `draft` to `in_review` (author submits).
- `in_review` to `approved` or back to `draft` (human only).
- `approved` to `retired` (a newer version is approved, or the offer family ends).

Run states:

- `queued`, `generating`, `rendering`, `checking`, then `released`, `held`, or `failed`.
- Only a human moves `held` to `released`. `failed` re-queues with the same `run_key`.

### The inheritance rule

A run is released without a person only if every condition holds:

1. Its template version is `approved`.
2. Every message and creative has the same `body_hash` as the approved version. Only slot values differ.
3. Every slot value passes the coded checks in `validator.py`: price and VAT format, USSD for SMS and MMS, end date after send date, channel length limits, Thai script rules.
4. Brand QA read-back returns `checked` with zero errors for every PNG and language.
5. The binding's language mode is in the version's approved `languages`, and its `segment_code` has at least one member in the audience table.

These cases always need a human: the first version of a template, any non-slot change (text, layout, image, tone), a new language mode, a new slot, a price that flips from increase to discount, and any failed check (an override is a human release with a reason).

No agent may approve, and Postgres grants enforce it. Only the role the app uses for requests with a Databricks Apps user identity can INSERT into `approvals` or EXECUTE `release_run()`. The job and agent roles cannot, so an agent attempt fails with a permission error [assumed]. Today `app/mcp_server.py` states the same rule in code [read].

## Storage

Lakebase Postgres is the system of record for everything the app edits: templates, versions, bindings, runs, run events, creatives, approvals, comments, guardrails, and style kits. Each edit is one row transaction with `UPDATE ... WHERE row_version = :v` to reject stale saves, so edits to different messages never conflict. Offers keep flowing UC to Lakebase through the existing synced table `offers.gold_campaign_offers` [read].

Options for the path from Lakebase to UC (Genie, activation, reporting):

| Option | Fit |
|---|---|
| Lakebase Change Data Feed ([docs](https://docs.databricks.com/aws/en/oltp/projects/lakehouse-sync)) | Append-only `lb_<table>_history` Delta tables, flushed about every 15 seconds. Public Preview. Needs `REPLICA IDENTITY FULL`, CAN MANAGE on the project, CREATE TABLE in the target schema, and a catalog without default storage. Schema changes re-snapshot. |
| Register Lakebase as a UC catalog ([docs](https://docs.databricks.com/aws/en/oltp/projects/register-uc)) | Needs CREATE CATALOG on the metastore. Read-only, serverless compute only. |
| Scheduled Lakeflow job snapshot | Serverless job copies Postgres to Delta every 15 minutes. One writer. |

Decision: Change Data Feed into `ais_nbo_demo_catalog.campaign_studio_lb`. A serverless Lakeflow pipeline builds commented current-state materialized views (latest `_pg_lsn` per key) for Genie. `content_activation` and `audience_content` read those views and join `segment_code` directly.

On `fevm-nbo` [ran], project `ais-campaign-studio-db` runs Postgres 17 and the user owns it. `ais_nbo_demo_catalog` has an external S3 root. The user has ALL PRIVILEGES on the catalog and no CREATE CATALOG, which rules out registration. `list-cdf-configs` returns an empty list. Preview enablement was not tested.

Fallback: the scheduled snapshot job, if AIS cannot enable the preview in production. It writes the same table names, so the views do not change.

## Execution

The app is the control plane. Generation, rendering, and Brand QA run as one serverless Lakeflow job, `campaign_run`, with tasks `generate`, `render`, `brand_qa`, and `release`, and one parameter, `run_key`.

`run_key = sha256(binding_id, template_version, fact_hash, scheduled_for)`. To start a run:

1. The app inserts the `runs` row with `ON CONFLICT (run_key) DO NOTHING` and reads the row back.
2. If the row has no `job_run_id`, the app calls `jobs.run_now` with `idempotency_token` set to the first 64 characters of `run_key` (`databricks jobs run-now --idempotency-token` exists [ran], 64-character limit [assumed]) and stores the id.

Each task reads current state and does only missing work. Creatives are unique on (`run_key`, `message_id`, `slot`, `language`). PNGs are written to a temporary path and renamed to a `content_hash` path, so a retry finds them done. Tasks append `run_events`, which the app streams to the browser as server-sent events.

A cron job, `campaign_scheduler`, inserts runs for due weekly bindings. A double trigger computes the same `run_key`. Fan-out uses `for_each_task` and job queueing [assumed].

The `render` task calls one function, `render(spec) -> png`, filled by the renderer chosen on branch `prod-renderer`. The browser renderer stays for preview.

## Migration plan

The prod app stays usable after each phase.

1. **Lakebase store.** Copy `campaign_briefs`, `comm_plans`, and `creatives` from Delta with one script, swap `get_store()` to a Lakebase store with the same interface, and freeze the Delta tables. Exit: row counts match, 20 concurrent saves to one brief lose nothing, `scripts/ui_walk_v2.mjs` passes.
2. **UC path.** Enable CDF, build current-state views, repoint `content_activation` and `audience_content`. Exit: same rows as before for approved briefs, and an edit reaches UC within 1 minute.
3. **Bindings and required segments.** Convert each brief into a template, version 1, and a binding. A brief with no `segment_code` becomes a binding in `needs_segment`. Exit: every approved binding returns more than 0 customers from `audience_content` against `audience_segment_members`.
4. **Jobs.** Route generate, render, and QA through `campaign_run` and delete the thread pool in `runs.py`. Exit: a run survives an app restart, and a double submit makes one job run.
5. **Version approval.** Move approval to versions, add the release rule, `campaign_scheduler`, and the grants. Exit: a new-price re-run releases, an edited headline is held, and a job-role insert into `approvals` fails.
6. **Server renderer.** Plug in the bakeoff winner. Exit: its parity check passes for every template.

## Risks and open questions for the Deloitte session

- CDF is Public Preview. Will AIS enable previews in production, and is Lakebase available in their region [assumed unknown]?
- Who holds CREATE CATALOG at AIS? Registration gives Genie live reads with no copy.
- Thai copy may change words around a slot (classifiers, date forms), so some slots may need per-value variants.
- Is an LLM read-back enough Brand QA for unattended release under AIS legal and NBTC rules? Does approval expire?
- Weekly runs across segments and languages need a sizing run against model endpoint rate limits.
- Which audience source is authoritative for `segment_code`: CustomerLake or NBO output?
- Which service principals do the app and the jobs run as in production? `resources/job.yml` runs as the deploying user today [read].
