# AIS Campaign Studio

Campaign Studio turns an offer for an AIS (Thailand) customer segment into a communication plan for every journey stage, on SMS, MMS and PNS, in Thai and English. It paints 1040x1040 creative backgrounds and composes the validated copy over them. A deterministic validator checks every price, GB, speed, minute, date, USSD code and VAT phrase against the offer before anything can be exported.

A signed-in person approves each template version. A weekly re-run whose copy differs from the approved version only in the fact slots (price, USSD code, end date) arrives with that approval pre-filled. With `AUTO_RELEASE` off, the default, a person still releases every run.

To deploy it into your own workspace, follow [RUNBOOK.md](RUNBOOK.md). One target file and one command (`scripts/bootstrap.sh <profile> <target>`) set up everything below.

## Components

| Component | What it does | Defined in |
|---|---|---|
| Campaign Studio app | FastAPI backend and a JavaScript UI. Serves the campaign flow, Brand QA, the Platform page and an MCP server at `/mcp`. | `app/`, `resources/app.yml` |
| Lakebase Postgres | System of record for briefs, plans, creatives, templates, versions, runs and approvals, with row-version checks. Also holds a synced copy of the gold offer table. | `app/campaign_core/migrations.py`, `scripts/setup_lakebase.py` |
| Offer catalog pipeline | Lakeflow pipeline. Reads xlsx or csv catalog drops and campaign results from the assets volume into bronze, silver and gold tables with data quality expectations. | `pipelines/transformations/`, `resources/pipeline.yml` |
| `campaign_run` job | Serverless job with five tasks: generate, paint, render (composer.js in headless Chromium), qa and publish. The app starts one run per campaign. Each task skips work already done, so retries converge. | `jobs/campaign_run.py`, `renderer/`, `resources/campaign_run_job.yml` |
| Batch job | Generates plans and backgrounds for every brief with status `ready`. | `jobs/generate_campaigns.py`, `resources/job.yml` |
| Change Data Feed to UC | Streams the Lakebase tables into `lb_<table>_history` Delta tables. The `prod_sync` pipeline publishes one `<table>_current` view per table. | `scripts/setup_lakebase_cdf.py`, `pipelines/prod_sync/` |
| Activation views | `content_activation` and `audience_content` in Unity Catalog, one row per approved message, creative and language, for Braze or CustomerLake. | `scripts/setup_activation.sql`, `docs/ACTIVATION_CONTRACT.md` |
| Campaign Agent app | Plans campaigns from five UC analytics functions and builds them in Campaign Studio over MCP. It cannot approve. | `agents/campaign_agent/`, `resources/campaign_agent.yml` |
| Genie space | Answers questions about offers, plans and results on the Ask page. Optional. | `scripts/setup_genie.py` |
| MLflow tracing | Every model call is a span in a trace experiment bound to UC tables `traces_otel_*`. | `scripts/setup_traces.py` |

The models are Foundation Model API endpoints: `databricks-claude-opus-5-5` writes copy, `databricks-claude-sonnet-5-5` handles fast copy and the agent, `databricks-gemini-3-8-flash` judges copy and checks rendered creatives, and `databricks-gemini-3-pro-image` with `databricks-gemini-3-1-flash-image` paint backgrounds. A target can substitute any of them. [docs/MODEL_SELECTION.md](docs/MODEL_SELECTION.md) has the bakeoff behind the choice.

## Repository layout

```
databricks.yml            bundle variables, with a description for each
targets/                  one file per deployment: dev.yml (production copy), runbook.yml, TEMPLATE.yml.example
resources/                apps, jobs and pipelines; every workspace value is a ${var.*} or a resource reference
app/                      Campaign Studio: app.py, routes_*.py, campaign_core/, static/ (UI)
agents/campaign_agent/    Campaign Agent app
jobs/                     campaign_run.py, generate_campaigns.py, setup_uc.sql
pipelines/                offer catalog SQL and the prod_sync pipeline
renderer/                 server-side creative renderer (Playwright, Chromium)
data/                     synthetic offer catalog, campaign results, seed briefs, golden messages, guardrails
scripts/                  bootstrap.sh, teardown.sh, health_check.py and the setup steps they call
tests/                    pytest suite and node UI tests
docs/                     design, contracts and decision records
```

`scripts/` also holds one-off maintenance scripts written against the original demo app (`rewrite_live_messages.py`, `fix_live_creatives.py`, `raise_low_scores.py` and others). They hardcode that app's URL. Bootstrap does not use them.

## Deployments

| Target | Workspace | Apps | UC schema | Lakebase project |
|---|---|---|---|---|
| `dev` | `fevm-nbo` | `ais-campaign-studio-prod`, `ais-campaign-agent-prod` | `ais_nbo_demo_catalog.campaign_studio_prod` | `ais-campaign-studio-db` |
| `runbook` | `fevm-nbo` | `ais-cs-runbook`, `ais-cs-agent-runbook` | `ais_nbo_demo_catalog.campaign_studio_runbook` | `ais-cs-runbook-db` |

`dev` is the production copy. It keeps the target name `dev` because its bundle state lives under that name.

## Run locally

`STORAGE=local` replaces Lakebase, the Delta tables and the volume with local files. Model calls still go to the workspace endpoints through your CLI profile.

```bash
scripts/sync_seed.sh
cd app && DATABRICKS_CONFIG_PROFILE=<profile> STORAGE=local STORAGE_DIR=/tmp/cs_local uv run uvicorn app:app --port 8000
```

Open http://localhost:8000, or http://localhost:8000/?mock=1 to drive the UI from fixtures with no backend calls.

## Test

```bash
scripts/sync_seed.sh      # the suite reads app/data/
uv run pytest -q
node --test tests/ui/index.js
```

The default suite uses local storage and scripted model endpoints. Tests that call real endpoints are skipped unless `LIVE=1` is set.

## Docs

- [RUNBOOK.md](RUNBOOK.md): deploy, verify, a first campaign, troubleshooting and teardown.
- [docs/PRODUCTION_ARCHITECTURE.md](docs/PRODUCTION_ARCHITECTURE.md): Lakebase as system of record, version approval and its inheritance rule, the job design.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, data flow, the validation layer, cost and scale.
- [docs/CONTRACT.md](docs/CONTRACT.md) and [docs/CONTRACT_V2.md](docs/CONTRACT_V2.md): domain model, HTTP API and the copy rules R1 to R13.
- [docs/DATA_PLATFORM.md](docs/DATA_PLATFORM.md): the offer catalog pipeline and its quality checks.
- [docs/ACTIVATION_CONTRACT.md](docs/ACTIVATION_CONTRACT.md): the content contract for downstream activation tools.
- [docs/CAMPAIGN_AGENT_INTEGRATION.md](docs/CAMPAIGN_AGENT_INTEGRATION.md): the MCP tools and how the Campaign Agent calls them.
- [docs/UX_FLOW.md](docs/UX_FLOW.md): the campaign flow, step by step.

The docs record work done in workspace `fevm-nbo`. Names in them, such as `ais_nbo_demo_catalog.campaign_studio`, are that workspace's values. A new deployment's values come from its target file.
