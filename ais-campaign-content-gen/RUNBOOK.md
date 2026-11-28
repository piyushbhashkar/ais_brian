# Deploy Campaign Studio

This guide deploys Campaign Studio, the Campaign Agent and an optional Genie space into your Databricks workspace, then walks through a first campaign. You write one target file and run one command. Every step is idempotent. If a step fails, fix the cause and run the same command again.

## 1. Check the prerequisites

On your machine:

- Databricks CLI 1.27.0 or later. Check with `databricks --version`.
- `jq`, `uv` and `python3`. `uv` installs the Python dependencies from `pyproject.toml` on first use.
- A CLI profile that signs in with OAuth. Databricks Apps do not accept personal access tokens.

  ```bash
  databricks auth login --host https://<workspace-host> --profile <profile>
  ```

In the workspace:

- Unity Catalog, and an existing catalog where you hold `USE CATALOG` and `CREATE SCHEMA`. Bootstrap does not create catalogs. It creates three schemas inside the catalog you name.
- A SQL warehouse you can use (`CAN USE`), serverless or pro.
- Serverless compute for jobs and pipelines.
- Databricks Apps, with permission to create apps.
- Lakebase, with permission to create a project. `databricks postgres list-projects -p <profile>` must succeed.
- Permission to create an MLflow experiment under `/Shared`.
- Genie (optional). Without it, add `--no-genie` to the bootstrap command.
- These model serving endpoints in state `READY`:

| Variable | Default endpoint | Used for |
|---|---|---|
| `copy_model` | `databricks-claude-opus-5-5` | Writing campaign copy |
| `copy_model_fast` | `databricks-claude-sonnet-5-5` | Fast copy and art direction |
| `judge_model` | `databricks-gemini-3-8-flash` | Scoring copy and reading rendered creatives |
| `image_model` | `databricks-gemini-3-pro-image` | Painting backgrounds |
| `image_model_fast` | `databricks-gemini-3-1-flash-image` | Fast backgrounds |
| `agent_model` | `databricks-claude-sonnet-5-5` | Campaign Agent planning |

If your workspace names an endpoint differently, find it with `databricks serving-endpoints list -p <profile>` and set the variable in your target file. The judge endpoint must accept images, and both image endpoints must return images.

## 2. Write your target file

```bash
cp targets/TEMPLATE.yml.example targets/<target>.yml
```

Edit the file. Set the target key, the host and the six required values:

| Value | Example | Notes |
|---|---|---|
| Target key | `poc` | Replace `mytarget`. It names the bundle state and the resource suffix. |
| `workspace.host` | `https://<workspace-host>` | Must match your profile's host. |
| `catalog` | `main` | Must already exist. |
| `schema` | `campaign_studio` | Bootstrap creates it. |
| `warehouse_id` | `abcd1234ef567890` | From `databricks warehouses list -p <profile>`. |
| `app_name`, `agent_app_name` | `campaign-studio`, `campaign-agent` | Unique in the workspace, 30 characters at most. |
| `lakebase_project` | `campaign-studio-db` | Bootstrap creates it if it does not exist. |

All other values derive from these. Each one has a description in `databricks.yml` if you need to override it.

Bootstrap writes two values it creates, `experiment_id` and `genie_space_id`, to `.databricks/bundle/<target>/variable-overrides.json`. The CLI reads that file on every `bundle` command for the target. Keep it until you tear the deployment down.

## 3. Run the bootstrap

Run the dry run first. It makes no changes. It runs read-only checks and prints every command with its resolved values.

```bash
scripts/bootstrap.sh --dry-run <profile> <target>
```

Every prerequisite line must read `PASS` or `INFO`. Then deploy:

```bash
scripts/bootstrap.sh <profile> <target>
```

The bootstrap prints the app URLs and ends with a health check.

## 4. What the bootstrap does

