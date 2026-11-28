# AIS Campaign Studio: UI critique

Reviewer: independent, did not build this UI. Evidence: `/tmp/ais_ui_final_shots/{mock,mock_1920,live}` (opened at full size, creatives cropped and zoomed 2x) and `app/static/`.

Count: 2 blocker, 14 major, 11 minor (27 findings). Highest impact first.

Paths below are relative to `app/static/`. Shot names drop the `/tmp/ais_ui_final_shots/` prefix.

---

## Blockers

### 1. [blocker] The campaign has four different names, and the breadcrumb shows the wrong price
- Where: `mock/1440x900_light_01_campaigns.png` (row "5G 399 THB"), `..._02_offer.png` (tile "5G Max Speed 399 100Min 20GB 1Mbps"), every flow screen breadcrumb ("Segment 3 | THB 299 | 4G Fixed Speed UL 1-20Mbps"), `..._16_runs.png` ("Segment 3"). Code: `app.js:100` (`brief.segment_name`), `views/overview.js:30` (`plan_name_en`), `app.js:216`.
- Problem: one campaign is called "5G 399 THB", "5G Max Speed 399 100Min 20GB 1Mbps", "Segment 3 | THB 299 | ..." and "Segment 3". The breadcrumb, which is the page title on all six steps, shows the segment's current plan, so it says "THB 299" on a campaign that sells a 399 THB plan. A CVM manager reading the header gets the price wrong.
- Fix: define one display name, `{plan_name_en} · {target_price_thb} THB` (for example "5G Max Speed 399 · 399 THB"), and use it in the breadcrumb, campaigns table, palette, runs, activity and the launch-pack subtitle. Show the segment as secondary muted text after it: `<b>5G Max Speed 399 · 399 THB</b> <span class="muted">Segment 3</span>`. Move the brief id into a copy-on-click tooltip.

### 2. [blocker] The offer picker contradicts the offer name
- Where: `mock/1440x900_light_02_offer.png`, middle tile. The title says "5G Fixxy 499 20GB UL AIS24hrs" and the headline figure says "85GB data". Code: `views/offer.js:30`.
- Problem: the product sells fact-checking, and its first screen shows two data numbers that disagree. 85GB is 15GB + 70GB summed, while the name says 20GB.
- Fix: never show a summed number as one big figure. Render `15GB 5G + 70GB` with the label "data, 2 tiers", or show only the tier-1 figure with the label "5G max speed data". Add a test asserting that the headline figure appears in, or is derived from, the description fields.

---

## Major

### 3. [major] Demo and vendor labels visible in a tool for AIS staff
- Where: nav "fevm-nbo · mock data" (all mock shots, `app.js:382`); "Run id mock-2" (`..._04_compose_running.png`); run ids "mock-62" (`..._16_runs.png`); disabled "Needs the backend" button (`..._12_launch.png`, `views/launch.js:106`); "Check the 32 Deloitte samples" (`..._19_brand_qa.png`, `views/qa.js:61`); "Deloitte layout" (`views/launch.js:105`, also in live).
- Fix: in mock mode, replace the workspace text with one amber pill "Demo data" (`--warn-bg` / `--warn`) and drop "mock" from every id (generate `run_` + 8 hex characters, as live does with `16c019c0234f`). Hide the workbook row in mock instead of showing a dead button. Copy: "Check sample creatives (32)" and "AIS comm plan layout, one row per message, TH and EN."

### 4. [major] The price change is drawn as a discount
- Where: `mock/1440x900_light_03_facts_missing.png`, Offer card, top right: ~~299 THB~~ → 399 THB, "+100 THB a month" in green. `styles.css:300` (`text-decoration: line-through`), `:303` (accent colour).
- Problem: strikethrough plus green means "price cut" on every e-commerce site. This is an upsell of +100 THB. The tool exists to keep price framing correct.
- Fix: remove the `line-through`. Render `299 → 399 THB/month` with `.from { color: var(--text-2) }` and the delta `+100 THB/month` in `--text-2`, not `--accent`.

### 5. [major] On the Journey step the message is below the fold
- Where: `mock/1440x900_light_06_journey.png` and `1280x800_light_06_journey.png`. The phones start at y=552 of 900 (y=552 of 800 at 1280), and the action bar cuts the SMS bubble after about 6 lines. At 1280x800 you see two lines of the message. The thing you review and edit is the least visible element on the screen.
- Fix: (a) move "Plan-wide checks passed" into the page head as a pill next to the TH/EN toggle, and its detail into a tooltip (saves 62px). (b) Shrink the strip: `.strip-stop { padding: 8px 12px }`, put tone and channels on one line (saves about 24px). (c) Merge the "D1 Gift-led offer / Lead with..." stage head into the selected strip cell (saves 50px). (d) `.phone { height: clamp(440px, calc(100vh - 380px), 560px) }`. Target: the top of the bubble at y≤400 on 1440x900.

