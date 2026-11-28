# Campaign Studio architecture

This page explains how Campaign Studio is built on Databricks, why it is built that way, and what a production rollout for AIS still needs. It is written for the Deloitte engineers who take the POC to production and for the Databricks account team. The domain model and the HTTP API live in [CONTRACT.md](CONTRACT.md). This page does not repeat them.

## Components and Databricks features

| Component | Databricks feature | Where it is defined |
|---|---|---|
| Copywriter | Foundation Model API endpoint `databricks-claude-opus-5-5` (`COPY_MODEL`). The UI offers `databricks-claude-sonnet-5-5` as the fast option. | `app/campaign_core/llm.py`, `copywriter.py`, `prompts.py` |
| Judge | Foundation Model API endpoint `databricks-gemini-3-8-flash` (`JUDGE_MODEL`), a different model family from the copywriter | `app/campaign_core/judge.py` |
| Image model | `databricks-gemini-3-pro-image` (`IMAGE_MODEL`) for quality and `databricks-gemini-3-1-flash-image` (`IMAGE_MODEL_FAST`) for speed | `app/campaign_core/image_gen.py` |
| Vision model | `VISION_MODEL`, which defaults to `databricks-gemini-3-8-flash`. It checks backgrounds for stray text and transcribes text on finished creatives for Brand QA. | `image_gen.py`, `creative_qa.py` |
| App | Databricks Apps. FastAPI (`app/app.py`) serves the REST API, the static vanilla-JS UI (`app/static/`) and the MCP endpoint at `/mcp`. It runs `uvicorn` with one worker (`app/app.yaml`). | `resources/app.yml` |
| Storage | Unity Catalog schema `${var.catalog}.${var.schema}`, by default `ais_nbo_demo_catalog.campaign_studio`, with the Delta tables `campaign_briefs`, `comm_plans`, `creatives` and `generation_log`, and the volume `assets`. The app writes tables through the SQL Statement Execution API on warehouse `cd0a61e991771eba` and writes files through the Files API. | `jobs/setup_uc.sql`, `scripts/setup_uc.sh`, `app/campaign_core/storage.py` |
| NBO input | Unity Catalog tables `curated.nbo_rankings` and `curated.curated_product_offering` | `app/campaign_core/nbo.py` |
| Batch | Lakeflow Job `ais_campaign_batch_generation` on serverless environment version 3, running `jobs/generate_campaigns.py` | `resources/job.yml` |
| Deploy | Databricks Asset Bundle `ais_campaign_studio` with the app and the job as resources | `databricks.yml`, `resources/*.yml` |
| Tracing | MLflow tracing into experiment `/Shared/ais-campaign-studio-traces` (`var.experiment_id`), which `scripts/setup_traces.py` binds to the Unity Catalog tables `$CATALOG.$SCHEMA.traces_otel_*`. MLflow sends spans to the workspace OTLP endpoint, which writes them to those tables. An experiment without a UC binding stores spans as `traces.json` artifacts uploaded to presigned `*.storage.cloud.databricks.com` URLs, and the Databricks Apps network refuses those connections, so the app's traces arrived without spans. A UC binding can only be set when an experiment is created, so the older `/Shared/ais-campaign-studio` keeps its spanless traces. Viewing UC traces in the MLflow UI needs a SQL warehouse. Each app run and each brief in the batch job is one trace, tagged `brief_id` and `run_id`, with one `LLM` span per `llm.chat_json` call. `llm.ContextPool` carries the trace into worker threads. The app and the job install `mlflow-skinny`, because `mlflow-tracing` 3.18 ignores `MLFLOW_EXPERIMENT_ID` and breaks the serverless job's preinstalled `mlflow-skinny`. Without `mlflow`, calls run untraced and the app logs one warning. | `app/campaign_core/llm.py`, `app/campaign_core/runs.py`, `jobs/generate_campaigns.py`, `scripts/setup_traces.py`, `resources/app.yml` |
| Agent access | MCP server `campaign-studio` with seven tools, mounted on the same app | `app/mcp_server.py`, [CAMPAIGN_AGENT_INTEGRATION.md](CAMPAIGN_AGENT_INTEGRATION.md) |

