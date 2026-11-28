# Live end-to-end walk of the deployed Campaign Studio

This proves the deployed app works the way a campaign manager uses it, against the real models, the curated NBO
tables and the Unity Catalog volume. Three checks run, in this order.

1. `scripts/ui_walk.mjs --live` drives the deployed app in headless Chrome at 1440x900, light then dark.
2. `volume_qa.py` lists the volume, downloads every rendered PNG and runs Brand QA on each one locally, independent of
   the UI's own badges.
3. `xlsx_check.py` opens the downloaded comm-plan workbook and compares every message with the plan JSON.

## 1. UI walk

```sh
cd <repo>
APP=https://ais-campaign-studio-7474658898925226.aws.databricksapps.com
TOKEN=$(databricks auth token --profile fevm-nbo | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
node scripts/ui_walk.mjs "$APP" /tmp/ais_live_e2e --live --themes light,dark --real-runs light \
  --expect-http '/api/plans/nbo-' --header "Authorization: Bearer $TOKEN" > /tmp/ais_live_e2e/walk.log 2>&1
```

`--header` reaches every request through CDP `Network.setExtraHTTPHeaders`. Chrome drops those headers when a document
request turns into a download (the xlsx link), so the walker also adds them to document requests through `Fetch`
interception. The token never reaches the report, the logs or the screenshots. A token from `databricks auth token`
lasts about an hour; the walk takes about 13 minutes.

In the light pass (`--real-runs light`) the walker:

- opens Campaigns, then Offer, and checks the offer tiles equal `GET /api/nbo/offers` (50 rows from the curated tables);
- drafts a brief from `--offer` (default "AIS Serenade Emerald", OFF-0005) and checks Facts asks for the USSD code and
  end date with the primary action disabled;
- names the draft `E2E test <UTC time> <offer>` through `POST /api/briefs` and reloads, because Facts has no campaign
  name field;
- types `*788*1061#`, sets the end date to launch + 30 days, then runs "Lock facts and compose" and samples the
  "Written n of 12" counter every second;
- on Journey, changes the plan price in the first message (499 to 459), checks the badge turns to an error naming 459,
  restores the text and checks the badge clears;
