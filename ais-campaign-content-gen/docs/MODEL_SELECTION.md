# Model selection

This page compares the Databricks-hosted models for each model role in Campaign Studio. Every model in a role got the same inputs and was scored the same way. All runs are from 20 Nov 2026 on workspace profile `fevm-nbo`, with `STORAGE=local`. The script is `scripts/model_bakeoff.py`. Raw results are in `/tmp/ais_bakeoff/` (`copy/`, `judge/`, `thai*.json`, `vision/`, `image.json`, `report.txt`).

Candidates came from `databricks serving-endpoints list`, filtered to READY `llm/v1/chat` endpoints.

## Summary

| Role | Recommendation | Main trade-off, measured |
|---|---|---|
| Copywriter | Keep `databricks-claude-opus-5-5` | Best Thai rubric score under both judges that may grade it (8.90 and 8.32). `databricks-claude-sonnet-5-5` is 1.75x faster (19 to 24 s against 33 to 42 s per plan) and scores 0.19 to 0.59 lower. |
| Judge | Move from `databricks-gemini-3-8-flash` to `databricks-gpt-6-1-sol`, or run both | Flash is 4x faster (6 to 8 s against 27 to 30 s per plan) but packs every message into 8.0 to 9.4. It gave 8.1 to 9.3 to the 12 messages GPT scored below 7. |
| Vision QA | Keep `databricks-gemini-3-8-flash` | All 5 models found the same 15 of 15 verified defects with no false errors. Flash has a 5.75 s median, so other models add latency and give no gain. |
| Image | Default to `databricks-gemini-3-pro-image` | Pro took 20.3 to 20.5 s per image in the fresh runs. The "fast" flash model took 17.4 to 21.0 s, and 16.5 to 46.3 s over 26 earlier attempts, with 1 text leak. Flash brings no reliable speed gain. |

## Copywriter

Each candidate ran `pipeline.generate_comm_plan` once per brief, with `variants_per_message=1` and `with_judge=False`. Two briefs were used, `postpaid-seg3-399` (Segment 3, 6 stages, 12 messages) and `prepaid-seg1-220` (Segment 1, 7 stages, 13 messages). Each plan also wrote 10 creative sets. `with_judge=False` turns off the judge-driven polish loop. The table therefore measures what the copywriter writes and repairs against the deterministic validator. The judge panel below scores the final messages.

"First-pass errors" counts error-severity validator issues on the first draft of every message and creative, before any repair. "Repair calls" counts journey and creative calls sent back with validator feedback, plus headline-dedupe rewrites (shown in brackets). Tokens come from the pipeline's `UsageTally`. Claude endpoints do not take `response_format`, so `llm.chat_json` appends the JSON schema to their system prompt. That adds prompt tokens, and so do different tokenizers, so compare prompt tokens within a family only.

| Model | Brief | Wall s | Calls | Prompt tok | Completion tok | First-pass errors (units failing) | Missing on first pass | Repair calls (dedupe) | Final errors | Messages |
|---|---|---|---|---|---|---|---|---|---|---|
| claude-opus-5-5 | postpaid | 33.4 | 14 | 79,015 | 11,944 | 0 (0 of 22) | 0 | 1 (1) | 0 | 12/12 |
| claude-opus-5-5 | prepaid | 42.4 | 16 | 98,951 | 15,456 | 4 (2 of 23) | 0 | 3 (1) | 0 | 13/13 |
| claude-sonnet-5-5 | postpaid | 19.2 | 13 | 74,071 | 11,027 | 0 (0 of 22) | 0 | 0 (0) | 0 | 12/12 |
| claude-sonnet-5-5 | prepaid | 24.0 | 14 | 83,424 | 12,965 | 0 (0 of 23) | 0 | 1 (1) | 0 | 13/13 |
| gpt-6-1-sol | postpaid | 38.4 | 13 | 43,727 | 13,928 (6,481 reasoning) | 0 (0 of 22) | 0 | 0 (0) | 0 | 12/12 |
| gpt-6-1-sol | prepaid | 69.3 | 14 | 49,904 | 16,020 (7,418 reasoning) | 0 (0 of 23) | 0 | 1 (1) | 0 | 13/13 |
| gemini-4-argon | postpaid | 30.1 | 13 | 52,855 | 7,397 | 0 (0 of 22) | 0 | 0 (0) | 0 | 12/12 |
| gemini-4-argon | prepaid | 41.3 | 14 | 63,361 | 9,045 | 1 (1 of 23) | 0 | 1 (0) | 0 | 13/13 |
| qwen35-122b-a10b | postpaid | 211.3 | 19 | 81,186 | 121,322 | 4 (3 of 21) | 1 | 6 (2) | 0 | 12/12 |
| qwen35-122b-a10b | prepaid | 340.6 | 19 | 75,977 | 126,530 | 0 (0 of 20) | 3 | 6 (1) | 0 | 13/13 |

