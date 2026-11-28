# Calling Campaign Studio from an agent (MCP)

Campaign Studio exposes eleven tools over the Model Context Protocol at `/mcp` on the existing app `ais-campaign-studio`. A planner agent (the CMM campaign orchestration agent, a Genie Agent, a Supervisor Agent, or any LangGraph agent) passes identifiers and gets back run ids, validated copy and pass/fail reports. The design comes from section 4 of `docs/CUSTOMERLAKE_CAMPAIGN_AGENT_FIT.md`.

Labels follow the fit doc. **[ran]** means I executed it against the deployed dev app on 2026-11-20. **[read]** means I read it in code or official docs. **[inferred]** and **[guess]** mean what they say.

## Endpoint

| Item | Value |
|---|---|
| URL (dev) | `https://ais-campaign-studio-7474658898925226.aws.databricksapps.com/mcp` |
| Transport | Streamable HTTP, stateless, JSON responses (`app/mcp_server.py`) [read] |
| Server name | `campaign-studio` |
| Auth | Databricks OAuth bearer token. PATs are not accepted by Apps MCP servers ([docs](https://docs.databricks.com/aws/en/generative-ai/mcp/custom-mcp)) [read] |
| Permission | The caller needs CAN USE on the app `ais-campaign-studio` [read: same page] |
| Identity inside tools | The app service principal. Tools read and write `ais_nbo_demo_catalog.campaign_studio` as that principal, not as the caller [read: `app/campaign_core/storage.py` uses the app's `WorkspaceClient`] |

The URLs in this page are the original demo app's. For your deployment, the endpoint is the app URL plus `/mcp`. Print the app URL with `databricks apps get <app_name> -p <profile> -o json | jq -r .url`.

The REST API and the UI on the same app are unchanged. `/mcp` is a separate route and is left out of `/openapi.json` [ran: `tests/test_mcp.py::test_rest_routes_and_ui_still_served`, and `GET /` returned 200 HTML on the deployed app].

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `list_briefs` | none | `{result: [{brief_id, campaign_name, segment_name, offer_id, plan_name_en, product_line, launch_date, status}]}` |
| `draft_brief` | `offering_id`, `segment?`, `launch_date?` (ISO date) | `{run_id}`. The finished brief is saved with `status="draft"` |
| `generate_comm_plan` | `brief_id`, `variants_per_message=2`, `audience_variants=["core"]` | `{run_id}`. Refuses a `draft` brief |
| `get_run` | `run_id` | `{run_id, kind, brief_id, status, progress, error, result}`. `result` is a summary when done |
| `get_comm_plan` | `brief_id` | `{messages: [MessageCopy + passed, judge_score, errors], creatives: [{creative_id, message_id, channel, variant, audience_variant, template, background_path}]}` |
| `validate_message` | `brief_id`, `message_json` (a `MessageCopy` object) | `ValidationReport` `{passed, issues, judge_score, judge_notes}` |
| `generate_creative_background` | `creative_id`, `fast=true` | `{run_id}`. Result is the creative with its new `background_path` |
| `list_catalog_offers` | `segment_code?`, `q?`, `limit=50` | Gold catalog rows, one per offer x segment (`GET /api/offers`) |
| `create_campaigns_from_offers` | `offer_keys` (`[{offer_code, segment_code}]`) | `{created: [{brief_id, campaign_name, status}], skipped}`. Briefs start `imported` or `needs_facts` (`POST /api/offers/to-briefs`) |
| `get_activation_pack` | `brief_id` | Rows of `content_activation` for the brief (one per message x creative x language, each with a `content_key`), `row_count`, `segment_code`, `merge_variables`, `braze_tags`, the SQL and the tool call. Errors unless the brief is `approved` or `exported` |
| `request_review` | `brief_id`, `note` | The comment row. Adds a plan comment as `mcp-agent`; the status does not change |

Every tool calls the FastAPI handler behind the matching REST route, so agent runs and UI runs share one run registry and one store [read: `app/mcp_server.py`]. Errors from those handlers come back as MCP tool errors with the handler's message, for example `Error executing tool get_run: run does-not-exist not found` [ran].

`get_run` summarises results so a plan does not flood the agent's context. A finished `generate_plan` run returns `{brief_id, messages, messages_passed, creatives}` and the agent calls `get_comm_plan` for the text [read].

### Approval gate

A brief made by `draft_brief` is saved as `draft`. `generate_comm_plan` returns a tool error for a draft brief: "brief X is a draft; a human must approve it in Campaign Studio first" [ran: `tests/test_mcp.py::test_draft_brief_stays_draft_and_blocks_generation`]. A marketer sets the brief to `ready` in the Campaign Studio UI, then the agent can generate. Agents cannot change a brief's status, because no MCP tool writes it [read].

### Flow an agent should follow

1. `list_briefs` to find a `ready` brief, or `draft_brief(offering_id, segment, launch_date)` then `get_run` until done, then stop and tell the user the draft needs approval.
2. `generate_comm_plan(brief_id)` then poll `get_run` every 10 to 20 seconds. A full plan takes several minutes [read: CONTRACT.md background runs; poll interval is a guess].
3. `get_comm_plan(brief_id)` for copy, per-message pass/fail and creative ids.
4. Optional `validate_message` on any copy the agent or a user edited.
5. Optional `generate_creative_background(creative_id)` then `get_run`. Text is composed over the background in the UI composer, so the agent gets a background path, not a finished PNG [read: CONTRACT.md architecture].

## Hand-off to CustomerLake Campaign Agents

CustomerLake Campaign Agents own audience, timing and activation, and send through reverse ETL with "personalization variables" [read: fit doc section 2.1]. They have no public tool or plugin hook [read: fit doc], so Campaign Studio meets them at a governed Unity Catalog view, plus the MCP tools above for agents that can call MCP.

### The content contract

`docs/ACTIVATION_CONTRACT.md` describes the Unity Catalog objects CustomerLake, Braze or any reverse ETL tool reads: `content_activation` (one row per approved message x creative x language, keyed by `content_key`), `audience_content` (customer x message, joined on `segment_code`), `merge_variable_map` (merge tags per destination dialect), `creative_publications` (public image URLs, empty for now) and how outcomes come back keyed by `content_key`. `content_activation` replaces the earlier `activation_messages` view.

### Agent flow over MCP

1. `list_catalog_offers(segment_code="PO-SEG003")` to pick offers.
2. `create_campaigns_from_offers(offer_keys=[{"offer_code": "...", "segment_code": "PO-SEG003"}])`. The briefs stay unapproved.
3. `request_review(brief_id, note)` to tell the reviewers why the campaign exists. Then stop: a person locks the facts, composes and approves in Campaign Studio. No MCP tool approves or changes status.
4. `get_activation_pack(brief_id)` once the campaign is approved. It returns the same rows as `content_activation` and as `GET /api/campaigns/{brief_id}/activation`.

The Launch pack page shows the same pack in a "Hand-off to CustomerLake or Braze" card: view name, row count, segment code, merge variables with their Braze form, how many images have a public URL, a copy-able SQL snippet and the MCP tool call.

## Python client with `databricks-mcp` (ran)

`databricks-mcp` 0.9.2 with `mcp` 2.3.0, profile `fevm-nbo` authenticated through `databricks auth login` (OAuth) [ran]. Install with `pip install "databricks-mcp>=0.9"`.

```python
from databricks.sdk import WorkspaceClient
from databricks_mcp import DatabricksMCPClient

workspace = WorkspaceClient(profile="fevm-nbo")
client = DatabricksMCPClient(
    server_url="https://ais-campaign-studio-7474658898925226.aws.databricksapps.com/mcp",
    workspace_client=workspace,
)
print([t.name for t in client.list_tools()])
briefs = client.call_tool("list_briefs", {})
print(briefs.content[0].text[:300])
run = client.call_tool("get_run", {"run_id": "does-not-exist"})
print(run.is_error, run.content[0].text)
```

Output on 2026-11-20 [ran]:

```
['list_briefs', 'draft_brief', 'generate_comm_plan', 'get_run', 'get_comm_plan', 'validate_message', 'generate_creative_background']
{
  "brief_id": "postpaid-seg2-fixxy499",
  "campaign_name": "AIS Hyper Personalization - Segment 2 | THB 399 | 4G Fixed Speed UL 1-20Mbps",
  ...
True Error executing tool get_run: run does-not-exist not found
```

The same calls work with the plain `mcp` SDK and a CLI token (`databricks auth token --profile fevm-nbo`, field `access_token`) as `Authorization: Bearer` on an `httpx2.AsyncClient` passed to `mcp.client.streamable_http.streamable_http_client` [ran]. `validate_message` on golden message `postpaid-seg2-fixxy499 / SMS-S1` returned `passed: true` with four info issues (R4 price-delta reminder in TH and EN, SMS segment counts) [ran].

## LangGraph agent

Wrap each MCP tool as a LangChain tool and bind them to the model. The sketch below uses only `DatabricksMCPClient` calls shown above. I did not run this LangGraph code; the MCP calls inside it are the ones that ran [guess for the LangGraph wiring].

```python
from databricks_langchain import ChatDatabricks
from databricks_mcp import DatabricksMCPClient
from langchain_core.tools import StructuredTool
from langgraph.prebuilt import create_react_agent

URL = "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com/mcp"
mcp = DatabricksMCPClient(server_url=URL)

def as_tool(t):
    def run(**kwargs):
        res = mcp.call_tool(t.name, kwargs)
        return "\n".join(c.text for c in res.content if hasattr(c, "text"))
    return StructuredTool.from_function(func=run, name=t.name, description=t.description or t.name,
                                        args_schema=t.inputSchema)

agent = create_react_agent(ChatDatabricks(endpoint="databricks-claude-sonnet-5-5"),
                           [as_tool(t) for t in mcp.list_tools()])
```

For the CMM agent, add these tools next to its five UC functions in `stages/campaign_agent.py` in the `cmm-nbo-demo` repo [inferred from fit doc 4.4]. When the agent is logged and served, `DatabricksMCPClient.get_databricks_resources()` returns an empty list for App-hosted servers, so it cannot declare the app as a resource for automatic auth passthrough [read: `databricks_mcp/mcp.py`]. The serving identity needs CAN USE on `ais-campaign-studio` and an OAuth credential; how to supply that from Model Serving is not covered by the page I read, so test it before relying on it [guess].

## AI Playground

The custom MCP docs say an app name starting with `mcp-` lets AI Playground recognise the server [read]. This app is `ais-campaign-studio`, so Playground will not list it as an MCP server [inferred]. To use Playground, deploy a second app named for example `mcp-campaign-studio` from the same source, or rename the app in `resources/*.yml`. Renaming changes the app URL and the service principal, so the grants in `scripts/grant_app_sp.sh` would need to be rerun [inferred]. I did not do either.

## Agent Bricks (Supervisor Agent, Genie Agents)

Supervisor Agent lists custom MCP servers on Databricks Apps as a subagent type, but its docs page marks it legacy and points new work to Genie Agents ([page](https://docs.databricks.com/aws/en/generative-ai/agent-bricks/multi-agent-supervisor)) [read, via the fit doc]. To add this server to an existing Supervisor Agent, pick the custom MCP server option and choose the app, or paste the `/mcp` URL [guess: UI wording not verified]. Genie Agents list MCP connectors in Beta and do not say whether an Apps-hosted server qualifies [read, via the fit doc]. I did not register the server in either product.

## Local test

`tests/test_mcp.py` starts the FastAPI app with `STORAGE=local`, fakes the pipeline and the NBO drafter, and talks to `/mcp` over Streamable HTTP through `httpx2.ASGITransport`. It checks the tool list, `list_briefs`, `validate_message` (golden message passes, a wrong price fails, an unknown brief errors), the draft gate, the plan summary and compact plan, and that `/`, `/api/health`, `/api/briefs` still work.

```
uv run pytest tests/test_mcp.py -q
```

## Campaign Agent (`agents/campaign_agent`)

A planner agent that sits on the "Campaign Agent -> MCP server" link. It runs locally today; nothing is deployed.

### What it does

Given a goal such as "Design a 5G upsell campaign for Bangkok metro", it:

1. Reads the five UC functions in `ais_nbo_demo_catalog.ai` (`get_segment_overview`, `get_campaign_performance(days)`, `get_offer_effectiveness(min_conversions)`, `get_churn_risk_summary`, `get_channel_capacity`) through SQL statement execution on warehouse `cd0a61e991771eba`.
2. Calls `list_briefs`, then `list_catalog_offers`, picks one offer x segment pair with no brief yet, and calls `create_campaigns_from_offers` (or `draft_brief`).
3. Calls `request_review` with the goal, the rows behind the choice and a request to confirm facts and set the brief to Ready.
4. Checks approval. Once a person has set the brief to Ready, it calls `generate_comm_plan`, polls `get_run`, summarises `get_comm_plan` (messages passed, error count, judge scores) and calls `request_review` again with that summary.
5. Answers with the plan, the link `https://ais-campaign-studio-7474658898925226.aws.databricksapps.com/#/c/<brief_id>/journey`, and a statement that a person must approve in Campaign Studio.

The model is `databricks-claude-sonnet-5-5` (env `LLM_ENDPOINT`) in a plain chat-completions tool loop. `generate_creative_background` and `get_activation_pack` are not offered to the model.

`agent_server/guard.py` enforces the brief rules in code, not in the prompt [ran: `tests/test_campaign_agent.py`]:

- `list_briefs` must run before any create call.
- `create_campaigns_from_offers` drops pairs whose brief id already exists. Campaign Studio derives the id from the pair, and a second import overwrites an `imported` or `needs_facts` brief.
- `generate_comm_plan` runs only on briefs this agent created, always with `replace=false`, and only after `get_comm_plan` reports no plan for the brief.
- `request_review` comments only on briefs this agent created.

Briefs created in an earlier turn come back through `custom_inputs.created_brief_ids`. The server returns them in `custom_outputs.created_brief_ids`, and the chat UI sends them back on the next turn.

### Approval gate stops one run short of a plan

`create_campaigns_from_offers` saves briefs as `imported` or `needs_facts`, and `draft_brief` saves them as `needs_facts`. `generate_comm_plan` refuses both statuses, and no MCP tool changes status [read: `app/mcp_server.py`, `app/routes_offers.py`, `app/app.py`]. So a single agent run creates the brief and asks for review, and the comm plan needs a second run after a person sets the brief to Ready in the UI. `wait_for_approval` can poll for up to `APPROVAL_WAIT_MAX_SECONDS` (default 0) if one run should wait for the reviewer.

### Local run on 2026-11-23 [ran]

Goal "Design a 5G upsell campaign for Bangkok metro" through `POST /invocations` on the local server, 40 s, 11 tool calls. It created `cat-5g-399b-30gb-cvm-0038-po-seg003-c48d66` (5G Max Speed 399 for PO-SEG003, status `imported`) and added plan comment id 2 as `mcp-agent`. It noted that the catalog has no city or region field, so Bangkok cannot be targeted in the brief. A second run with `--created-brief-id` found the brief still `imported` and did not call `generate_comm_plan`. The comm plan for this brief has not been generated yet; it needs a reviewer to set the brief to Ready first. Output: `agents/campaign_agent/runs/`. Traces went to experiment `1782834575335231`.

### Run locally

```
cd agents/campaign_agent
export DATABRICKS_CONFIG_PROFILE=fevm-nbo MLFLOW_EXPERIMENT_ID=1782834575335231
uv run --project ../.. python -m agent_server.start_server --port 8765     # chat UI on http://localhost:8765
uv run --project ../.. python scripts/run_goal.py "Design a 5G upsell campaign for Bangkok metro"
uv run --project ../.. python scripts/run_goal.py --created-brief-id <brief_id> "Continue with <brief_id>: if approved, generate its comm plan"
```

Auth is the CLI OAuth login for the profile, read by `WorkspaceClient` at runtime. The scripts write no token. Offline tests: `uv run pytest tests/test_campaign_agent.py -q`.

### What deploying needs

`resources/drafts/campaign_agent.yml` is a bundle resource draft for an app `ais-campaign-agent`. It sits in `resources/drafts/` because `databricks.yml` includes `resources/*.yml`. `databricks bundle validate` accepted it in a scratch copy of the bundle [ran]. It declares CAN_QUERY on `databricks-claude-sonnet-5-5` (swap for `databricks-claude-opus-5-5` if needed), CAN_USE on the warehouse, CAN_EDIT on the trace experiment, MODIFY on `traces_otel_spans` and `traces_otel_logs`, and EXECUTE on the five functions. Steps not done:

1. Move the file to `resources/`, set `source_code_path: ../agents/campaign_agent`, run `databricks bundle deploy`, then `databricks bundle run campaign_agent`.
2. Grant the new app's service principal CAN_USE on the app `ais-campaign-studio`: `databricks apps update-permissions ais-campaign-studio --json '{"access_control_list":[{"service_principal_name":"<agent SP application id>","permission_level":"CAN_USE"}]}'`. The MCP tools then run as the Campaign Studio service principal, as before.
3. `GRANT USE CATALOG ON CATALOG ais_nbo_demo_catalog`, `GRANT USE SCHEMA ON SCHEMA ais_nbo_demo_catalog.ai` and `ais_nbo_demo_catalog.campaign_studio` to the same principal. Whether the functions also need SELECT on the `lakeflow` gold tables for a non-owner caller is not tested [guess].
4. Keep `agents/campaign_agent/runs/` out of the app source, or delete it before deploying.

### CustomerLake in this workspace [ran on 2026-11-23, profile `fevm-nbo`]

No CustomerLake or CustomerLake Campaign Agents object exists in `fevm-nbo`. The six apps are `ais-campaign-studio`, `cmm-nbo-demo`, `cmm-nbo-demo-v2`, `databricks-forge`, `true-intelligence-hub` and `truesignal-v2`. None of the 68 serving endpoints has "customer", "lake" or "cdp" in its name; the campaign-related ones are `cmm_campaign_orchestration_agent` and `cmm_nbo_scoring_agent`. `databricks api get` returned "Not Found" for `/api/2.0/customerlake`, `/api/2.0/customerlake/campaigns`, `/api/2.0/customerlake/campaign-agents`, `/api/2.0/customerlake/profiles`, `/api/2.0/customer-lake/campaign-agents` and `/api/2.0/campaign-agents`, and "No API found" for `/api/2.0/cdp/campaigns`. The catalogs are `fevm_shared_catalog`, `ais_nbo_demo_catalog`, `samples`, `system` and `__databricks_internal`. This agent is a stand-in for the CustomerLake planner on that link until AIS has CustomerLake Beta access.

## Files

- `agents/campaign_agent/agent_server/agent.py` holds the system prompt, the tool loop and the `@invoke` and `@stream` handlers.
- `agents/campaign_agent/agent_server/tools.py` holds the tool specs, routing to UC, MCP or local helpers, and the plan summary.
- `agents/campaign_agent/agent_server/guard.py` holds the brief rules.
- `agents/campaign_agent/agent_server/start_server.py` starts `mlflow.genai.agent_server.AgentServer` with tracing and serves `static/index.html` on `/`.
- `agents/campaign_agent/app.yaml`, `requirements.txt` and `scripts/run_goal.py` cover the app manifest, dependencies and the CLI runner.
- `app/mcp_server.py` holds the tools, the `/mcp` ASGI endpoint and the session manager lifespan.
- `app/routes_activation.py` builds the activation pack for the route and the MCP tool.
- `scripts/setup_activation.sql` creates the view, its tags and the grant.
- `tests/test_activation.py` covers the route, the four hand-off tools and the send-date rule with `STORAGE=local`.
- `app/app.py` adds the `/mcp` route and enters `mcp_server.running()` in its lifespan.
- `app/requirements.txt` and `pyproject.toml` add `mcp>=2.3`. `databricks-mcp` is a dev dependency only.
