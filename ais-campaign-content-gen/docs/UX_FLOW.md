# Campaign Studio UX: one guided flow

User feedback on the first UI: no flow, unintuitive, clunky, underwhelming. Four disconnected tabs, a toast that says
"Draft brief ready" and leads nowhere, an empty "No plan yet" box. This spec replaces it.

## Who and what

A CVM campaign manager at AIS (or a Deloitte consultant) turns an NBO offer into a launch-ready, fact-checked campaign
pack: comm plan in TH/EN for SMS, MMS and PNS across the journey, and on-brand creatives. They do this hundreds of
times a year, sometimes weekly for the same campaign. The tool must make the first run obvious and the hundredth run fast.

## The flow (one rail, always visible, top of screen)

`1 Offer -> 2 Facts -> 3 Compose -> 4 Journey -> 5 Creatives -> 6 Launch pack`

- The rail shows where you are, what is done (checked), and what is next. Steps unlock in order; done steps stay clickable.
- Every step has exactly ONE primary action, placed bottom-right, that moves to the next step. Its label says what happens
  ("Lock facts and compose", "Generate all visuals", "Build launch pack").
- URL hash keeps state (`#/c/<brief_id>/journey`), so refresh and back work.

### 1 Offer: "What are we launching?"
- Left: existing campaigns (the 3 Deloitte seeds and any saved drafts) as compact rows with status (draft, ready,
  generated) and last run time; "Re-run this week" on generated ones (sets rerun=true at compose).
- Right: NBO offers from `GET /api/nbo/offers` as offer tiles (name, price, data, product type, ranked customers,
  top segments). Choosing one calls `POST /api/nbo/draft-brief`, shows progress inline on that tile, then goes to step 2.
- Empty and error states written in plain words.

### 2 Facts: "Check the offer facts"
- The brief as an "offer card": every number that will appear in copy, grouped (Price, Data, Voice, Freebie, How to claim,
  Dates), each editable in place. End date shows both calendars live ("9 Oct 2026 / 9 ต.ค. 2569").
- Missing required facts (USSD for SMS/MMS, end date, target price) block the primary action and are highlighted with a
  one-line reason. Drafts from NBO usually miss USSD and end date: say so.
- Journey stages as a compact editable list (send offset, tone, channels), plus options: languages (TH, EN, bilingual),
  variants per message (1 to 3), audience variants (core, gamer, streamer, new_joiner), model (quality or fast).
- Primary: "Lock facts and compose" -> `POST /api/briefs` then `POST /api/plans/generate`.

### 3 Compose: live generation
- Not a spinner. Show the journey timeline (D0 ... D1+25) and light up each stage and channel as the run progresses
  (parse `progress` text from `GET /api/runs/{id}`; poll every 1.5 s). Show elapsed time and counts
  ("9 of 12 messages written, 2 repaired, 0 failed").
- When done, go to step 4 automatically.

### 4 Journey: review the copy as the customer sees it
- Horizontal timeline of stages. Selecting a stage shows, side by side, the real-looking device previews for that stage:
  SMS bubble, MMS (image + text), PNS lock-screen notification (header + first lines + thumbnail). TH / EN toggle.
- Each message has a trust badge: "All 14 facts verified" (pass), or the issues listed with rule ids (R1-R13, F*, J)
  in plain language and the field they point at. Judge score shown small.
- Edit text in place -> `POST /api/validate` on blur; "Rewrite with note" -> `POST /api/messages/regenerate`.
- SMS segment count and character count under every SMS body.
- Plan-level checks (report key "PLAN") shown once at the top of the step.
- Primary: "Generate all visuals".

### 5 Creatives: the wall
- All creatives for the plan, grouped by stage, variants V1..Vn side by side, each rendered by `composer.js` in TH, EN
  and bilingual (toggle). "Generate all visuals" queues `POST /api/creatives/{id}/background` for every creative with
  limited concurrency (3) and fills tiles as they land (skeleton with progress until then).
- Select a tile -> side panel: edit on-image copy fields, template, theme, art-direction note ("golden hour, pink hoodie")
  -> regenerate background. After a render, run Brand QA on the rendered PNG automatically (`POST /api/qa/creative`)
  and show "On-image text verified" or the issues. This closes the loop: what is printed is checked against the offer.
- Primary: "Build launch pack".

### 6 Launch pack
- Summary: messages by channel, creatives by language, checks passed, issues outstanding (must be zero errors to enable
  export), models used, time taken.
- Actions: download comm plan xlsx (Deloitte layout), save all rendered creatives to the Unity Catalog volume,
  download a zip of PNGs named `{file_stem}_TH.png` etc., copy the MCP tool call for the Campaign Agent hand-off.

### Secondary tool: Brand QA (top-right button, opens a drawer anywhere)
Upload any agency creative or run on the 32 Deloitte samples; shows extracted text and issues.

## Non-negotiables
- No CDN; everything bundled under `app/static`. Fonts already bundled (Kanit, Noto Sans Thai).
- Keep `composer.js` (canvas creative renderer, Thai shaping by the browser) and `api.js`; rebuild the shell and views.
- `?mock=1` mode drives the whole flow from fixtures (`app/static/fixtures/*`, real plans in `/tmp/ais_plan_seg3.json`,
  `/tmp/ais_plan_seg1.json`, real backgrounds in `/tmp/ais_inputs/gen/`), including simulated run progress.
- All eight states per component (empty, loading, partial, error, success, disabled, focus, hover). Keyboard reachable.
  `prefers-reduced-motion` respected. WCAG AA contrast for all text. Zero console errors.
- Copy in the UI is plain and specific. No marketing superlatives, no "AI magic" language.