### 6. [major] Orange stage dots have no meaning on screen and contradict "12 of 12 pass"
- Where: `mock/1440x900_light_06_journey.png`. The dots on D1+5, D1+15 and D1+20 are orange while the banner says "Plan-wide checks passed" and the footer says "12 of 12 messages pass every check." `views/journey.js:68`, `styles.css:419-421`.
- Problem: the orange only lives in an `aria-label` ("has notes"). Sighted users see a warning colour with no explanation, next to copy saying everything passed.
- Fix: replace the dot with visible text in the cell's top-right, `1 note` in `--warn` at `--fs-2xs`. Keep the dot for errors only, with the text `1 error`. Footer: "12 of 12 messages pass. 3 have notes."

### 7. [major] The Compose screen spreads one job across five blocks, with an empty placeholder card among them
- Where: `mock/1440x900_light_04_compose_running.png`, `live/1440x900_light_05_live_compose_writing.png`. The blocks are the run card, a dashed "Plan summary" full of em-dash placeholders, the pipeline row, the stage tiles and the run log. The log, the one live-updating thing, is pushed below the fold at y=750. "Composing" appears twice (pill and button).
- Fix: don't render Plan summary until the plan is saved (`views/compose.js:155`). Put the five pipeline steps inside the run card as one row under the progress bar. Move the run log directly under the run card with `height: 240px`. Replace the action-bar button with the text "Composing… 6 of 12" plus a secondary "Open runs" button, so the spinner shows once.

### 8. [major] One concept has five names: visuals, scenes, backgrounds, creatives, variants
- Where: Journey CTA "Generate all visuals" (`views/journey.js:164`), hint "paint 20 creative scenes and print the copy on them", step "Creatives", runs filter "Background" (`..._16_runs.png`), launch "20 with painted scenes", panel title "Variant 1".
- Fix: "creative" means the finished file and "scene" means the painted image. CTA: "Generate 20 creatives". Hint: "Next: paint a scene for each of the 20 creatives and typeset the checked copy on it." Runs filter: "Scene". Panel title: see finding 10.

### 9. [major] The creative wall wastes over half the width, and its tiles are too small to read
- Where: `mock/1440x900_light_10_creatives.png` (D1 uses 416px of 1280px), `mock_1920/1920x1080_light_10_creatives.png` (4 tiles in a 1280 container, a third of it empty). `styles.css:517` `minmax(192px, 1fr)` with `auto-fill`. At 198px the fine print, end date and USSD on the creative are illegible, so you can't review a creative from the wall.
- Fix: give each stage a left label column so stages read as a timeline and empty space shrinks: `.wall-group { display:grid; grid-template-columns: 160px 1fr; gap: 16px; align-items:start }` (stage day and tone stacked in the 160px column, no full-width rule). `.wall-row { grid-template-columns: repeat(auto-fill, 248px) }`. At 1440 that fits four 248px tiles per stage row, at 1920 the same tiles with room to spare, and tiles are 25% larger.

### 10. [major] The creative side panel has two checks with near-identical names and the wrong title
- Where: `mock/1440x900_light_11_creative_panel.png`. "Brand QA on the printed image / On-image text verified" sits above "On-image copy check / Copy matches the offer". The panel title is "Variant 1" while the tile says "Cyber cubes". `views/creatives.js:197`.
- Fix: merge them into one block titled "On-image text", with the line "Matches the offer · read back from the image" and a `<details>` "Text read from the image". Panel header: eyebrow `PNS · D1 · V1`, h2 `Cyber cubes`.

### 11. [major] The art-direction placeholder reads like a saved value
- Where: `..._11_creative_panel.png`, "Art direction note" shows "golden hour, pink hoodie" on a neon cyber-cubes scene. `views/creatives.js:139`.
- Problem: in the screenshot the placeholder is indistinguishable from entered text, and it describes a different scene, so it looks like a bug or someone else's note.
- Fix: label "Art direction (optional)", placeholder `e.g. more contrast, fewer cubes`, and set the placeholder colour to `--text-3` at 400 weight. Better: build the placeholder from the scene name ("e.g. tighter crop on the cubes").

### 12. [major] Activity drawer: five identical rows, filenames cut at the part that differs, engineering copy
- Where: `mock/1440x900_light_13_activity.png`. Five "Brand QA / Done / 20 Nov, 03:53 0:03 / PNS_5G_MaxSpeed399_100Min20GB1Mbps_SWifi_CVM…" rows. The suffix that tells them apart (`_V1_TH`) is truncated away. The footer reads "This replica's runs, merged with the generation log from other replicas, restarts and the batch job." (`views/runs.js:20`).
- Fix: label each row from the creative, not the file: `Brand QA · PNS D1 V1 TH`. Collapse consecutive same-kind runs into one row: "Brand QA × 20 · 20 passed · 0:58". If a filename must show, middle-truncate it (`PNS_5G_MaxSp…_V1_TH.png`). Footer: "Runs for this campaign, including batch jobs."