`app/campaign_core/` is one Python package. The app imports it directly, and the batch job adds `app/` to `sys.path` and imports the same code. A rule fixed in `validator.py` therefore applies to the UI, the job and the MCP tools at the next deploy.

All model calls use the OpenAI-compatible client from `WorkspaceClient().serving_endpoints.get_open_ai_client()`. The app declares each endpoint as an app resource with `CAN_QUERY`, so no tokens are stored in config.

## Data flow from offer to export

```mermaid
flowchart LR
	NBO["NBO tables<br/>curated.nbo_rankings<br/>curated_product_offering"] -->|GET /api/nbo/offers| Offer["Offer tile"]
	Offer -->|POST /api/nbo/draft-brief<br/>COPY_MODEL| Brief["CampaignBrief<br/>status draft"]
	Brief -->|person checks facts<br/>POST /api/briefs| Ready["CampaignBrief<br/>status ready"]
	Ready --> Facts["FactSheet<br/>facts.build_fact_sheet"]
	Facts --> Plan["Comm plan<br/>journey call per channel<br/>validator, repair, judge"]
	Plan --> Scenes["Backgrounds<br/>image model, scene only<br/>vision leak check"]
	Scenes --> Compose["Browser composer<br/>composer.js lays out copy"]
	Compose -->|POST /api/qa/creative| QA["Brand QA<br/>vision OCR + validator"]
	QA --> Export["Launch pack<br/>xlsx, PNG zip,<br/>UC tables and volume"]
	Ready -.->|batch job| Plan
	Agent["Planner agent"] -.->|MCP /mcp| Brief
```

1. **Offer.** `GET /api/nbo/offers` reads the rank-1 offers from `curated.nbo_rankings`, joins `curated_product_offering`, and returns each offer with its ranked customer count and top three micro-segments.
2. **Brief.** `POST /api/nbo/draft-brief` asks the copy model to draft a `CampaignBrief` from the offer row. The brief is saved as `draft`. Drafts from NBO usually lack the USSD code and the end date, and the Facts step blocks until a person fills them in ([UX_FLOW.md](UX_FLOW.md)).
3. **Facts.** `facts.build_fact_sheet` turns the `Offer` into every number, date, USSD code and link the copy may contain, plus canonical Thai and English phrasings. This step is deterministic. The prompts show the fact sheet to the model, and the validator checks copy against the same fact sheet.
4. **Plan.** `pipeline.generate_comm_plan` writes one journey per channel, covering every stage of that channel in one call, while creative copy for each MMS and PNS message runs in parallel. Each message goes through the validator, the repair loop and the batched judge described below. The result is a `CommPlan` with a report per message, per creative and a plan-level `PLAN` report.
5. **Creatives.** `art_direction.scene_prompt` builds a scene prompt from the stage tone and a concept library taken from the Deloitte samples. `image_gen.generate_clean_background` paints a 1040x1040 background with no text. The PNG goes to the volume under `backgrounds/`.
6. **Compose and QA.** `app/static/composer.js` draws the validated copy over the background on a canvas, in Thai, English or bilingual. After each background lands, the UI renders the Thai and the English PNG and uploads each one to `POST /api/qa/creative`. The vision model transcribes the text, and `validator.validate_extracted_creative_text` checks the transcription against the brief.
7. **Export.** The Launch pack step enables export only when no error-severity issue is left. It offers the comm plan as an xlsx in the Deloitte layout (`GET /api/plans/{brief_id}/export.xlsx`), saves rendered PNGs to the volume under `creatives/`, and downloads a zip of PNGs named `{file_stem}_TH.png` and so on.

## Why the image model paints scenes only

The image model paints people, setting, props and brand-colour mood, and leaves negative space for the template. It draws no words, numbers or logos. Image models garble Thai script and prices, and a single wrong digit on a creative is the kind of error Deloitte's samples contain (see [DELOITTE_SAMPLE_QA.md](DELOITTE_SAMPLE_QA.md)). Server-side text rendering was also ruled out, because the Pillow build used here lacks `libraqm` and shapes Thai incorrectly ([CONTRACT.md](CONTRACT.md)). The browser shapes Thai correctly with the bundled Kanit and Noto Sans Thai fonts, so the browser composer draws all text from copy that has already passed the validator.