Every model ran through `llm.chat_json` with no per-model changes. All 10 plans ended with zero validator errors on messages, creatives and the plan report. Qwen got there with the most repair work. Five of its creative calls came back with no variant matching the requested slot, which the pipeline treats as missing and asks again. It also spent 121k to 127k completion tokens per plan, 8 to 17 times the others. A one-line probe returned 2,842 completion tokens, so most of this is likely hidden reasoning that the endpoint does not report as reasoning tokens.

Wall time per plan is set by the slowest channel journey call plus any serial dedupe call after it. For opus postpaid, the PNS journey took 28.6 s and the dedupe call 4.8 s, which adds up to the 33.4 s total. For GPT prepaid it was 50.1 s plus 18.5 s for 69.3 s. A faster model therefore shortens a plan by roughly its speed-up on the longest journey call. Each wall time is one run. The first opus run went alone. The other nine ran at the same time, one process per model on separate endpoints, while the Flash vision pass and the image runs used other endpoints.

### Judge scores on the copywriter output

Scores are the pipeline's own `JUDGE_SYSTEM` rubric, 0 to 10, averaged over 3 judging passes. Each candidate has 25 messages across the two briefs. "Min" is the lowest per-message mean. A judge never grades its own family, so each column compares only the candidates it may grade.

| Candidate | gemini-3-8-flash judge, mean / min / msgs below 7 | gpt-6-1-sol judge | claude-opus-5-5 judge |
|---|---|---|---|
| claude-opus-5-5 | 9.09 / 8.7 / 0 | 7.91 / 6.2 / 4 | excluded |
| claude-sonnet-5-5 | 8.90 / 8.3 / 0 | 7.66 / 5.7 / 6 | excluded |
| gpt-6-1-sol | 9.00 / 8.1 / 0 | excluded | 7.52 / 6.5 / 3 |
| gemini-4-argon | excluded | 7.81 / 6.6 / 1 | 7.57 / 6.8 / 2 |
| qwen35-122b-a10b | 8.84 / 8.0 / 0 | 7.89 / 6.8 / 2 | 7.16 / 6.2 / 8 |

### Thai rubric

A second rubric (`THAI_SYSTEM` in `scripts/model_bakeoff.py`) asked each judge, as a native-Thai AIS copy editor, to score only the Thai fields on naturalness, particles and register, spelling, typography and word choice, plus an overall "send unchanged" score. The sample was the same 6 message ids per candidate (first SMS, first MMS and last PNS of each brief). It ran 3 times. The bracket is the range of the 3 pass means.

| Candidate | gemini-3-8-flash judge, overall [pass range] / min | gpt-6-1-sol judge | claude-opus-5-5 judge |
|---|---|---|---|
| claude-opus-5-5 | 8.90 [8.88 to 8.92] / 8.6 | 8.32 [8.25 to 8.37] / 7.8 | excluded |
| claude-sonnet-5-5 | 8.31 [8.27 to 8.33] / 7.8 | 8.03 [7.95 to 8.12] / 7.0 | excluded |
| gpt-6-1-sol | 8.58 [8.50 to 8.72] / 8.0 | excluded | 6.83 [6.67 to 7.00] / 6.0 |
| gemini-4-argon | excluded | 7.89 [7.85 to 7.95] / 7.3 | 6.72 [6.58 to 6.83] / 6.0 |
| qwen35-122b-a10b | 8.11 [7.87 to 8.23] / 6.8 | 7.64 [7.55 to 7.78] / 6.6 | 6.11 [6.08 to 6.17] / 5.5 |

Sub-scores followed the overall score. Spelling scored 8.9 to 10.0 for every candidate under every judge, so the gaps come from naturalness and word choice. Opus led on naturalness under both judges that may grade it (8.8 and 8.4). Many flags hit phrases the brief and fact sheet supply, such as "รับฟรีเน็ตความเร็วสูง 3GB", and those phrases are shared by every candidate. The GPT and Claude judges hit the 4-flag cap on most messages, so flag counts do not separate candidates.

