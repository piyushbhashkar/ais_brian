# CustomerLake Campaign Agents and Campaign Studio: overlap and integration

Evidence cut-off 2026-11-20. Every claim carries a label. **[read]** means I saw it in a file, a workspace object, a query result, or a web page fetched for this doc. **[inferred]** means it follows from read evidence but I did not observe it directly. **[guess]** means a prediction or an unverified assumption.

## 1. Two different things are called "Campaign Agent"

The name covers two separate systems, and the answer differs for each.

1. **CustomerLake Campaign Agents** are a Databricks product inside CustomerLake, which Databricks calls an "Agentic Customer Data Platform (CDP) natively embedded in Databricks" ([blog](https://www.databricks.com/blog/introducing-customerlake-agentic-cdp)) [read]. AIS, Deloitte and Databricks discuss this one in the pursuit documents.
2. **`cmm_campaign_orchestration_agent`** is a custom LangGraph agent in the `fevm-nbo` demo workspace, built for the `cmm-nbo-demo` NBO pipeline demo [read]. It was created by the account SA on 2026-02-26 and has no code or API link to CustomerLake [read: endpoint metadata, source in `/Users/deepak.jayakumaran/projects/_dbx-projects/cmm-nbo-demo`].

Short answer. Campaign Studio overlaps with neither on copy or creative. CustomerLake Campaign Agents decide audience, timing and activation. The CMM demo agent writes a free-text strategy plan. Campaign Studio turns one offer and one segment into fact-checked bilingual SMS/MMS/PNS copy and 1040x1040 creatives. They form a chain, so the work is integration [inferred from sections 2 and 3].

## 2. What each agent does today

### 2.1 CustomerLake Campaign Agents (Databricks product)

Official sources read for this doc:

- Blog [Introducing CustomerLake](https://www.databricks.com/blog/introducing-customerlake-agentic-cdp). Campaign Agents "help marketers move from static, one-off campaigns to always-on engagement", build audiences from governed context, and "activate the campaign across destinations" through native integrations and reverse ETL [read]. The top update note dated 2026-10-20 says "CustomerLake is now in Beta", while a lower section still says Private Preview [read]. Content generation is not mentioned [read].
- DAIS session [Introducing CustomerLake Campaign Agents](https://www.databricks.com/dataaisummit/session/introducing-customerlake-campaign-agents). "AI agents use lakehouse data and models to decide what content to send, when to send it, and to which audience." The listed topics are building audiences, connecting execution channels via reverse ETL, "map personalization variables and trigger one-off and micro-batch sends", and flowing opens, clicks and conversions back to the lakehouse [read]. It does not say the agents write copy or creative [read].
- Community [announcement](https://community.databricks.com/t5/announcements/announcement-introducing-the-agentic-cdp-built-for-the-ai-era/td-p/162342). It names Profile Agents, Campaign Agents, "Infinity Campaigns", reverse ETL, Unity Catalog governance and Lakehouse Federation. It does not state a release status or link to product docs [read].
- A docs search at `docs.databricks.com/aws/en/search?q=customerlake` returned no CustomerLake or Campaign Agents pages [read]. I found no public documentation of a tool, MCP or plugin extension point for Campaign Agents [read: none of the three pages mentions MCP, Agent Bricks or UC functions]. The `web_search` tool failed with HTTP 403 in this session, so this rests on the pages above plus the internal notes below [read].

Internal account material (internal, non-contractual):

- `/Users/deepak.jayakumaran/projects/account-activities/ais/nbo-nrt-arch/AIS-Hyperpersonalization-Brain-Databricks-Native-POV.md` lines 264-274 cite an internal CustomerLake FAQ dated 2026-09-22. Campaign Agents "currently focus on governed attributes, audiences, versioning, counts/overlap and scheduled/on-demand reverse ETL". The current scope "does not establish streaming activation, journey orchestration, stable experimentation, lift measurement or a production runtime personalization engine". They "require an existing one-row-per-customer profile with a stable ID" [read].
- The same file, line 186, places Campaign Agents as the "marketer-facing attribute, audience and supported-destination reverse-ETL control plane". NGCM/Pelatro still need an AIS-managed adapter [read].
- `/Users/deepak.jayakumaran/projects/account-activities/ais/_misc/c1x-brief/C1X_Brief_for_Mishaal.md` line 33 says Campaign Agents integrate with Braze out of the box if AIS picks Braze, and that CustomerLake should be presented "as an evaluation, not a delivery commitment" [read].
- `/Users/deepak.jayakumaran/projects/account-activities/ais/_ais-proposal/AIS_Databricks_Terminology_Audit_2026.md` line 32 bans claims of GA, pricing, SKU or drop-in CEP replacement [read].

### 2.2 `cmm_campaign_orchestration_agent` (fevm-nbo demo)

Workspace objects read with `--profile fevm-nbo`:

| Object | Finding |
|---|---|
| Endpoint `cmm_campaign_orchestration_agent` | Task `agent/v2/chat`. Serves `ais_nbo_demo_catalog.ai.campaign_orchestration_agent` v2. State `NOT_READY`, served entity `DEPLOYMENT_FAILED` with "system update was blocked". AI Gateway inference table enabled with prefix `campaign_orchestration_agent` [read]. |
| Endpoint `cmm_nbo_scoring_agent` | Serves `ais_nbo_demo_catalog.ai.nbo_scoring_agent` v2 at 100% and v1 at 0%. Same `DEPLOYMENT_FAILED` state [read]. |
| UC models | Both models have versions 1 and 2, all `READY`, created 2026-02-26 [read]. |
| Payload `ai.campaign_orchestration_agent_payload` | 95 requests from 2026-02-26 to 2026-04-02. Status counts are 200 x45, 400 x39, 555 x4, 404 x3, 504 x3, 503 x1 [read]. |
| Payload `ai.nbo_scoring_agent_payload` | 985,489 requests from 2026-02-26 to 2026-08-07. Request body is a bare customer ID such as `{"messages":[{"role":"user","content":"AIS-006538"}]}` [read]. |
| App `cmm-nbo-demo-v2` | Running at `https://cmm-nbo-demo-v2-7474658898925226.aws.databricksapps.com`. Resources include `ep-campaign-agent` (`cmm_campaign_orchestration_agent`, CAN_QUERY), `ep-nbo-agent`, `databricks-claude-sonnet-4-6`, and warehouse `cd0a61e991771eba`. Source `/Workspace/Users/deepak.jayakumaran@databricks.com/cmm-nbo-demo/apps/nbo-demo-v2` [read]. |
| App `cmm-nbo-demo` | Running v1 reference build, source `.../cmm-nbo-demo/apps/nbo-demo` [read]. |

Inputs. One user message with a free-text goal [read: payload]. The most frequent goals are "Create an upsell strategy for customers with expiring contracts" (28), "Create a winback strategy for lapsed prepaid users" (17) and "Design a 5G upsell campaign for Bangkok metro" (10) [read: payload group-by].

Tools. Five Unity Catalog SQL table functions, called as `ais_nbo_demo_catalog__ai__get_segment_overview`, `get_campaign_performance(days)`, `get_offer_effectiveness(min_conversions)`, `get_churn_risk_summary`, `get_channel_capacity` [read: payload tool_calls]. They aggregate `lakeflow.gold_customer_360`, `gold_funnel_daily`, `gold_offer_performance`, `gold_churn_signals_daily` and `gold_channel_performance` [read: `/Users/deepak.jayakumaran/projects/_dbx-projects/cmm-nbo-demo/agents/campaign_orchestration/uc_functions.sql`]. All five tools are read-only analytics. No tool selects a specific offer, writes a brief or produces copy [read].

Outputs. A markdown campaign plan with target segments, offers, channel split, risks, KPIs and timing, returned as the last assistant message. `custom_outputs` is `null` [read: payload response tail]. The prompt asks for exactly these sections [read: `stages/campaign_agent.py` line 167 and `agents/campaign_orchestration/agent.py` lines 154-169].

Runtime. The deployed model is LangGraph with a tool node [read: response metadata `langgraph_node: agent`; `stages/campaign_agent.py` lines 144-147]. The DSPy ReAct file `agents/campaign_orchestration/agent.py` is not what is deployed, although its workspace copy matches the local file byte for byte [read: `diff` exit 0; inferred: deployed code came from the stage notebook]. Successful calls took 86 to 123 seconds [read: `execution_duration_ms` 85977 to 122855].

Failures worth knowing. Recent 400s carry "Permission denied: User does not have EXECUTE on Routine or Model 'ais_nbo_demo_catalog.ai.get_campaign_performance'" [read]. The stage notebook declares only the LLM endpoint as a resource (`stages/campaign_agent.py` line 319, `resources = [DatabricksServingEndpoint(endpoint_name=LLM_MODEL)]`) [read], so the serving identity never got EXECUTE on the five functions [inferred]. `app/config.py` line 35 defaults to `cmm_campaign_orchestration_agent_v2`, which does not exist, while `app.yaml` overrides it to the real name [read].

How the app uses it. `POST /agents/campaign/plan` takes a goal of at most 500 characters, calls the endpoint in a background thread, and on any error returns a hard-coded fallback plan labelled "deterministic fallback" [read: `apps/nbo-demo-v2/app/routers/agents.py` lines 227-300]. With the endpoint `NOT_READY`, every demo run today shows that fallback [inferred].

Adjacent overlap. Step 8 "Personalize" in the same app calls `databricks-claude-sonnet-4-6` with one prompt per customer for a Thai and an English message under 160 characters, and falls back to templates [read: `routers/pipeline.py` lines 1190-1240 and 1276]. It runs no fact check against the offer, has no VAT, date or USSD rules, and has no stages or creatives [read: prompt text]. This is the one place where the CMM demo and Campaign Studio do the same job.

Related tables. `curated.curated_nba_decision_log` has 228,336 rows with `chosen_offer_id`, `propensity_score`, `outcome_observed`, `candidate_offers_json`, `constraints_applied_json`, `fatigue_check` and `freq_cap_check` [read]. `true_gold.campaigns` holds campaign headers such as `camp-001 | 5G Migration Wave 1 | ... | App + SMS | ["offer-001","offer-011"]` [read]. `true_gold.campaign_actions` holds per-customer actions with a `crm_export_status` column [read]. `curated.nbo_rankings` exists and Campaign Studio reads it for micro-segments [read: `information_schema`; CONTRACT.md line 239].

## 3. Overlap matrix

Columns. CL is CustomerLake Campaign Agents. CMM is `cmm_campaign_orchestration_agent` plus the `cmm-nbo-demo-v2` pipeline. CS is our Campaign Studio per `docs/CONTRACT.md`.

| Capability | CL | CMM | CS | Overlap verdict |
|---|---|---|---|---|
| Offer selection / NBO | "Recommend the next best action" [read: announcement]. Internal FAQ scope excludes a runtime decision engine [read: POV line 268] | NBO scoring agent with 6 UC tools per customer; campaign agent ranks offers in prose [read] | Consumes an `offer_id` from NBO via `/api/nbo/offers` and `/api/nbo/draft-brief` [read: CONTRACT.md] | None. CS consumes the decision and never makes it [read] |
| Audience / segment | Core capability, governed audiences, counts/overlap, versioning [read] | Segment sizing in prose from `gold_customer_360` [read] | `segment_name` and `segment_description` strings on the brief; `audience_variant` micro-segments [read: CONTRACT.md] | None. CS takes the audience as input |
| Journey / stage scheduling | Timing decisions and one-off/micro-batch sends [read: DAIS]. Journey orchestration not established [read: POV line 269] | "Timing and phasing" in prose; step 7 send timing [read] | `Stage` list S1..S7 with `send_offset`, tone, `cta_strength`, channels, copied from Deloitte plans [read: CONTRACT.md] | Partial. CS stages are a content cadence. CL or the CEP owns the actual send schedule [inferred] |
| Copy (TH/EN SMS/MMS/PNS) | Not mentioned. CL maps "personalization variables" into sends [read: DAIS] | Step 8 one-shot per-customer messages, no validation [read] | Full comm plan, stage x channel x language, merge tags [read: CONTRACT.md] | Overlap with CMM step 8 only. CS replaces it [inferred] |
| Creative images | Not mentioned [read] | None [read] | Scene-only background plus browser composer, 1040x1040, variants V1..Vn [read: CONTRACT.md] | None |
| Compliance validation | Guardrails mentioned generically [read: glossary line 83, internal] | Contact policy step 9 (fatigue, DND) [read: README] | R1-R13 rules, F* fact checks, independent judge, creative QA by vision model [read: CONTRACT.md] | None on content facts. Contact policy is a different concern |
| Channel delivery | Reverse ETL to supported destinations, Braze out of the box [read: blog; C1X brief, internal] | Simulated step 10; `campaign_actions.crm_export_status` [read] | None. Exports xlsx in the Deloitte layout [read: CONTRACT.md] | None. CS hands off and never sends |
| Feedback loop | Opens/clicks/conversions back to lakehouse [read: DAIS] | Steps 11-13 attribution and retraining [read: README] | `generation_log` only [read: CONTRACT.md] | Gap in CS. Joining outcomes to `message_id` is future work [inferred] |

## 4. Integration design

### 4.1 Principle

Campaign Studio stays a tool that the planning layer calls. It never picks offers, audiences or send times, and the planning layer never writes prices, GB, dates or USSD codes [inferred from the zero-factual-error goal in CONTRACT.md]. The agent passes identifiers (`offering_id`, segment). Campaign Studio resolves every number from the offer catalog and validates it. An LLM in the planner that paraphrases an offer is the path to the factual errors Deloitte flagged as R13 [inferred].

### 4.2 Tool surface

Two transports, one implementation in `app/campaign_core`.

**MCP server on the Campaign Studio Databricks App** carries the generation tools. They call LLMs and image models and run for minutes, which rules out UC SQL functions [inferred: plan generation is a background run in CONTRACT.md; images take about 17 s each]. Databricks documents custom MCP servers on Apps with Streamable HTTP, a `/mcp` path, OAuth only (no PATs), CAN USE on the app for callers, and an `mcp-` name prefix so AI Playground recognises it ([Host an MCP server on Databricks Apps](https://docs.databricks.com/aws/en/generative-ai/mcp/custom-mcp), last updated 2026-11-12) [read]. Recommendation: mount the MCP router at `/mcp` inside the existing FastAPI app so tools share the run registry and `campaign_core` [inferred]. Deploy a second app named `mcp-campaign-studio` only if AI Playground discovery is required [inferred from the prefix rule].

**UC SQL table functions** in `ais_nbo_demo_catalog.campaign_studio` carry the cheap read tools. The CMM agent already loads UC functions through `UCFunctionToolkit`, so these drop into its tool list with no new client code [read: `stages/campaign_agent.py` line 201; inferred for reuse].

| Tool | Transport | Input | Output | Notes |
|---|---|---|---|---|
| `draft_brief(offering_id, segment)` | MCP | NBO offering id and optional segment | `{run_id}` then `CampaignBrief` with `status="draft"` | Wraps `POST /api/nbo/draft-brief`. Offer facts come from the catalog [read: CONTRACT.md] |
| `generate_comm_plan(brief_id, with_judge=true)` | MCP | `brief_id` | `{run_id}` | Wraps `POST /api/plans/generate`. Returns at once [read: CONTRACT.md] |
| `get_run(run_id)` | MCP | `run_id` | `{status, progress, result_summary, error}` | Polling tool. The agent loop polls; the endpoint request never blocks for minutes [inferred from the 504s and 86-123 s calls in the CMM payload] |
| `validate_message(brief_id, message)` | MCP | `MessageCopy` | `ValidationReport` | Wraps `POST /api/validate`. Lets the agent check edited copy |
| `generate_creative(creative_id, fast=false, art_direction?)` | MCP | `creative_id` | `{run_id}` then `Creative` | Wraps `POST /api/creatives/{id}/background`. Final TH/EN render stays in the browser composer, so an agent gets backgrounds and approved copy, not composed PNGs [read: CONTRACT.md architecture] |
| `campaign_studio.get_comm_plan(brief_id)` | UC function | `brief_id` | rows of `message_id, channel, stage_key, send_offset, header_th, body_th, header_en, body_en, passed, judge_score` | Read over `comm_plans` [guess: column names follow `MessageCopy` and `ValidationReport`] |
| `campaign_studio.list_briefs(status)` | UC function | status | `brief_id, campaign_name, segment_name, offer_id, launch_date, status` | Read over `campaign_briefs` |

Tool results return summaries and IDs, not full comm plans. A full plan is 3 languages x up to 7 stages x 3 channels of text, which would crowd the agent context [inferred]. The agent fetches detail through `get_comm_plan` when it needs it.

### 4.3 Hand-off data contract

The contract is `CampaignBrief` as defined in `docs/CONTRACT.md` [read]. Who fills which field:

| Field | Filled by | Source |
|---|---|---|
| `offer.*` (prices, data tiers, voice, freebies, VAT mode, USSD, end date) | Campaign Studio | Offer catalog via `offering_id`. Never from agent text [inferred] |
| `offer_id` | Planner (CMM agent or CL) | NBO output, for example `curated_nba_decision_log.chosen_offer_id` or `curated.nbo_rankings` [read: tables exist] |
| `segment_name`, `segment_description` | Planner | CL audience name and definition, or CMM segment [inferred] |
| `launch_date` | Planner | Campaign schedule |
| `stages` | Campaign Studio default cadence, overridable by planner | Deloitte S1..S7 templates [read: CONTRACT.md seed data] |
| `creative_languages`, `brand_notes` | Planner, optional | |
| `status` | Campaign Studio | `draft` from agent, `ready` after human approval |

A brief created by an agent stays `draft`. A marketer or Deloitte reviewer flips it to `ready`, and only `ready` briefs enter the batch job [read: CONTRACT.md batch section; inferred that this is the approval gate].

Return contract. Campaign Studio writes one row per message to `campaign_studio.comm_plans` and one row per creative to `campaign_studio.creatives` [read: CONTRACT.md]. For CustomerLake, the matching move is a UC view keyed by `(brief_id, message_id, audience_variant, language)` whose text columns keep merge tags such as `{{first_name}}` [read: CONTRACT.md line 238]. CustomerLake would then map those columns as personalization variables at send time [guess: the DAIS session says "map personalization variables" but no docs describe the input format]. Add `decision_id`/`offer_id` and `message_id` to every send so outcomes join back, as the POV requires for every delivery [read: POV section 4.6].

### 4.4 Agent Bricks Supervisor Agent

The Databricks docs page for Supervisor Agent is now titled "(legacy)" and says "Supervisor Agent is a legacy offering and is not recommended for new systems", pointing new low-code agents to Genie Agents ([page](https://docs.databricks.com/aws/en/generative-ai/agent-bricks/multi-agent-supervisor)) [read]. It still lists UC functions, agent endpoints and custom MCP servers on Databricks Apps as subagents, with a limit of 50 [read]. The [Genie Agents](https://docs.databricks.com/aws/en/genie-agents/) page lists MCP connectors (Beta) for external tools such as Google Drive and Slack, and does not say whether a custom App MCP server qualifies [read].

Recommendation. Do not build a new Supervisor Agent for this [inferred from the legacy notice]. Add the MCP tools to the existing CMM LangGraph agent as a code change in `stages/campaign_agent.py` [inferred]. Expose the same MCP endpoint so a Genie Agent can attach it once MCP connectors support Apps-hosted servers [guess]. For CustomerLake, wait for a documented extension point. Until then the UC tables in 4.3 are the integration [inferred: no tool or MCP hook found in official sources].

### 4.5 Flow

```
Planner (CMM agent today, CustomerLake Campaign Agents later)
  | offering_id + segment + launch_date
  v
Campaign Studio MCP  draft_brief -> CampaignBrief (draft)
  | human approves in Campaign Studio UI -> status=ready
  v
generate_comm_plan -> get_run -> comm_plans + creatives (validated, R1-R13, F*)
  |
  v
UC view campaign_studio.activation_messages
  | CustomerLake reverse ETL / NGCM-Pelatro adapter / Braze
  v
Channels -> outcomes with decision_id + message_id -> lakehouse
```

## 5. Phased plan

| Phase | Work | Exit check |
|---|---|---|
| 0. Repair the demo agent | Owner is the cmm-nbo-demo repo, not this one. Add `DatabricksFunction` resources for the five `ai.get_*` functions to the `resources` list in `stages/campaign_agent.py` line 319, redeploy, and fix the `_v2` default in `app/config.py` line 35 | Endpoint `READY`. A fresh payload row returns 200 with tool calls and no EXECUTE error [inferred fix] |
| 1. MCP surface | Add `/mcp` to the Campaign Studio app with the five MCP tools; add the two UC functions; keep tools thin over `campaign_core` | MCP client lists the tools. `draft_brief` then `generate_comm_plan` then `get_run` returns a `CommPlan` whose reports all pass for the 3 seed briefs |
| 2. Structured planner output | Add a `propose_campaign` step to the CMM agent that emits `{offering_id, segment, launch_date}` JSON, then calls `draft_brief`. Replace step 8 Personalize with a call to Campaign Studio for the chosen offer | One CMM goal ("Design a 5G upsell campaign for Bangkok metro") ends with a draft brief in `campaign_briefs` and zero F* errors in its plan |
| 3. Activation view | Publish `campaign_studio.activation_messages` with merge tags and join keys; document column meanings for Deloitte | Deloitte or the AIS CEP team maps it to one destination in a dry run |
| 4. CustomerLake | Once AIS has Beta access, test whether Campaign Agents can read the view as personalization variables, and whether they can call an MCP tool or UC function | Written confirmation from the CustomerLake product team, recorded as an evidence row. No delivery commitment before that, per the terminology audit [read: `_ais-proposal/AIS_Databricks_Terminology_Audit_2026.md` line 32] |

## 6. Open questions

- Does CustomerLake Beta expose any tool, function or MCP hook for Campaign Agents? No public source found [read].
- What input shape does "map personalization variables" accept: a UC table column, a template string, or a destination-side template? [guess: column mapping]
- Is AIS's CEP for this program NGCM/Pelatro, Braze, or both? The C1X brief treats Braze as undecided [read: line 33].
- Who owns the approval gate from `draft` to `ready` in production, AIS marketing or Deloitte? [guess: AIS marketing]

## Sources

Workspace (profile `fevm-nbo`): endpoints `cmm_campaign_orchestration_agent`, `cmm_nbo_scoring_agent`; UC models `ais_nbo_demo_catalog.ai.campaign_orchestration_agent`, `ais_nbo_demo_catalog.ai.nbo_scoring_agent`; tables `ai.campaign_orchestration_agent_payload`, `ai.nbo_scoring_agent_payload`, `curated.curated_nba_decision_log`, `true_gold.campaigns`, `true_gold.campaign_actions`; apps `cmm-nbo-demo`, `cmm-nbo-demo-v2`; `/Workspace/Users/deepak.jayakumaran@databricks.com/cmm-nbo-demo/README.md`.

Local: `/Users/deepak.jayakumaran/projects/_dbx-projects/cmm-nbo-demo/agents/campaign_orchestration/agent.py`, `.../uc_functions.sql`, `.../stages/campaign_agent.py`, `.../apps/nbo-demo-v2/app.yaml`, `.../apps/nbo-demo-v2/app/routers/agents.py`, `.../app/services/scoring_service.py`, `.../app/routers/pipeline.py`, `.../app/config.py`; `/Users/deepak.jayakumaran/projects/account-activities/ais/nbo-nrt-arch/AIS-Hyperpersonalization-Brain-Databricks-Native-POV.md`; `.../nbo-nrt-arch/AIS-Hyperpersonalization-Brain-Evidence-Register.md`; `.../nbo-nrt-arch/hyperpersonalization-assets/05-campaign-activation-flow.mmd`; `.../_misc/c1x-brief/C1X_Brief_for_Mishaal.md`; `.../_ais-proposal/AIS_Databricks_Terminology_Audit_2026.md`; `.../_ais-proposal/AIS_Databricks_Evidence_Ledger_v2.md`; `.../deloitte-hyperpersonalization-pursuit/HP-Brain-Capability-Glossary.md`; `/Users/deepak.jayakumaran/Notes/W/2026-07-21 AIS MIMO Tech Tracks.md`.

Web (fetched 2026-11-20): https://www.databricks.com/blog/introducing-customerlake-agentic-cdp ; https://www.databricks.com/dataaisummit/session/introducing-customerlake-campaign-agents ; https://community.databricks.com/t5/announcements/announcement-introducing-the-agentic-cdp-built-for-the-ai-era/td-p/162342 ; https://docs.databricks.com/aws/en/generative-ai/mcp/custom-mcp ; https://docs.databricks.com/aws/en/generative-ai/agent-bricks/multi-agent-supervisor ; https://docs.databricks.com/aws/en/genie-agents/