### 13. [major] The Runs table is a third as dense as Linear or Vercel
- Where: `mock/1440x900_light_16_runs.png`. Rows are 66px with two-line cells, so 10 rows fill the screen. "Done" is a bordered pill on every row. The Tokens column is "–" in all 10 visible rows. The target is end-truncated, so every row reads "PNS_5G_MaxSpeed399_100Min20GB…". There is no pagination across 62 runs. `styles.css:228`.
- Fix: `.runs-table td { padding: 6px 12px; height: 40px; white-space: nowrap }`. One line per row: move the run id and brief id into the row `title` tooltip and show the campaign display name from finding 1. Show status as a dot only, using a pill for running or error. Hide Tokens when every visible row is null. Middle-truncate the target. Add "Show 50 more" at the bottom. Target: 18 rows visible at 900px.

### 14. [major] The live error state is raw, narrow and contradicted by the footer
- Where: `live/1440x900_light_01_live_offers_error_state.png`. The text says "The offer table could not be read: Internal Server Error" inside a 416px card that sits in grid column 1 with two empty columns beside it. The footer still says "Select an offer to continue."
- Fix: `.offer-grid > .empty { grid-column: 1 / -1 }`. Copy: title "Couldn't load this month's NBO offers", body "The offer table returned HTTP 500. Nothing was changed." Buttons: primary "Try again", secondary "View runs". Footer hint: "Offers failed to load." Apply the same pattern (full width, status code, what was not affected) to every `empty()` error.

### 15. [major] Brand QA uses unstyled native controls and gets the counts wrong
- Where: `mock/1440x900_light_19_brand_qa.png`. The browser-default "Choose file / No file chosen" and a native `<select>` look different from the Facts select. The result column says "1 errors" (`views/qa.js:32`). Row 1 says "2 errors" but shows 3 cards, one amber, and the note is counted nowhere.
- Fix: replace the file input with a 120px dashed drop zone, `border: 1px dashed var(--border-strong); border-radius: var(--r-lg)`, text "Drop a PNG or JPEG, or browse". Reuse the Facts select component. Copy: `${n === 1 ? "1 error" : `${n} errors`}` plus ` · 1 note` when warnings exist. Summary line: "6 checked · 6 with errors · 4 notes".

### 16. [major] Keyboard flow stops at the step level
- Where: `views/journey.js:26` (`role="tablist"` with no arrow-key handler), `views/offer.js:11` (`role="radiogroup"` with no arrow handler), `views/creatives.js:214` (panel only handles Escape), `app.js:258-271`.
- Problem: you can jump between steps with 1-6, but inside a step you can't arrow through stages, offers or creatives. ARIA tablist and radiogroup promise arrow keys to screen-reader users and don't deliver. Single-key `t` flips the theme on a stray keystroke, and no shortcut sheet exists.
- Fix: add ←/→ (and Home/End) on the stage strip and offer grid with roving tabindex, reusing the handler in `views/common.js:18`. In the creative panel, J/K or ←/→ moves to the previous or next tile without closing. Add `?` to open a shortcut sheet listing the existing keys. Move theme to the palette only, or use `Shift+T`.

---

## Minor

### 17. [minor] Three numbering schemes for one stage
- Where: Facts journey table uses `S1..S6` plus `D1..D1+25` (`..._03_facts_missing.png`). The strip uses `D1`. Message ids use `SMS-S1`, and the label reads "SMS SMS-S1" (`..._06_journey.png`).
- Fix: D-day is the user-facing id. Drop the S column from the Facts table. Change the channel label to `SMS` only, and put the message id in a tooltip.

### 18. [minor] The Facts footer repeats the banner word for word
- Where: `..._03_facts_missing.png`, footer "2 facts to fix before composing: NBO drafts leave the USSD code blank; NBO drafts guess 28 days after launch."
- Fix: footer "Fix 2 facts to compose: USSD code, End date." The banner already gives the reasons.

### 19. [minor] Campaigns table: wrapping, unstable order, misleading row action
- Where: `..._01_campaigns.png`. The segment wraps mid-token ("1-" / "20Mbps"). The relative time is monospace with a space ("1 h ago"). Row 3's channel order is "MMS SMS PNS" while the other rows say "SMS PNS MMS". "Re-run this week" is a bordered button on every row and only navigates to Facts (`views/overview.js:38`).
- Fix: `.seg-cell { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 280px }`. Render time in sans as "1h ago" with the absolute time in `title`. Sort channels in a fixed order: SMS, MMS, PNS. Show the row action on row hover or focus only, labelled "Re-run…".