| Step | Action |
|---|---|
| Prerequisites | Checks the CLI, OAuth, `bundle validate --strict`, the catalog and schema privileges, the warehouse, the six endpoints, Lakebase, Apps, Genie and the agent functions. Stops before any change if a check fails. |
| 1. Unity Catalog | Creates the schema, the `assets` volume and its folders, and the app tables. |
| 2. Seed data | Copies `data/*.json` into `app/data/` for the app bundle. Uploads the synthetic offer catalog and campaign results to the volume. |
| 3. Tracing | Creates the MLflow experiment `/Shared/<app_name>-traces`, bound to Unity Catalog trace tables, and records its id. |
| 4. Lakebase | Creates the project, the Postgres schema and its tables, and seeds the guardrails. |
| 5. Deploy | Deploys the Studio app, both jobs and both pipelines. |
| 6. Offer pipeline | Runs the first pipeline update, which builds the bronze, silver and gold offer tables. |
| 7. Governance | Applies tags, column comments and grants. If a workspace tag policy rejects a tag, it prints `WARN tag rejected` and continues. |
| 8. Lakebase grants | Grants the app's service principal access to Postgres and creates the synced offers table. |
| 9. Change Data Feed | Sets `REPLICA IDENTITY FULL` on the synced tables, creates the Change Data Feed into Unity Catalog, and waits until every table streams. Runs the `prod_sync` pipeline to build the `<table>_current` views, then creates the activation views `content_activation` and `audience_content` over them. |
| 10. Agent functions | Creates the five Unity Catalog functions the Campaign Agent calls, if they do not exist. |
| 11. Genie | Creates or updates the Genie space, grants the app `CAN RUN`, and records the space id. |
| 12. Full deploy | Deploys the Campaign Agent and passes the Genie space id to the Studio app. |
| 13. Agent grants | Grants the agent `CAN USE` on the Studio app and read access to the schemas it queries. |
| 14. Start apps | Starts both apps. |
| 15. Health check | Checks every component and exits non-zero on any `FAIL`. |

Some steps run before deploy because the apps declare those objects as resources. Tracing and the Lakebase project are in that group. The agent deploys last because its functions read tables the pipeline builds. `REPLICA IDENTITY FULL` comes before the Change Data Feed because the feed inspects each table once, when it first sees it.

## 5. Verify the deployment

The health check prints one line per component and a summary:

```
PASS     app <app_name>           app RUNNING, compute ACTIVE
PASS     app <agent_app_name>     app RUNNING, compute ACTIVE
PASS     /api/health              storage lakebase, ...
PASS     platform pipeline        Completed · ...
PASS     platform unity_catalog   ...
PASS     platform models          5 of 5 endpoints ready
PASS     platform lakebase        Connected ...
PASS     platform genie           Answers the Ask page
PASS     platform tracing         ...
SKIPPED  platform job             Deployed, never run
PASS     platform app             Running · compute active
PASS     agent /                  HTTP 200
```

`platform genie` reads `SKIPPED` when you deploy with `--no-genie`. The synthetic catalog includes rows that fail data quality checks on purpose, so the pipeline line reports some failed expectations. Run the check again at any time:

```bash
uv run python scripts/health_check.py --profile <profile> --app <app_name> --agent-app <agent_app_name> [--expect-genie]
```

Open the Studio app URL and check these pages:

| Page | Expected |
|---|---|
| Campaigns (`#/`) | Three sample campaigns, each **Ready to compose**. |
| Offers (`#/offers`) | Ranked offers if `nbo_schema` holds NBO tables. Otherwise a message that the NBO tables are absent. |
| Platform (`#/platform`) | One card per component, none red, each with a link to the workspace object. |
| Ask (Genie) (`#/ask`) | A suggested question returns an answer, its SQL and rows. |
| Runs (`#/runs`) | Empty until you generate a campaign. |

In SQL, `<catalog>.<schema>.gold_campaign_offers` holds 1,500 offer and segment rows. The synced table `<catalog>.<offers_schema>.gold_campaign_offers` in Lakebase holds the same rows.

## 6. Run a first campaign

This walkthrough calls the model endpoints and runs the `campaign_run` job once. Use a new campaign so the sample campaigns stay unchanged.

1. **Import the catalog.** On Campaigns, click **Import catalog** and pick `data/catalog/ais_offer_catalog_2026W48.xlsx`. The app stores the file in the volume and starts an offer pipeline update. Runs shows the import until the update finishes.
2. **Create a campaign.** In the import preview, select one offer and segment row, tick **The catalog facts are confirmed**, and click **Create 1 campaign**. The campaign appears as **Ready to compose**. Open it.
3. **Check the facts.** On Facts, compare every price, data allowance, USSD code and date with the catalog row. The primary button reads **Fix N facts first** until no fact is missing.
4. **Generate.** Click **Lock facts and compose**. The app starts the `campaign_run` job, which writes the copy, paints scenes, renders the creatives, runs Brand QA and moves the campaign to **In review**. The page shows each phase and ends with **Plan ready**.
5. **Read the plan.** Compose and Journey show every message with its check results and judge score.
6. **Check the creatives.** On Creatives, every creative has a background and a Brand QA verdict. Use **Repaint background only** to try another scene for one creative.
7. **Approve the campaign.** On Review, click **Approve**. Exports and activation unlock after approval.
8. **Approve the template version.** Templates have an API but no page yet. Run these calls with your own OAuth token. The approval records the signed-in person.

   ```bash
   APP_URL=$(databricks apps get <app_name> -p <profile> -o json | jq -r .url)
   TOKEN=$(databricks auth token -p <profile> | jq -r .access_token)
   H="Authorization: Bearer $TOKEN"
   curl -s -X POST -H "$H" "$APP_URL/api/templates/from-brief/<brief_id>" | jq .
   V=$(curl -s -H "$H" "$APP_URL/api/templates/tpl-<brief_id>/versions/1")
   curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
     "$APP_URL/api/templates/tpl-<brief_id>/versions/1/approve" \
     -d "$(jq -c '{row_version, languages, note: "copy and facts read"}' <<<"$V")" | jq '.version.state'
   ```

   The first call returns the template, a segment binding and a `run_key`. The last call prints `"approved"`.
