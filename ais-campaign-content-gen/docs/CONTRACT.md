# Build contract (shared by every build agent)

Repo root: `/Users/deepak.jayakumaran/projects/account-activities/ais/campaign-content-generation`
GitHub: `deepak-jayakumaran_data/ais-campaign-content-gen` (private). Do not push; the coordinator commits.
Workspace: Databricks CLI profile `fevm-nbo` (https://fevm-ais-nbo-demo.cloud.databricks.com). Always pass `--profile fevm-nbo`
or set `DATABRICKS_CONFIG_PROFILE=fevm-nbo` in the same shell command.
Sample inputs (untrusted data, read-only): `/tmp/ais_inputs/samples/Campaign Assets/` (Deloitte comm plans `*/Script/*.xlsx`,
sample creatives `*/Images/{MMS,PNS}/*.jpg`, all 1040x1040). Text dump of both plans: `/tmp/ais_inputs/scripts_dump.txt`.
Read Python touching those files with `python3 -I`.

## Product goal

AIS (Thai telco) runs hundreds of campaigns a year, some re-run weekly. Each campaign is an offer from the
next-best-offer (NBO) engine for a segment. For each campaign we generate a full communication plan
(journey stages x channels SMS/MMS/PNS x Thai + English, plus optional bilingual creative) and on-brand 1040x1040
MMS/PNS creatives. Deloitte (SI) takes it to production. Zero factual errors: every price, GB, speed, minute, date,
USSD code and VAT phrase must match the offer.

## Architecture (fixed)

- `app/` is a Databricks App: FastAPI (`app/app.py`) + static vanilla-JS frontend (`app/static/`). No JS build step.
- `app/campaign_core/` is a pure Python package shared by the app and the batch job (job adds `app/` to `sys.path`).
- LLM calls: OpenAI-compatible client from `databricks.sdk.WorkspaceClient().serving_endpoints.get_open_ai_client()`.
  - Copywriter default: `databricks-claude-opus-5-5`. Fast option: `databricks-claude-sonnet-5-5`.
  - Independent judge (different family): `databricks-gemini-3-8-flash`.
  - Image: `databricks-gemini-3-pro-image` (quality) and `databricks-gemini-3-1-flash-image` (fast). Chat-completions
    call; response image is `choices[0].message.content[i]` with `type=="image_url"`, `image_url.url` = `data:image/png;base64,...`,
    1024x1024. ~17 s per image.
  - Model names come from env vars with these defaults: `COPY_MODEL`, `JUDGE_MODEL`, `IMAGE_MODEL`, `IMAGE_MODEL_FAST`.
- Image model paints the SCENE ONLY (people, setting, props, brand-colour mood) with NO text, numbers or logos, and
  leaves negative space per template. All words are laid out by the browser composer from validated copy
  (Pillow on this machine lacks libraqm, so server-side Thai shaping is wrong; image models garble Thai and prices).
- Storage: UC catalog `ais_nbo_demo_catalog`, schema `campaign_studio`; volume `ais_nbo_demo_catalog.campaign_studio.assets`
  (backgrounds under `backgrounds/`, final creatives under `creatives/`); Delta tables `campaign_briefs`, `comm_plans`
  (one row per message), `creatives`, `generation_log`. Writes go through the SQL Statement Execution API on a warehouse
  (`DATABRICKS_WAREHOUSE_ID`, default `cd0a61e991771eba`) and the Files API for the volume.
- Batch: Lakeflow Job runs `jobs/generate_campaigns.py` over every brief in `campaign_briefs` with `status='ready'`.
  It skips `generated` briefs and any brief that already has a plan unless `--force true`, which snapshots the old plan
  to `plan_history` first. MCP `generate_comm_plan` takes `replace` (default false) under the same rule as the REST route.
- Concurrent writes: every Delta write is a keyed MERGE/UPDATE/DELETE of absolute values, and `DeltaStore.query` retries
  Delta concurrency conflicts (`DELTA_CONCURRENT_*`, `Concurrent*Exception`, `DELTA_METADATA_CHANGED`) up to 6 attempts
  with full-jitter backoff. `set_rendered_path` sets `rendered_paths[language]` inside its one MERGE, so concurrent
  renders of one creative keep each other's languages.
- Deploy: Declarative Automation Bundle `databricks.yml` + `resources/*.yml` (app + job).

## Domain model (`app/campaign_core/models.py`, Pydantic v2). Other agents code against these names.

```python
Language = Literal["th", "en"]
CreativeLanguage = Literal["th", "en", "bilingual"]
Channel = Literal["SMS", "MMS", "PNS"]
VatMode = Literal["incl", "excl"]          # prepaid samples say (รวม VAT)/(incl. VAT); postpaid say (ไม่รวม VAT)/(excl. VAT)
ProductLine = Literal["prepaid", "postpaid"]
CtaStrength = Literal["soft", "medium", "urgent", "final"]

class DataTier(BaseModel):
    amount_gb: float | None          # None = unlimited
    speed: str                       # "5G max" | "15Mbps" | "1Mbps" ...

class Voice(BaseModel):
    all_networks_min: int | None = None        # total minutes to all networks (postpaid: 100, 200)
    per_call_cap_min: int | None = None        # "up to 15min/call"
    onnet_free_24h: bool = False               # "free AIS calls 24hrs"
    onnet_per_call_cap_min: int | None = None  # "(30mins/time)"
    excess_rate_thb_per_min: float | None = None  # 0.99

class Freebie(BaseModel):
    kind: Literal["data", "content"]
    name_en: str                     # "3GB high-speed data" / "ReelShort"
    name_th: str
    data_gb: float | None = None
    validity_days: int | None = None
    validity_hours: int | None = None
    free_months: int | None = None
    price_after_thb: float | None = None       # 39 (per month from month free_months+1)

class Offer(BaseModel):
    offer_id: str                    # NBO offering id or plan code
    plan_code: str                   # "5G_MaxSpeed399_100Min20GB1Mbps_SWifi_CVM"
    plan_name_en: str                # "5G Fixxy" / "5G" (as it should appear in copy)
    plan_name_th: str
    product_line: ProductLine
    current_price_thb: float | None  # customer's current plan price
    target_price_thb: float
    vat_mode: VatMode
    data_tiers: list[DataTier]
    voice: Voice
    freebies: list[Freebie]
    activation_next_billing_cycle: bool   # postpaid True: freebie + plan start together next bill cycle
    ussd: str | None                 # "*788*1061#"
    action_link: str | None
    offer_end_date: date             # Gregorian; copy shows BE in TH ("9 ต.ค. 2569") and CE in EN ("9 Oct 2026")
    no_sim_change: bool = True
    @property price_delta_thb -> float | None   # target - current

class Stage(BaseModel):
    key: str                 # "S1".."S7"
    send_offset: str         # "D0" | "D1" | "D1+5" ...
    tone: str                # "Gift-led offer", "Playful prompt", "Urgency - final call"
    objective: str
    cta_strength: CtaStrength
    channels: list[Channel]

class CampaignBrief(BaseModel):
    brief_id: str
    campaign_name: str
    segment_name: str        # "Segment 3 | THB 299 | 4G Fixed Speed UL 1-20Mbps"
    segment_description: str
    launch_date: date
    offer: Offer
    stages: list[Stage]
    creative_languages: list[CreativeLanguage] = ["th", "en"]
    brand_notes: str = ""
    status: Literal["draft", "ready", "generated"] = "ready"

class MessageCopy(BaseModel):
    message_id: str          # "{channel}-{stage.key}" e.g. "MMS-S3"
    channel: Channel
    stage_key: str
    send_offset: str
    tone: str
    header_th: str | None    # None for SMS
    body_th: str
    header_en: str | None
    body_en: str

class CreativeCopy(BaseModel):          # text blocks the composer lays out; one per language
    language: Language
    headline: str            # "สัมผัสประสบการณ์ ที่ดียิ่งขึ้นกับ 5G" / "Unlock"
    subheadline: str         # "ฟรี เน็ตความเร็วสูง" / "your phone's 5G potential."
    hero_value: str          # "3GB"
    hero_unit: str           # "30 วัน" / "30 days"
    badge: str               # "เมื่ออัปแพ็กเกจหลัก" / "exclusively for you"
    price_main: str          # "เพิ่มเพียง 100 บ." / "For an extra 100 THB"
    price_sub: str           # "เป็น 399 บ./เดือน (ไม่รวม VAT)" / "to 399 THB/month (excl. VAT)"
    benefit_main: str        # "เน็ต 5G เต็มสปีด 20GB"
    benefit_sub: str         # "จากนั้น 1Mbps โทร 100 นาที"
    footer: str              # "รับสิทธิ์ภายใน 9 ต.ค. 2569" / "Offer ends 9 Oct 2026"
    cta: str                 # MMS: "กด *788*1061#"; PNS: "กดเลย" / "CLICK"

class Template = Literal["hero_stat", "lifestyle"]
class Theme = Literal["sky", "urban", "lush"]

class Creative(BaseModel):
    creative_id: str
    brief_id: str
    message_id: str          # MMS-S3 / PNS-S4
    channel: Literal["MMS", "PNS"]
    variant: int             # V1..Vn
    template: Template
    theme: Theme
    copy_th: CreativeCopy | None
    copy_en: CreativeCopy | None
    background_path: str | None   # volume path
    scene_prompt: str
    file_stem: str           # "{channel}_{plan_code}_V{variant}" ; composer appends _TH/_EN/_BI

class Issue(BaseModel):
    severity: Literal["error", "warning", "info"]
    rule: str                # "R1".."R9" = Deloitte element checklist; "F*" = fact checks; "J" = judge
    message: str
    field: str | None = None
    language: Language | None = None

class ValidationReport(BaseModel):
    passed: bool             # no error-severity issues
    issues: list[Issue]
    judge_score: float | None = None   # 0-10, only while the text is the text the judge scored
    judge_notes: str | None = None
    judged: Judgement | None = None    # {text, score, notes}: the last verdict, kept across hand edits

class Usage(BaseModel):
    calls: int
    prompt_tokens: int
    completion_tokens: int

class CommPlan(BaseModel):
    brief_id: str
    messages: list[MessageCopy]
    reports: dict[str, ValidationReport]   # by message_id, by creative_id, and "PLAN" for plan-level checks
    creatives: list[Creative]
    model: str
    generated_at: datetime
    usage: Usage | None = None             # LLM calls and tokens of the generation; set on the run result and in
                                           # generation_log detail, null on plans loaded back from Delta
```

Every report key survives save and load. In Delta, `comm_plans` holds one row per message (payload + report) and one
payload-less row per other report key (`PLAN`, creative ids) with `message_id` set to that key.

## Deloitte element checklist (validator rules R1-R9, from the comm plans)

R1 personalised/exclusivity opener near start of body (พิเศษเฉพาะคุณ / Exclusively for you; warning if missing).
R2 freebie stated before the paid upgrade. R3 main offer states price, data tiers incl. throttled speed after allowance,
voice. R4 price-delta framing (เพิ่มเพียง X บ. / just THB X more) when current price known (warning if absent; required in
at least one stage). R5 VAT phrase immediately beside every price point, matching `vat_mode`. R6 when
`activation_next_billing_cycle`, say freebie and plan start together next billing cycle; never imply instant.
R7 end date: TH in Buddhist Era `D MMM_TH YYYY+543` (ม.ค. ก.พ. มี.ค. เม.ย. พ.ค. มิ.ย. ก.ค. ส.ค. ก.ย. ต.ค. พ.ย. ธ.ค.), EN `D Mon YYYY`;
may be dropped only on the final-call stage; an end date before `launch_date` is a `PLAN` error. R8 CTA tone escalates soft -> urgent by `cta_strength`; SMS/MMS CTA uses USSD,
PNS uses tap wording. R9 TH and EN versions exist for every message and match in meaning and in every number.
Fact checks F*: every number in copy (prices, GB, Mbps, minutes, days, months, dates, USSD, links) must be derivable
from the Offer; no invented benefits; EN and TH number multisets match.

## Seed data

`data/sample_briefs.json`: the 3 Deloitte campaigns (prepaid Segment 1 THB150->220, postpaid Segment 2 399->499 Fixxy,
postpaid Segment 3 299->399) encoded as `CampaignBrief`, with stages copied from the plans. The Deloitte-approved copy
is the golden set in `data/golden_messages.json` (list of `MessageCopy` with `brief_id`).

## HTTP API (FastAPI in `app/app.py`, consumed by `app/static/app.js`)

Slow operations (LLM, image) return `{"run_id": str}` immediately and run in a background thread. Poll
`GET /api/runs/{run_id}` -> `{"run_id", "status": "queued|running|done|error", "progress": str, "result": any, "error": str|null}`.

`progress` of a `generate_plan` run goes through these exact strings, in order (the UI parses them):
`Writing {j} channel journeys and {c} creative sets with {model}`; then once per finished message
`Wrote {message_id} · {n} of {total} messages written, {repaired} repaired, {failed} failed`; then
`Writing creative copy`, `Judging the plan`, `Polishing {k} messages` (0 to 2 times), `Saving plan`.

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/health` | | `{"ok": true, "models": {...}, "storage", "modules": {name: bool}, "tracing": {enabled, ok, experiment_id, destination, last_export_ok_at, last_export_error, last_export_error_at, error_count}}`. `tracing` counts every failed trace export of this process (mlflow only logs them); `ok` is false while the newest export attempt failed |
| GET | `/api/runs?brief_id=&limit=50` | | newest first: `[{run_id, kind, brief_id, status, started_at, finished_at, duration_s, model, usage: {calls, prompt_tokens, completion_tokens} \| null}]`, this replica's runs merged with `generation_log` (other replicas, restarts, batch job) |
| GET | `/api/briefs` | | `CampaignBrief[]` |
| GET | `/api/briefs/{brief_id}` | | `CampaignBrief` |
| POST | `/api/briefs` | `CampaignBrief` | `CampaignBrief` (upsert) |
| GET | `/api/nbo/offers?limit=50` | | `[{offering_id, offering_name, product_type, list_price, currency, description, data_gb, top_segments: [str], ranked_customers: int}]` |
| POST | `/api/nbo/draft-brief` | `{"offering_id", "segment"?, "launch_date"?}` | `{"run_id"}` -> result `CampaignBrief`, saved with status `draft` before the run finishes (the MCP `draft_brief` tool calls this handler) |
| POST | `/api/plans/generate` | `{"brief_id", "model"?, "with_judge"?: true, "rerun"?: false, "replace"?: false}` | `{"run_id"}` -> result `CommPlan`. 409 `{"detail": {"message", "replaces": {messages, creatives, painted, generated_at}}}` when the brief already has a plan and `replace` is not true; nothing runs. With `replace`, the old plan is written to `plan_history/{brief_id}/{generated_at}-{digest}.json` on the volume before the new plan is saved, and a failed snapshot saves nothing |
| GET | `/api/plans/{brief_id}/history` | | replaced plans, newest first: `[{path, snapshot_at, model, messages, creatives, painted, generated_at}]`; `GET /api/assets?path=` returns `{snapshot_at, summary, plan: CommPlan}`. 404 for an unknown brief |
| GET | `/api/plans/{brief_id}` | | latest `CommPlan` or 404 |
| POST | `/api/messages/regenerate` | `{"brief_id", "message_id", "feedback", "keep_if_better"?: false}` | `{"run_id"}` -> result `{"saved": bool, "message": MessageCopy, "report": ValidationReport}`. Without `keep_if_better` the rewrite is always saved. With it, the rewrite is saved only if it passes validation and its judge score is >= the stored one, and the result adds `reason` and `current_score` |
| PUT | `/api/plans/{brief_id}/messages/{message_id}` | `MessageCopy` | `{"message": MessageCopy, "report": ValidationReport}`; deterministic revalidation (no judge), saves message, report and the `PLAN` report. The last judge verdict travels in `report.judged`; when the saved text equals `judged.text`, `judge_score` and `judge_notes` come back. 404 if the plan has no such message |
| POST | `/api/validate` | `{"brief_id", "message": MessageCopy, "with_judge"?: false}` | `ValidationReport` |
| PUT | `/api/creatives/{creative_id}` | `Creative` | `Creative`; saves it into the plan and revalidates its copy (report under `reports[creative_id]`) and the `PLAN` report |
| POST | `/api/creatives/{creative_id}/background` | `{"fast"?: false, "art_direction"?: str}` | `{"run_id"}` -> result `Creative` |
| GET | `/api/assets?path=<volume path>` | | image bytes |
| POST | `/api/creatives/{creative_id}/render` | `{"language": "th"\|"en"\|"bilingual", "png_base64"}` | `{"path"}` |
| GET | `/api/plans/{brief_id}/export.xlsx` | | workbook in the Deloitte comm-plan layout |

## Richer scope (added after full review of the Deloitte inputs, read this)

Evidence: all 32 sample creatives (contact sheet `/tmp/ais_inputs/contact.jpg`), the AIS reviewer threaded comments in the prepaid
workbook, and the embedded legacy example image `/tmp/ais_inputs/xlsx_media/x2/xl/media/image1.png`.

1. Variants: Deloitte ships V1..V7 per channel and every creative in TH and EN. Generate `variants_per_message` (default 2) creative
   concepts per MMS/PNS message, each with a different concept + layout family.
2. Concept library keyed by stage tone (from the samples): gift-led -> glowing neon-green gift box hero object (no person) or girl on
   clouds; playful prompt -> girl reaching hand toward camera on white studio; device/unlock -> urban fisheye dancer with headphones;
   playful imagery/streaming -> commuter on BTS train watching vertical series, pastel glam with hair rollers; value/price -> lush green
   set-design room selfie; urgency days-left -> blue-sky selfie with floating bubbles; final call/final day -> girl with magnifying glass
   and alarm-clock phone, balloons release; speed -> scooter rider with oversized phone. Floating 3D social bubbles are allowed only as
   generic unbranded glossy spheres (no third-party logos).
3. Layout families (`Template`): `hero_stat`, `lifestyle` (pastel pill + freebie card), `gift_card` (hero object left, white rounded
   card on the right with giant "3GB / 30 days"), `phone_hero` (oversized phone in hand carries "5G เต็มสปีด"). Themes:
   sky, urban, lush, neon, cyber, pastel, studio.
4. AIS reviewer rules (from threaded comments, apply to TH and EN): R10 when the freebie is already granted (prepaid D0 free trial),
   say it has been given/activated for the customer, never frame it as something to buy. R11 content subscriptions with a trial
   (ReelShort 3 months then 39 THB/month) must disclose the month-4 charge and that the customer can cancel later.
   R12 English spelling/grammar (samples contain "Hight-speed"). R13 creative/plan consistency: on-image numbers and dates must equal
   the plan (samples show "3 days" vs 30 days, 25GB/300 mins vs 20GB/100 mins, 29 Sep vs 9 Oct).
5. Hyper-personalisation: the program is "AIS Hyper Personalization". Copy supports merge tags for per-customer fields
   (`{{first_name}}`, `{{current_plan_price}}`) rendered at send time, and micro-segment variants (`audience_variant`) from NBO
   attributes (`lifecycle_stage`, `gamer_segment` in curated.nbo_rankings).
6. Weekly re-runs: when a brief is regenerated, pass prior messages and require fresh openers/concepts (no repeated headline).
7. Creative QA: a vision model extracts on-image text from any uploaded creative (agency or generated), then the validator checks it
   against the offer (`CreativeQAFinding`). Run it over all 32 Deloitte samples as a showcase.

New API routes: `POST /api/qa/creative` (multipart file + brief_id) -> `{"run_id"}` -> `CreativeQAFinding`;
`POST /api/qa/samples` {"brief_id"} -> `{"run_id"}` -> `CreativeQAFinding[]` over the bundled samples.