After each image, the vision model looks for stray characters. On a leak, `generate_clean_background` retries once with a stricter suffix. A failed leak check is recorded in the metadata and does not block the image.

## The no-mistakes layer

Every message and every creative passes through `app/campaign_core/validator.py`, which is plain Python with no model call. An issue with severity `error` sets `passed = false`.

**Deloitte and AIS rules R1 to R13.** R1 to R9 come from the Deloitte comm plans: the exclusivity opener, freebie before upgrade, full offer terms, price-delta framing, a VAT phrase beside every price, next-billing-cycle wording, Buddhist Era dates in Thai, CTA strength by stage with USSD for SMS and MMS, and matching Thai and English versions. R10 to R13 come from AIS reviewer comments in the prepaid workbook: a granted freebie is never sold, a content trial discloses its later charge and the right to cancel, English spelling, and on-image numbers equal to the plan. [CONTRACT.md](CONTRACT.md) has the exact wording.

**Fact checks F1 and F2.** F1 extracts every number-bearing token from the copy (THB, GB, Mbps, minutes, hours, months, dates, USSD codes, links) and fails any token the fact sheet does not allow. F2 fails a message when the Thai and English versions state different facts.

**Freshness rule P.** When a brief is regenerated, `prompts.prior_lines` collects the previous plan's headers, opening sentences and creative headlines. Any message that repeats one of them gets a P error and goes back through repair. At plan level, `validator.validate_plan` also flags two messages with the same opening and two creatives with the same headline.

**Repair loop.** `pipeline._write_channel` sends the failing stages back to the model with the exact error messages, up to `max_repairs = 2` extra calls per channel. A repair call resends only the stages that failed or are missing, so a plan with one bad message pays for one stage, not the whole journey. Creative copy has the same loop per variant, and `_dedupe_headlines` rewrites creatives whose headline repeats another one.

**Batched judge.** `judge.judge_messages` scores every message of the plan in one call to the judge model. The judge is advisory. A score below 6.0 adds a `J` warning, and a judge outage adds an info note, but neither changes `passed`. Messages scoring below the quality bar of 9.0 get up to two polish rounds, each one call per channel plus one judge call. A polished message replaces the draft only if it passes the validator and the judge scores it higher, or if the draft had failed.

**Brand QA on rendered PNGs.** The validator checks the copy before rendering, and Brand QA checks the pixels after. `creative_qa.qa_creative` sends the rendered PNG to the vision model, which transcribes it, and the validator then applies R7, R11, R12, R13 and the VAT check to the transcription. On the 32 Deloitte sample creatives this found 44 errors across 28 images, in 36.9 s at 4-way concurrency ([DELOITTE_SAMPLE_QA.md](DELOITTE_SAMPLE_QA.md)).

## Token and cost efficiency

The pipeline makes one journey call per channel and one judge call per plan, instead of a call per message. Each number below names its source.

- The Segment 3 plan in `app/static/fixtures/run_history.json` took 18 calls, 103,590 prompt tokens and 22,937 completion tokens, in 70.9 s on `databricks-claude-opus-5-5`.
- When the batched pipeline replaced the per-message pipeline, the measured change on Segment 3 was 73% fewer calls and 62% fewer tokens. Segment 1 dropped 76% in calls and 67% in tokens. Source is `.audit/ais-campaign.tsv`, row 2026-11-19T19:29:39Z.
- `LLM_EFFORT` defaults to `low` and is sent to Claude endpoints as `output_config.effort`. Claude endpoints bill hidden thinking as completion tokens. The comment in `llm.py` records that `low` cut one journey call from 26 s and 3,004 tokens to 9 s and 1,075 tokens.
- `_system_content` in `llm.py` marks the system prompt with `cache_control` on Claude endpoints. The journey calls, repairs and polish calls of one plan share a byte-identical system prompt, so later calls read it from the prompt cache. `UsageTally` logs cache reads and writes per plan in the app log. The repo has no measured cache hit rate yet.
- `LLM_MAX_CONCURRENCY` (default 16) caps parallel model calls per process. `max_tokens` starts at 16,000 and is raised once to 32,000 only when a reply is cut off.
- An image takes about 17 s ([CONTRACT.md](CONTRACT.md)). `fast_images=true` on the job switches to the flash image model.

