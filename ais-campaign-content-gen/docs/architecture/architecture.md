# AIS Campaign Studio architecture (as built)

![Architecture](architecture.png)

Source: `docs/ARCHITECTURE.md`, `docs/CAMPAIGN_AGENT_INTEGRATION.md`, `databricks.yml`, `resources/app.yml`, `resources/job.yml`, `app/app.py`, `app/campaign_core/`. Nothing here was built or deployed for this diagram.

| Component | As built |
|---|---|
| Databricks App `ais-campaign-studio` | FastAPI (`app/app.py`) with one uvicorn worker. Serves the REST API, the static UI, and the MCP server at `/mcp`. The "Describe the campaign" draft posts to `POST /api/briefs/draft-from-text`; the NBO offer draft comes from `campaign_core/nbo.py`. |
| MCP server `/mcp` | Streamable HTTP, stateless, 7 tools in `app/mcp_server.py`. Each tool calls the FastAPI handler behind its REST route, so agent runs and UI runs share one run registry and store. OAuth bearer only. |
| Foundation Model API | `databricks-claude-opus-5-5` (copy), `databricks-claude-sonnet-5-5` (fast copy), `databricks-gemini-3-8-flash` (judge and vision QA), `databricks-gemini-3-pro-image` and `databricks-gemini-3-1-flash-image` (scenes). All five are app resources in `resources/app.yml`. |
| Unity Catalog | `ais_nbo_demo_catalog.campaign_studio`: Delta tables `campaign_briefs`, `comm_plans`, `creatives`, `generation_log`, `traces_otel_*`, and volume `assets`. NBO inputs read from `curated.nbo_rankings`, `curated_product_offering`, `segment_analytics`. |
| SQL warehouse | `cd0a61e991771eba`. The app reads and writes tables through the SQL Statement Execution API; files go to the volume through the Files API. |
| Lakeflow Job | `ais_campaign_batch_generation`, serverless environment v3, runs `jobs/generate_campaigns.py` with the same `campaign_core` code. |
| MLflow | Experiment `/Shared/ais-campaign-studio-traces`, bound at creation to UC tables `traces_otel_*` (`scripts/setup_traces.py`). Spans go to the workspace OTLP endpoint. An unbound experiment uploads `traces.json` to presigned storage URLs that the Apps network blocks, which is why the binding exists. |
| Declarative Automation Bundle | `ais_campaign_studio` declares the app and the job. Variables: `catalog`, `schema`, `warehouse_id`, `experiment_id`. |

## Request flow

1. A marketer in the UI, or a planner agent over `/mcp`, creates or drafts a brief.
2. `pipeline.py` runs the copywriter on Opus (or Sonnet for fast), checks output with `validator.py`, `facts.py`, `thai.py`, then scores it with the Gemini Flash judge.
3. `art_direction.py` and `image_gen.py` produce scenes on the Gemini image endpoints; `creative_qa.py` uses Gemini Flash vision to check backgrounds and transcribe text on finished creatives.
4. `storage.py` writes rows to the `campaign_studio` tables via the warehouse and images to the `assets` volume. MLflow spans land in `traces_otel_*`.
5. The batch job runs the same pipeline as a batch.
