# Campaign Studio v2 contract (shared by every v2 agent)

Repo: /Users/deepak.jayakumaran/projects/account-activities/ais/campaign-content-generation (main). Live app:
https://ais-campaign-studio-7474658898925226.aws.databricksapps.com, workspace profile `fevm-nbo`, catalog
`ais_nbo_demo_catalog`, schema `campaign_studio`, warehouse `cd0a61e991771eba`. Inputs:
- User asks (v2): clear lifecycle; offers arrive as a big Excel from the AIS product catalog (Comviva-like), per
  granular or broad segment; real AIS logo; Deloitte improvement list; custom image references (blend with the house
  style, or supersede the scene); add Lakeflow, Unity Catalog, Lakebase, ML/GenAI, Genie Agent.
- Deloitte improvement list (12 rows): /tmp/ais_fb/fb.xlsx, full text /tmp/ais_fb/full.txt (read both).
- Existing contracts: docs/CONTRACT.md, docs/UX_FLOW.md, docs/ARCHITECTURE.md.

## Rules for every agent
- Touch ONLY the files you own (table below). New backend routes go in a NEW module `app/routes_<area>.py` exposing
  `router = APIRouter()`; do not edit `app/app.py` (the coordinator adds `app.include_router(...)`). Inside handlers,
  import app helpers lazily (`import app as main` inside the function) to avoid import cycles.
- Never call POST /api/plans/generate or the batch job on the seeded briefs (postpaid-seg3-399, prepaid-seg1-220,
  postpaid-seg2-fixxy499, and their -rerun-20261123 copies). Use scratch briefs and delete them afterwards.
- Do not deploy the app (`databricks bundle run`/`apps deploy`). Only the Data agent runs `databricks bundle deploy`
  (it does not restart the app). Others verify locally (`uv run pytest -q`, local uvicorn with STORAGE=local, or
  STORAGE=delta against the real tables for read paths).
- Tests: add behavioural tests for what you build; `uv run pytest -q` must stay green.
- UI: vanilla JS, no build, no CDN. Follow the existing Vercel/Linear style in app/static/styles.css.
- Writing rules for any prose: /Users/deepak.jayakumaran/.claude/CLAUDE.md (no em dashes, no banned words).

## File ownership
| Agent | Owns |
|---|---|
| Data (Lakeflow + UC) | `pipelines/**`, `resources/pipeline.yml`, `scripts/gen_offer_catalog.py`, `data/catalog/**`, `scripts/setup_governance.sql`, `docs/DATA_PLATFORM.md` |
| Lakebase | `app/campaign_core/lakebase.py`, `app/routes_workflow.py`, `scripts/setup_lakebase.py`, `resources/app.yml`, `app/requirements.txt` (additions only), `tests/test_workflow.py` |
| Genie | `app/routes_genie.py`, `scripts/setup_genie.py`, `tests/test_genie.py` |
| Copy + guardrails | `app/campaign_core/{validator,prompts,copywriter,pipeline,facts,guardrails}.py`, `app/routes_copy.py`, `data/guardrails.json`, `tests/test_validator.py`, `tests/test_guardrails.py` |
| Creative | `app/static/composer.js`, `app/static/brand/**`, `app/static/views/creatives.js`, `app/static/views/styles.js`, `app/campaign_core/{art_direction,image_gen,style_kit}.py`, `app/routes_creative.py`, `tests/test_creative.py` |
| Import + lifecycle | `app/campaign_core/models.py` (lifecycle only), `app/campaign_core/offers.py`, `app/routes_offers.py`, `app/static/views/{offer,overview,facts}.js`, `app/static/format.js`, `tests/test_offers.py`, `docs/LIFECYCLE.md` |
| UI shell + review | `app/static/{app.js,index.html,styles.css,labels.js,palette.js,store.js,api.js,mock.js}`, `app/static/views/{launch,journey,ask,review,common,runs,qa,compose}.js`, `app/static/fixtures/**` |

## Shared shapes and routes (code against these names)

Lifecycle (replaces draft/ready/generated). `CampaignStatus = Literal["imported","needs_facts","ready","in_review",
"approved","exported"]`. Meaning: imported = created from a catalog offer row, facts not yet confirmed; needs_facts =
a required fact is missing (USSD, end date in the future, price); ready = facts locked, can compose; in_review = a plan
exists, checks shown, awaiting approval; approved = every check passes, or a reviewer approved with an override
reason; exported = launch pack downloaded or saved. Legacy values map: draft -> needs_facts, ready -> ready,
generated -> in_review. Display labels: Imported, Needs facts, Ready to compose, In review, Approved, Exported.

Offer catalog row (gold table `ais_nbo_demo_catalog.campaign_studio.gold_campaign_offers`, one row per offer x
segment): `offer_code, package_name_en, package_name_th, product_line(prepaid|postpaid), current_price_thb,
target_price_thb, vat_mode(incl|excl), data_tiers_json, voice_json, freebies_json, validity_days, ussd, action_link,
segment_code, segment_name, segment_description, segment_size, granularity(micro|broad), channels(array), launch_date,
offer_end_date, priority, source_file, ingested_at, quality_issues(array<string>)`.

Routes (each new module owns its routes):
- Offers (Import agent): `POST /api/offers/import` (multipart xlsx/csv; writes to volume `offer_drops/`, triggers the
  pipeline update, returns `{run_id}`), `GET /api/offers?segment=&q=&limit=` (gold rows), `POST /api/offers/to-briefs`
  `{offer_keys:[{offer_code,segment_code}]}` -> creates briefs deterministically (no LLM for structured columns),
  status `imported` or `needs_facts`.
- Workflow (Lakebase agent): `GET/POST /api/campaigns/{brief_id}/comments`, `POST /api/campaigns/{brief_id}/status`
  `{status, reason?}` (approve requires zero errors or an override reason), `GET /api/campaigns/{brief_id}/history`
  (versions + status changes + who/when), `GET/PUT /api/config/guardrails` (prohibited words, SMS length targets),
  `GET/POST /api/style-kits`, `POST /api/campaigns/{brief_id}/results` (performance metrics), all stored in Lakebase.
- Genie (Genie agent): `POST /api/genie/ask {question, conversation_id?}` -> `{run_id}` -> `{answer_text, sql,
  columns, rows, conversation_id}`; `GET /api/genie/space` -> `{space_id, url}`.
- Copy (Copy agent): `POST /api/creatives/{creative_id}/regenerate-field {field, language, note?}` -> new value +
  report, other fields untouched. Guardrails config shape `{prohibited_terms:[{term, reason, severity}],
  sms_length:{th:{min:50,max:70}, en:{min:100,max:120}}, channel_mandatory_facts:{SMS:[...],MMS:[...],PNS:[...]}}`.
- Creative (Creative agent): `GET /api/placements` (channel sizes), `POST /api/creatives/{creative_id}/background`
  gains `{reference_kit_id?, mode: "house"|"blend"|"supersede"}`; `POST /api/style-kits/analyze` (multipart images ->
  vision-extracted style descriptors); `GET /api/creatives/{creative_id}/package` (zip of named components:
  background.png, headline.txt, body.txt, cta.txt, logo.png, disclaimer.txt, manifest.json, one PNG per placement).