## Scale for hundreds of campaigns and weekly re-runs

AIS runs hundreds of campaigns a year, and some re-run weekly. The batch job handles the volume, and the UI handles review.

**Batch job.** `ais_campaign_batch_generation` picks every brief with status `ready`, or the ids in `brief_id`. Briefs run one after another, and each brief paints its backgrounds on 4 threads. `max_concurrent_runs: 1` stops two runs from writing the same brief. Each brief logs a `generation_log` row with its status (`done`, `partial` or `error`), message and creative counts, image errors, model and token usage. The job fails at the end if any brief failed or is partial, so a scheduled run shows up red.

**Idempotency.** A brief flips to `generated` only after its plan and all its backgrounds are saved. A crash or an image error leaves it `ready`, and the next run redoes it. A rerun over `generated` briefs does nothing unless `force=true`. Table writes use `MERGE` keyed on `brief_id`, `message_id` or `creative_id`, and saving a plan replaces that brief's rows. `jobs/setup_uc.sql` uses `IF NOT EXISTS`, `scripts/grant_app_sp.sh` uses `GRANT`, and `scripts/upload_samples.sh` overwrites the same paths, so every setup step can be rerun.

**Weekly re-runs.** The job passes the previous plan as `prior_plan`, and rule P rejects any header, opening sentence or creative headline the previous run used. A weekly schedule on the job with `force=true` produces a fresh plan for the same offer. The UI offers "Re-run this week" on generated campaigns for the same purpose.

## Governance

**App service principal.** The app runs as its own service principal. `resources/app.yml` grants it `CAN_QUERY` on the five model endpoints, `CAN_USE` on the warehouse, `WRITE_VOLUME` on the assets volume `CAN_EDIT` on the trace experiment, and `MODIFY` (which includes `SELECT`) on the four `traces_otel_*` tables. `scripts/grant_app_sp.sh` adds the Unity Catalog grants: `USE CATALOG` on `$CATALOG`, `USE SCHEMA, SELECT, MODIFY` on `$SCHEMA`, `READ VOLUME, WRITE VOLUME` on the assets volume, and `SELECT` on the three `curated` tables it reads. MCP tools act as the app service principal, not as the caller. Callers need CAN USE on the app.

**Human approval of agent drafts.** A brief created by `draft_brief`, from the UI or over MCP, is saved as `draft`. `generate_comm_plan` refuses a draft brief, and no MCP tool can change a brief's status. A person sets the brief to `ready` in the UI after checking the facts. Only `ready` briefs enter the batch job. Export stays locked while any error-severity issue is open.

**Job identity.** `resources/job.yml` sets `run_as` to `${workspace.current_user.userName}`, so in dev the job runs as the user who deployed the bundle. A production target should override `run_as` with a service principal that holds the same grants as the app.

## What production needs next

This list is for the Deloitte team. Each item names what exists today.

1. **The official AIS logo.** The composer draws a placeholder "AIS 5G" wordmark. Drop the logo into `app/static/brand/` and set `"logo"` in `brand.json`, as `app/static/brand/README.txt` describes.
2. **Per-channel USSD.** `Offer.ussd` is one string, and R8 requires it in every SMS and MMS CTA. If AIS uses different codes per channel or per segment, the model and R8 need a per-channel field.
3. **Send integration.** Campaign Studio never sends. Publish a Unity Catalog view of the approved messages with merge tags and join keys (`brief_id`, `message_id`, audience variant, language) for the CEP or CustomerLake to read. [CUSTOMERLAKE_CAMPAIGN_AGENT_FIT.md](CUSTOMERLAKE_CAMPAIGN_AGENT_FIT.md) section 4.3 has the proposed shape.
4. **An offer catalogue as the source of truth.** Today an LLM drafts the brief from `curated_product_offering`, and a person fills the USSD code and end date. Production needs a governed table with every `Offer` field (prices, VAT mode, data tiers, voice, freebies, USSD, end date), so no fact passes through a model before it reaches the validator.
5. **An eval set.** `data/golden_messages.json` holds the Deloitte-approved copy for the three seed campaigns. Grow it with approved AIS campaigns and run it on every prompt or model change, with pass rate, judge score and token count as the gate.
6. **Monitoring.** Alert on `generation_log` rows with status `error` or `partial`.
7. **Cost guardrails.** The only limits today are the repair and polish caps, `max_tokens` and the concurrency cap. Add a per-plan token budget checked against `UsageTally`, rate limits on the serving endpoints, and a dashboard over the `usage` field in `generation_log`.
8. **Per-target catalog.** The scripts read `CATALOG` and `SCHEMA` from the environment and the job reads `var.catalog` and `var.schema`, but `app/app.yaml` still sets `CATALOG` and `SCHEMA` as literals. A second target needs those two values changed to match its variables.