- on `--brief` (default `postpaid-seg3-399`), presses the Journey primary action ("Generate all visuals", or "Open the
  creatives" once every scene exists) and repaints every already painted tile from its panel, so all 20 scenes come
  from this run;
- waits for Brand QA on every tile (TH and EN render of each), screenshots the wall in TH and EN, opens one panel;
- on Launch pack, downloads the xlsx and the zip into `/tmp/ais_live_e2e/downloads/` and saves the 40 PNGs to
  `ais_nbo_demo_catalog.campaign_studio.assets/creatives/`;
- checks Runs, runs "Check sample creatives" on Brand QA (the summary must count exactly the rows returned), and opens the Cmd-K palette.

The dark pass walks the same screens on the data the light pass left, without new model runs, except the Journey edit
and revert, which re-validates without an LLM. Any console error or failed request outside `--expect-http` fails the
walk. The expected 404s are `GET /api/plans/<new draft>` before the first compose ("no plan yet").

Outputs: screenshots `/tmp/ais_live_e2e/1440x900_{light,dark}_NN_<step>.png`, `report.txt` (checks, contrast, CLS),
`live_results.json` (timings and counts below), `1440x900_light_ui_brand_qa.json` (every Brand QA finding the UI got).

## 2. Brand QA on the volume, outside the UI

`scripts/volume_qa.py` runs with the profile env:

```sh
DATABRICKS_CONFIG_PROFILE=fevm-nbo uv run python -I scripts/volume_qa.py "$PWD" "$APP" postpaid-seg3-399 /tmp/ais_live_e2e/volume_pngs
```

It exits 1 on any error-severity issue and writes `/tmp/ais_live_e2e/volume_qa.json`.


## 3. Workbook against the plan

`scripts/xlsx_check.py`:

```sh
DATABRICKS_CONFIG_PROFILE=fevm-nbo uv run python -I scripts/xlsx_check.py \
  /tmp/ais_live_e2e/downloads/postpaid-seg3-399_comm_plan.xlsx "$APP" postpaid-seg3-399
```

It checks the header block (campaign name, plan code, USSD), that every plan message has a row on the right sheet with
identical TH and EN header and body text and the same multiset of numbers, the MMS file names, no extra rows, and the
Validation sheet's pass flag per message. Changing one 399 to 389 in a copy of the workbook makes it report
`PNS-S1 Body EN: text differs` and the number mismatch.


## Measured results, 2026-11-20 (run 5, 23:11 to 23:24 UTC, after the trust, draft, date and judge fixes)

| Measure | Value |
|---|---|
| UI walk | passed, light and dark, 0 unexpected console errors (3 expected 404s for the new draft's plan) |
| Draft brief from OFF-0005 | 16.8 s, brief `nbo-off-0005-6b430d`, reloads from `GET /api/briefs` with status `draft` |
| Seeded `postpaid-seg3-399` Facts | "Offer ended on 9 Oct 2026 / 9 ต.ค. 2569. Set a new end date to compose.", primary disabled until a new date |
| Compose, click to plan saved | 102.8 s, counter 0, 6, 12 of 12 |
| Wrong price edit | 4 issues naming 459; the revert clears them and the judge line returns to its value before the edit |
| All 20 backgrounds | 323 s, 0 failed; Brand QA on 40 files done at 336.4 s, 20 of 20 checked |
| Save to Unity Catalog | 40 PNGs in 210 s |
| Dark pass launch pack (fresh session, no Brand QA run) | Save locked: "20 creatives have no Brand QA result" |
| Sample Brand QA | "20 postpaid samples checked · 20 with errors · 0 notes", 20 rows |
| Volume Brand QA, run locally | 40 PNGs (20 TH, 20 EN), 0 error issues, 0 warnings |
| Workbook check | 12 of 12 messages, 0 problems |

## Measured results, 2026-11-20 (run 4, 21:53 to 22:06 UTC)

| Measure | Value |
|---|---|
| UI walk | passed, light and dark, 0 unexpected console errors (2 expected 404s) |
| NBO offers shown | 50, equal to `GET /api/nbo/offers` |
| Draft brief from OFF-0005 | 14.3 s, brief `nbo-off-0005-1a31ec` |
| Compose, click to plan saved | 89.7 s (UI: "Finished in 1:30"), 12 of 12 messages, 0 repaired, 0 failed, judge 9.1 |
| Counter samples | 0, 2, 6, 11, 12 of 12 |
| Wrong price edit | 4 issues (F1 names "459 บ.", R3, two F2); after revert "All 8 facts verified" |
| All 20 backgrounds, click to last painted | 324.8 s, 0 failed (3 at a time) |
| Brand QA in the UI, 20 creatives x TH and EN | done 341.6 s after the paint click; 20 pass, 0 with issues, 40 files |
| Save to Unity Catalog | 40 PNGs in 222.4 s |
| Downloads | xlsx 15,741 bytes; zip 60,150,911 bytes, 40 PNGs |
| Deloitte samples QA | 32.2 s, 20 checked (the postpaid set), 20 with errors |
| Volume PNGs for postpaid-seg3-399 | 40 (20 TH, 20 EN), all written 22:01:49 UTC or later |
| Volume Brand QA, run locally | 40 pass, 0 error issues, 0 warnings |
| Workbook check | 12 of 12 messages (2 SMS, 4 MMS, 6 PNS), TH and EN, 0 problems |

Earlier runs on the same day: run 1 composed in 83.7 s and painted 20 scenes in 341.8 s (17 queued by "Generate all
visuals", 3 repainted), then failed on the xlsx download before the `Fetch` header fix. Runs 2 and 3 composed in
115.8 s and 109.8 s and stopped in the repaint loop, where clicks landed while the side panel was still sliding in;
the walker now waits for the slide to finish and checks each tile is queued.

## Proof runs

Run any proof or tracing check on a scratch brief drafted for the purpose, never on the seeded campaigns. A generate call replaces the whole plan for that brief. If a seeded plan is overwritten, `DESCRIBE HISTORY` on `comm_plans` and `creatives` and `RESTORE TABLE ... TO VERSION AS OF <n>` bring it back, then restart the app to clear its plan cache.