9. **Release the run.** `POST $APP_URL/api/campaign-runs/<run_key>/check` returns the run as held, with your approval filled in. Release it with `POST $APP_URL/api/campaign-runs/<run_key>/release` and the body `{"row_version": <row_version from the check response>}`.
10. **Save the launch pack.** On Launch pack, click **Save creatives to Unity Catalog**. The PNGs go to `/Volumes/<catalog>/<schema>/assets/creatives/`. The page also offers the comm plan as `.xlsx` and all creatives as a `.zip`.
11. **Read the activation rows.** The **Hand-off to CustomerLake or Braze** card lists one row per message, creative and language, each with a stable `content_key`. It shows the SQL and the MCP tool call that read the same rows.
12. **Ask the agent.** Open the Campaign Agent app and ask for a campaign, for example "Design a 5G upsell campaign for Bangkok metro". It reads the analytics functions, drafts a campaign in Campaign Studio and stops for a person to approve. The agent cannot approve.

The Unity Catalog views `content_activation` and `audience_content` and the Genie space read the `<table>_current` views. A newly approved campaign appears there after the next `prod_sync` update. Bundles deployed in development mode pause schedules, so refresh by hand:

```bash
databricks bundle run prod_sync -t <target> -p <profile>
```

## 7. Troubleshoot

| Symptom | Cause | Fix |
|---|---|---|
| A prerequisite check fails on the catalog or schema | You lack `USE CATALOG` or `CREATE SCHEMA` on the catalog. | Ask a catalog owner for the grant, or set `catalog` to one you own. |
| A prerequisite check fails on an endpoint | The endpoint name differs in your workspace, or it is not `READY`. | Set the matching variable in your target file to an endpoint you have. |
| An app call or the health check returns 401 | The profile uses a personal access token. Apps accept only OAuth. | Run `databricks auth login --profile <profile>` and try again. |
| `setup_lakebase_cdf.py` reports `CDF_STATE_SKIPPED`, or a history table ends in `_1` | The Change Data Feed saw a table before `REPLICA IDENTITY FULL` was set, or an older feed left history tables behind. | Rerun step 9 with `--resnapshot`. It drops the history tables and snapshots each table again. The current data is kept. |
| Tags print `WARN tag rejected` | A workspace tag policy does not allow the key or value. | No action needed. Grants and views still apply. Edit `scripts/setup_governance.sql` if you need the tags. |
| The render task stops with a missing `lib*.so` | Serverless compute lacks a shared library Chromium needs. | Add the Ubuntu package that provides it to `LIB_PACKAGES` in `renderer/core.py` and run the job again. |
| Offers shows that the NBO tables are absent | `nbo_schema` has no NBO tables. | Start campaigns from **Import catalog**, or set `nbo_schema` to a schema with `curated_product_offering`, `nbo_rankings` and `segment_analytics`. |
| A save returns 409 | Someone else changed the same record since you loaded it. | Reload the page and make the edit again. |
| Approval returns 403 | Approval needs a signed-in person, outside the MCP path. | Approve in the browser or with your own OAuth token. |
| A new campaign is missing from the activation views or Genie | `prod_sync` has not run since the change. | Run `databricks bundle run prod_sync -t <target> -p <profile>`. |
| A page shows no sample campaigns or no guardrails | `app/data/` was empty when the app was deployed. | Run `scripts/sync_seed.sh`, then `databricks bundle deploy -t <target> -p <profile>` and `databricks bundle run campaign_studio -t <target> -p <profile>`. |

To read an app's log:

```bash
databricks apps logs <app_name> -p <profile>
```

## 8. Tear it down

```bash
scripts/teardown.sh --dry-run <profile> <target>
scripts/teardown.sh --yes <profile> <target>
```

The dry run lists every object it would delete. Teardown removes the Genie space, the apps, jobs and pipelines, the synced table, the Change Data Feed, the Lakebase project, the three schemas and the trace experiment, and then deletes the overrides file. It keeps the catalog, the warehouse and the model endpoints. If another file in `targets/` uses the same Lakebase project or schema, teardown keeps it.