## Known limits

- The composer runs only in the browser. The batch job and the MCP tools produce backgrounds and validated copy, not finished PNGs. Rendered creatives and their Brand QA exist only after someone opens the Creatives step.
- The app runs one `uvicorn` worker and keeps in-flight runs in memory. A restart loses runs in progress. Finished runs survive in `generation_log`.
- The judge is advisory, and a judge outage does not stop a plan. A failed leak check does not stop an image.
- R12 checks English only, with a list of known misspellings and one-edit near-misses of telco words. Thai spelling is not checked.
- When one background fails, the brief stays `ready` and the next job run regenerates the whole plan, copy included.
- AI Playground lists only apps whose name starts with `mcp-`, so it does not show `ais-campaign-studio` ([CAMPAIGN_AGENT_INTEGRATION.md](CAMPAIGN_AGENT_INTEGRATION.md)).

## Related docs

- [CONTRACT.md](CONTRACT.md) is the domain model, the HTTP API and the rule definitions.
- [UX_FLOW.md](UX_FLOW.md) is the six-step UI specification.
- [CUSTOMERLAKE_CAMPAIGN_AGENT_FIT.md](CUSTOMERLAKE_CAMPAIGN_AGENT_FIT.md) compares Campaign Studio with CustomerLake Campaign Agents and the CMM demo agent.
- [CAMPAIGN_AGENT_INTEGRATION.md](CAMPAIGN_AGENT_INTEGRATION.md) documents the MCP endpoint and client code.
- [DELOITTE_SAMPLE_QA.md](DELOITTE_SAMPLE_QA.md) lists the Brand QA findings on the 32 Deloitte samples.

## Starting a campaign

A campaign starts from an NBO offer tile (top 50 from `curated.nbo_rankings`) or from any free-form or structured description typed or pasted into the Offer step. `POST /api/briefs/draft-from-text` asks the copy model to extract a `CampaignBrief` using only facts in the text; anything missing stays blank or 0, is listed in `brand_notes`, and the Facts step blocks composing until a person fills it in. Both paths save the brief with status `draft`.

Rule R14 (on-image copy) flags a price or phrase that appears in two creative fields; a repeated price with its VAT phrase is an error.

## Open issues found in testing (20 Nov 2026)

- Fixed and deployed 20 Nov 2026 (retry on Delta conflict, single-MERGE rendered path). Before the fix: concurrent render saves can fail. Four parallel `POST /api/creatives/{id}/render` calls hit `DELTA_CONCURRENT_APPEND.ROW_LEVEL_CHANGES` on `campaign_studio.creatives`, because each call runs its own MERGE from `store.set_rendered_path` with no retry. The Launch pack saves one file at a time, so one browser session is safe; two sessions or a parallel API client are not. Fix: retry on Delta conflict in the store, or batch rendered paths into one MERGE per plan.
- The regenerate route saves a rewrite before any score comparison, so an automated caller can replace a message with a lower judge score. Callers that compare scores must compare first and save second.
- Fixed and deployed 20 Nov 2026: generating over an existing plan needs `replace: true` (409 otherwise) and snapshots the old plan to plan history; Delta write conflicts are retried; `/api/health` reports trace export health.