### Copywriter recommendation

Keep `databricks-claude-opus-5-5` as the default copywriter. The data does not show a better copywriter. Opus has the top general score under the Gemini judge (9.09 against 9.00 for GPT and 8.90 for Sonnet). It ties for top under the GPT judge (7.91 against 7.89 for Qwen and 7.81 for Argon). Its Thai lead is the clearest result. It scored 8.90 against 8.58 for the next model under Gemini, and 8.32 against 8.03 under GPT, with pass ranges that do not overlap.

The general-score gaps are small. Opus and GPT-6.1-sol are 0.09 apart under the one judge that grades both. That gap is below what one more generation run per brief could move, and generation variance was not measured.

Keep `databricks-claude-sonnet-5-5` as the fast option. It cut plan wall time from 33.4 to 19.2 s and from 42.4 to 24.0 s, needed 1 repair call over both briefs (tied with GPT and Argon), and scored 0.19 lower (Gemini judge) and 0.25 lower (GPT judge) on the general rubric, and 0.29 to 0.59 lower on Thai.

`databricks-gpt-6-1-sol` writes accurate copy with no first-pass errors, but it was the slowest closed model (38.4 and 69.3 s) and is 0.32 below opus on Thai under the Gemini judge. `databricks-gemini-4-argon` used the fewest completion tokens (7.4k and 9.0k) but cannot be compared with opus under a shared judge except GPT, where it is 0.10 lower overall and 0.43 lower on Thai. `databricks-qwen35-122b-a10b` is not usable in the interactive path at 211 and 341 s per plan.

## Judge

Three judges scored every candidate they are allowed to grade: `databricks-gemini-3-8-flash` (the current `JUDGE_MODEL`), `databricks-gpt-6-1-sol` and `databricks-claude-opus-5-5`. Each judging call scores one whole plan (12 or 13 messages). All 66 judge calls over 3 passes returned a verdict for every message.

| Judge | Median s per plan call | Prompt / completion tok per call | Per-message sd across 3 passes | Largest per-message range | Spread of message means (sd, min to max) |
|---|---|---|---|---|---|
| gemini-3-8-flash | 6.2 to 8.1 | 5,192 / 592 to 664 | 0.11 | 0.8 | 0.29, 8.0 to 9.4 |
| gpt-6-1-sol | 27.0 to 29.7 | 4,975 / 1,604 to 1,707 | 0.11 | 0.7 | 0.68, 5.7 to 9.1 |
| claude-opus-5-5 | 18.3 to 19.8 | 8,547 to 12,067 / 1,958 to 2,654 | 0.13 | 0.8 | 0.51, 6.2 to 8.6 |

Agreement between judges on the same messages, using 3-pass means:

| Judge pair | Shared messages | Pearson r | Mean scores |
|---|---|---|---|
| gemini-3-8-flash and gpt-6-1-sol | 75 | 0.44 | 8.94 and 7.82 |
| gemini-3-8-flash and claude-opus-5-5 | 50 | 0.59 | 8.88 and 7.37 |
| gpt-6-1-sol and claude-opus-5-5 | 50 | 0.52 | 7.85 and 7.47 |

Re-judging noise is small for all three judges (sd 0.11 to 0.13 per message). Judges agree only moderately on which messages are weak. The Gemini judge never scored a message below 8.0. The GPT judge scored 12 messages below 7, and Gemini gave those same 12 messages 8.1 to 9.3. Five of them got 9.0 or more, which is the pipeline's `QUALITY_BAR`, so the polish loop would leave them alone. Among messages both GPT and Claude grade, Claude scored 10 below 7, and GPT gave those 6.9 to 8.3. Among messages both Gemini and Claude grade, Claude scored 11 below 7, and Gemini gave those 8.0 to 9.1.

The two outside judges also disagree on the candidate ranking. Gemini ranks opus, then Sonnet, then Qwen. GPT ranks Qwen and opus level (7.94 and 7.86 in pass 1), then Sonnet. Both put Sonnet below opus.

### Judge recommendation

Use `databricks-gpt-6-1-sol` as the in-loop judge. It is a different family from the Claude copywriter. It spreads scores 2.3 times wider than Flash (sd 0.68 against 0.29), and it scores the Claude judge's weakest messages lower than Flash does (6.9 to 8.3 against 8.0 to 9.1). The cost is about 21 s more per judge call. One plan makes 1 to 3 judge calls (the first pass plus up to 2 polish rounds), so this adds roughly 21 to 63 s to a 33 to 42 s opus plan. That estimate comes from per-call timings; the polish loop with GPT was not run end to end.