### 20. [minor] Launch pack paths break mid-word
- Where: `..._12_launch.png`, ".../assets/creative" / "s/" and "..._CVM_V1_T" / "H.png". `styles.css:603` `overflow-wrap: anywhere`.
- Fix: render paths in `--mono` at `--fs-2xs` with `<wbr>` inserted after each `/` and `_`, or use one line with `text-overflow: ellipsis` and a copy button.

### 21. [minor] Trust card: the judge line floats, and long SMS gets no cost warning
- Where: `..._07_journey_edit_flagged.png`, where "Judge: not re-scored after edit" wraps to its own right-aligned line (`styles.css:443` `margin-left: auto` inside a wrapping flex row). `..._06_journey.png`, where a 341-character UCS-2 message is 6 SMS segments and shows no warning.
- Fix: move judge status onto the `.sms-count` line: `329 chars · UCS-2 · 5 SMS · judge pending`. When `parts > 3`, colour the count `--warn` and append "billed as 6 SMS".

### 22. [minor] Thai line height in the SMS bubble is tight
- Where: `styles.css:480` `.bubble { line-height: 1.42 }` at 13.5px. I saw no clipped or overlapping marks in any shot, but stacked tone marks (สิทธิ์, ที่) sit close to the next line's ascenders in `..._06_journey.png`.
- Fix: `.bubble[lang="th"], .bubble-text[lang="th"] { line-height: 1.6 }`. Keep 1.42 for English. iOS Messages renders Thai with more leading than Latin.

### 23. [minor] Placeholders truncate at 1280
- Where: `1280x800_light_06_journey.png`, search "Search or run a comm…" and rewrite note "e.g. warmer opene".
- Fix: search placeholder "Search…" (the ⌘K hint carries the rest), `.search-btn { width: 240px }`. Note placeholder "e.g. warmer opener".

### 24. [minor] In dark mode the primary hover looks disabled
- Where: `mock/1440x900_dark_06_journey.png` and `..._dark_10_creatives.png`, where the hovered CTA is #c4c4c4 on #0f0f0f and reads as a greyed-out button. `styles.css:176` mixes 82% text into the background.
- Fix: `[data-theme="dark"] .btn.primary:hover:not(:disabled) { background: #ffffff; }` (lighter on hover in dark). Keep 82% in light.

### 25. [minor] The creative panel hides the stepper with no scrim
- Where: `..._11_creative_panel.png`. The 440px panel covers Activity and the "Launch pack" step, and the stepper scrolls under the nav, so you lose your place.
- Fix: make the stepper sticky under the nav (`.stepper { position: sticky; top: var(--nav-h); z-index: 29 }`) and reserve space while the panel is open: `body.panel-open .view { margin-right: 440px }`. Or add a scrim, `rgba(0,0,0,.24)` in light and `.5` in dark, and set `aria-modal="true"`.

### 26. [minor] "Creative languages" chips don't say what they produce
- Where: `..._03_facts_missing.png`, where Thai and English are both filled and Bilingual is outlined, all as multi-select. `views/facts.js:133`.
- Fix: add a helper line under the chips: "Makes 2 files per creative (TH, EN)", recomputed on toggle, for example "3 files per creative (TH, EN, Bilingual)". It matches the "20 × 2" in the launch manifest.

### 27. [minor] The Offer step CTA names a step that doesn't exist
- Where: `..._02_offer.png`, CTA "Draft brief" (`labels.js:26`) while the next step is "Facts". The 300px below the offer grid is empty.
- Fix: CTA "Continue to facts". Put "Drafting reads the offer row and proposes facts" in the footer hint instead of the page description.

---

## Already excellent (don't break these)

1. One primary action per step in a fixed action bar with ⌘↵. The hint states the next step in plain words (Journey: "Next: paint 20 creative scenes and print the copy on them").
2. The Facts blocker banner: "2 facts block composing", each fact with a one-line reason and a "Fix →" link, and the CTA locked until they're fixed. Clear gating.
3. Device previews: a real iOS SMS thread and a lock-screen PNS with a Thai-localised date ("วันศุกร์ 20 พฤศจิกายน"), editable in place, re-checked on blur, Escape to revert (`views/devices.js:21`).
4. Creatives typeset from checked copy. At panel size the Thai renders cleanly: no clipped upper vowels or tone marks in "อัปเลเวลมือถือสู่โลก 5G" or "สิทธิ์พิเศษเฉพาะคุณ", with the end date and price box legible.
5. The token system: a 4px spacing scale, one type scale, Geist with Geist Mono for figures, stepped dark surfaces (#0a0a0a / #0f0f0f / #141414), measured contrast of 4.76 or better on every text pair in both themes, and CLS of 0.0007 or less on every step.