If that latency is too much, keep Flash in the loop and run the GPT judge in offline evals. Flash's 9.0 bar sits inside a score range that spans only 8.0 to 9.4. Recalibrating the bar would not fix the ranking, because Flash and GPT correlate at r = 0.44 per message. No judge here should be the only grader for a copywriter decision, so use at least two families.

## Vision QA

`creative_qa.extract_text` transcribed 8 Deloitte sample creatives with each model. `validator.validate_extracted_creative_text` then checked them against the brief. Ground truth is the set of defects verified by eye in [DELOITTE_SAMPLE_QA.md](DELOITTE_SAMPLE_QA.md). The 8 images carry 15 verified defects: wrong end date (5), wrong freebie validity (2), wrong data and voice allowance (4), English spelling (1) and missing VAT phrase (3). One image (prepaid MMS V5 TH) has none. Calls ran 4 at a time, one run per model.

| Model | Defects found | False errors | Missed | Warnings (same set) | Median s per image | Max s |
|---|---|---|---|---|---|---|
| gemini-3-8-flash | 15 of 15 | 0 | 0 | 9 | 5.75 | 7.1 |
| claude-sonnet-5-5 | 15 of 15 | 0 | 0 | 9 | 5.0 | 6.6 |
| gpt-6-1-sol | 15 of 15 | 0 | 0 | 9 | 6.8 | 10.0 |
| claude-opus-5-5 | 15 of 15 | 0 | 0 | 9 | 8.0 | 11.0 |
| gemini-4-argon | 15 of 15 | 0 | 0 | 9 | 8.65 | 10.8 |

Every model produced the same errors and the same 9 warnings (missing end date and missing ReelShort disclosures on the prepaid creatives). Keep `databricks-gemini-3-8-flash`. Sonnet's 0.75 s lower median comes from one run of 8 images, which is too little to call a difference. These 8 images do not separate the models, so a harder set (small print, low contrast, dense Thai) is needed before changing this role.

## Image generation

Earlier runs in `/tmp/ais_inputs/gen/*.json` used different prompts per image. A fresh run used one prompt (`f_sky_hero_pro`, the cloud lounger hero scene) 3 times per model, alternating pro and flash. Every image went through `generate_clean_background`, so each includes the Flash vision leak check.

| Model | Source | Images | Attempts | Text leaks | Seconds per attempt, median (range) | End-to-end s, median |
|---|---|---|---|---|---|---|
| gemini-3-pro-image | earlier runs | 6 | 6 | 0 | 20.45 (18.7 to 20.8) | 24.6 |
| gemini-3-1-flash-image | earlier runs | 25 | 26 | 1 | 25.25 (16.5 to 46.3) | 27.9 |
| gemini-3-pro-image | fresh, same prompt | 3 | 3 | 0 | 20.3 (20.3 to 20.5) | 24.2 |
| gemini-3-1-flash-image | fresh, same prompt | 3 | 3 | 0 | 18.7 (17.4 to 21.0) | 22.4 |

I checked 4 of the 6 fresh images by eye. All 4 are usable and follow the prompt. Default to `databricks-gemini-3-pro-image`. On the same prompt, Flash saved 1.6 s at the median over 3 runs, which is inside its own run-to-run range. Over the earlier runs, Flash was slower at the median and had a 46.3 s tail plus the only leak, which cost a second attempt (70.7 s end to end). The UI labels Flash as the fast option, and these runs do not support that label.

## Limits

- One generation run per model per brief. Judge noise was measured (3 passes), but generation noise was not. A second run could move a candidate's mean by more than the 0.09 to 0.25 gaps between the top three copywriters.
- `with_judge=False` leaves out the polish loop that production runs. Opus's lead could grow or shrink once each model revises its own messages from judge notes.
- Two briefs and 25 messages per candidate. The Thai rubric uses 6 of them. Wording the brief and fact sheet supply appears in every candidate's output, so it caps how far candidates can separate.
- Judge scales differ. Flash averages about 1.1 points above GPT and 1.5 above Claude on the same messages, so compare scores within a judge column, never across columns.
- No candidate is graded by all three judges, because each judge skips its own family. Opus and Sonnet have no Claude score, GPT has no GPT score and Argon has no Gemini score.
- Cost is reported as tokens only. Dollar cost was not computed.
- Wall times are single runs, measured with other models running at the same time on separate endpoints.
