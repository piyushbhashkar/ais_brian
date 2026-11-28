import { clear, h } from "../dom.js";
import { clock, messageIds, messageTag, replacesText } from "../format.js";
import { store, startCompose, confirmReplace, cancelReplace, optionsFor, MODELS, planUsage, loadRunLog } from "../store.js";
import { pageHead, pill } from "./common.js";
import { shortModel } from "../labels.js";
import { planChecks } from "./overview.js";

// The phases a generate_plan run reports, in order (docs/CONTRACT.md). Unknown lines stay in the log only.
export const PHASES = [
  { key: "write", label: "Write messages", re: /^(Writing \d+ channel journeys|Wrote )/ },
  { key: "creative", label: "Creative copy", re: /^(Writing creative copy|rewriting \d+ creative)/i },
  { key: "judge", label: "Independent judge", re: /^Judging the plan/ },
  { key: "polish", label: "Polish weak messages", re: /^Polishing \d+ messages/ },
  { key: "save", label: "Save plan", re: /^Saving plan/i },
];
const WROTE = /^Wrote ((?:SMS|MMS|PNS)-S\d+) · (\d+) of (\d+) messages written, (\d+) repaired, (\d+) failed/;
const POLISH = /^Polishing (\d+) messages/;

// Reads the progress lines of one run. Polling every 1.5 s misses lines inside a burst (a channel journey lands
// several messages at once), so the counters come from the newest "n of total". Ids we did not see are inferred,
// never past n: first the same channel's earlier stages, then the earliest unwritten stage of any channel, because
// each channel journey writes its stages in order.
const stageNo = (id) => Number(id.split("-S")[1]);

export function readProgress(lines, ids, finished) {
  const written = new Set();
  let n = 0, total = ids.length, repaired = 0, failed = 0, phase = -1;
  const polish = [];
  const unwritten = () => ids.filter((id) => !written.has(id));
  for (const line of lines) {
    const p = PHASES.findIndex((x) => x.re.test(line));
    if (p > phase) phase = p;
    const w = WROTE.exec(line);
    if (w) {
      written.add(w[1]);
      [n, total, repaired, failed] = [Number(w[2]), Number(w[3]), Number(w[4]), Number(w[5])];
      const channel = w[1].split("-")[0];
      const sameChannelFirst = unwritten().sort((a, b) => (b.startsWith(`${channel}-`) && stageNo(b) < stageNo(w[1])) - (a.startsWith(`${channel}-`) && stageNo(a) < stageNo(w[1])) || stageNo(a) - stageNo(b));
      for (const id of sameChannelFirst) {
        if (written.size >= n) break;
        written.add(id);
      }
    }
    const pm = POLISH.exec(line);
    if (pm) polish.push(Number(pm[1]));
  }
  const pastWriting = phase > 0 || finished;
  if (pastWriting) ids.forEach((id) => written.add(id));
  const state = (id) => (written.has(id) ? "written" : phase === 0 ? "writing" : "waiting");
  // counted: a "Wrote" line arrived, so repaired and failed are real numbers rather than unknown.
  return { written: pastWriting ? total : n, total, repaired, failed, counted: n > 0, phase: finished ? PHASES.length : phase, polish, state };
}

const stamp = (t) => new Date(t).toLocaleTimeString("en-GB", { hour12: false }) + "." + String(t % 1000).padStart(3, "0");

// Share of the run done, 0 to 1. Each phase counts a fifth once it completes; the write phase adds its messages as they land.
function runFraction(p, finished) {
  if (finished) return 1;
  const inWrite = p.phase === 0 && p.total ? p.written / p.total : 0;
  return (Math.max(0, p.phase) + inWrite) / PHASES.length;
}

export function renderCompose(root, ctx) {
  const brief = ctx.brief;
  const ids = messageIds(brief);
  // One card carries the run: status, figures, progress and the five phases. The live log sits right under it.
  const headTop = h("div.deploy-top");
  const figs = h("div.meta-grid");
  const bar = h("div.progress-slot");
  const phases = h("ol.phase-track", { "aria-label": "Run phases" });
  const head = h("section.card.deploy", headTop, figs, bar, phases);
  const stages = h("div.stage-progress", { "aria-label": "Messages by stage" });
  const logBody = h("ol.log-lines", { "aria-live": "off" });
  const logCount = h("span.mono.muted.small");
  root.append(pageHead("Compose", "Writes every message in Thai and English, checks it against the offer card and repairs facts that are off."),
    head, h("section.card.log", h("header.log-head", h("h2", "Run log"), logCount), logBody), stages);

  const meta = (k, v) => h("div.meta", h("span.meta-k", k), h("span.meta-v", v));
  let durEl = null;

  function renderPhases(p, status) {
    clear(phases, PHASES.map((ph, i) => {
      const st = status === "error" && i === p.phase ? "error" : i < p.phase ? "done" : i === p.phase ? "current" : "waiting";
      // The write count sits in the figures above, so the write phase carries no detail of its own.
      const detail = ph.key === "write" ? ""
        : ph.key === "polish" ? (p.polish.length ? p.polish.map((k) => `${k} msg`).join(", then ") : i < p.phase ? "None needed" : "Up to 2 rounds")
          : "";
      return h("li.phase", { "data-state": st },
        h("span.phase-mark", { "aria-hidden": "true" }),
        h("span.phase-label", ph.label),
        h("span.phase-detail.mono", detail),
        h("span.sr-only", st === "done" ? "done" : st === "current" ? "in progress" : st === "error" ? "failed" : "waiting"));
    }));
  }

  function renderStages(p, status) {
    clear(stages, brief.stages.map((s) => h("div.sp-stage",
      h("span.sp-day.mono", s.send_offset), h("span.sp-tone", s.tone),
      h("span.sp-chans", s.channels.map((c) => {
        const st = p.state(`${c}-${s.key}`);
        return h("span.sp-chan", { "data-state": status === "error" && st !== "written" ? "waiting" : st, title: `${messageTag(brief, `${c}-${s.key}`, " ")}: ${st}` }, c);
      })))));
  }

  function update() {
    const job = store.compose.get(brief.brief_id);
    const plan = store.plans.get(brief.brief_id);
    if (!job) {
      durEl = null;
      const usage = planUsage(plan);
      clear(headTop, h("h2", plan ? "Last run" : "Not run yet"), pill(plan ? "done" : "queued", plan ? "Ready" : "Not started"));
      clear(bar);
      clear(figs,
          meta("Model", h("span.mono", { title: plan?.model ?? MODELS[optionsFor(brief.brief_id).model] }, shortModel(plan?.model ?? MODELS[optionsFor(brief.brief_id).model]))),
          meta("Messages", h("span.mono", String(plan ? plan.messages.length : ids.length))),
          meta("Creatives", h("span.mono", plan ? String(plan.creatives.length) : "None yet")),
          meta("LLM calls", h("span.mono", usage ? String(usage.calls) : store.runLog.status === "loading" ? h("span.skeleton-line") : "Not run")),
          meta("Tokens in / out", h("span.mono", usage ? `${usage.prompt_tokens.toLocaleString("en-US")} / ${usage.completion_tokens.toLocaleString("en-US")}` : store.runLog.status === "loading" ? h("span.skeleton-line") : "Not run")),
          meta("Generated", h("span.mono", plan ? new Date(plan.generated_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "Not run")));
      const p = readProgress([], ids, !!plan);
      renderPhases(p, plan ? "done" : "idle");
      renderStages(p, "idle");
      clear(logBody, h("li.log-empty", plan ? "Logs stream for runs started in this session. Compose again to watch a live log." : "Start the run to stream its progress here."));
      logCount.textContent = "";
      ctx.action(plan
        ? { hint: "This plan is already written. Composing again replaces it.", label: "Review the journey", onClick: () => ctx.go("journey"), secondary: [{ label: "Compose again", onClick: () => startCompose(brief) }] }
        : { hint: `Writes ${ids.length} messages and checks each one.`, label: "Compose", onClick: () => startCompose(brief) });
      return;
    }
    if (job.status === "confirm") {
      durEl = null;
      const r = job.replaces;
      clear(headTop, h("h2", "Replace the current plan?"), pill("queued", "Waiting for you"));
      clear(bar);
      clear(figs,
        meta("Messages replaced", h("span.mono", String(r.messages))),
        meta("Creatives replaced", h("span.mono", String(r.creatives))),
        meta("Brand QA results lost", h("span.mono", String(r.checked ?? 0))),
        meta("Current plan kept in", h("span.mono", "Plan history")));
      const p = readProgress([], ids, false);
      renderPhases(p, "idle");
      renderStages(p, "idle");
      clear(logBody, h("li.log-empty", "Nothing runs until you confirm. The current plan is copied to plan history before the new one is saved."));
      logCount.textContent = "";
      ctx.action({
        hint: `This campaign already has a plan. Writing it again replaces ${replacesText(r)}.`,
        label: `Replace ${replacesText(r)}`, onClick: () => confirmReplace(brief.brief_id),
        secondary: [{ label: "Keep current plan", onClick: () => cancelReplace(brief.brief_id) }],
      });
      return;
    }
    const finished = job.status === "done";
    const p = readProgress(job.log.map((l) => l.text), ids, finished);
    const elapsed = (job.finishedAt ?? Date.now()) - job.startedAt;
    durEl = h("span.mono", clock(elapsed));
    const pl = store.plans.get(brief.brief_id);
    const ready = finished && pl;
    clear(headTop, h("h2", { title: job.run ? `Run id ${job.run}` : "" }, ready ? "Plan ready" : job.status === "error" ? "Run stopped" : "Compose run"),
      pill(job.status, job.status === "running" ? "Running" : undefined));
    if (ready) {
      // The finished figures replace the live ones in the same grid, so nothing on the page moves when the plan lands.
      const checks = planChecks(pl);
      const scores = Object.values(pl.reports).map((r) => r.judge_score).filter((x) => typeof x === "number");
      clear(figs,
        meta("Finished in", durEl),
        meta("Messages", h("span.mono", String(pl.messages.length))),
        meta("Pass every check", h("span.mono", { class: checks.errors ? "bad" : "" }, `${checks.pass} of ${checks.total}`)),
        meta("Repaired", h("span.mono", p.counted ? String(p.repaired) : "Not yet")),
        meta("Avg judge score", h("span.mono", scores.length ? (scores.reduce((a, b) => a + b, 0) / scores.length).toFixed(1) : "None yet")),
        meta("Creatives to paint", h("span.mono", String(pl.creatives.length))));
    } else {
      clear(figs,
        meta("Elapsed", durEl),
        meta("Written", h("span.mono", `${p.written} of ${p.total}`)),
        meta("Repaired", h("span.mono", p.counted ? String(p.repaired) : "Not yet")),
        meta("Failed", h("span.mono", { class: p.failed ? "bad" : "" }, p.counted ? String(p.failed) : "Not yet")),
        meta("Model", h("span.mono", { title: job.model ?? "" }, shortModel(job.model) || "default")),
        meta("Saved", h("span.mono", job.status === "error" ? "Nothing saved" : "Not yet")));
    }
    const fraction = runFraction(p, finished);
    clear(bar, h("div.progress", { role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": String(Math.round(fraction * 100)), "aria-label": "Run progress" },
      h("span.progress-fill", { class: job.status, style: { transform: `scaleX(${fraction})` } })));
    renderPhases(p, job.status);
    renderStages(p, job.status);
    const atBottom = logBody.scrollHeight - logBody.scrollTop - logBody.clientHeight < 24;
    clear(logBody, job.log.map((l) => h("li", { class: /^error/i.test(l.text) ? "err" : PHASES.slice(1).some((x) => x.re.test(l.text)) ? "milestone" : "" }, h("time", stamp(l.t)), h("span", l.text))));
    if (atBottom) logBody.scrollTop = logBody.scrollHeight;
    logCount.textContent = `${job.log.length} lines`;
    if (job.status === "error") {
      ctx.action({ hint: job.error, label: "Try again", onClick: () => startCompose(brief), secondary: [{ label: "Back to facts", onClick: () => ctx.go("facts") }] });
    } else if (!finished) {
      ctx.action({ hint: "You can leave this page. The run continues and is listed under Runs.",
        status: `Composing… ${p.written} of ${p.total}`, secondary: [{ label: "Open runs", onClick: () => (location.hash = "#/runs") }] });
    } else {
      ctx.action({ hint: "Plan ready. Review each message on the journey.", label: "Review the journey", onClick: () => ctx.go("journey") });
    }
    if (finished) ctx.refreshRail();
  }

  update();
  ctx.on("compose", (id) => id === brief.brief_id && update());
  ctx.on("runlog", () => !store.compose.get(brief.brief_id) && update());
  if (store.plans.get(brief.brief_id) && !store.plans.get(brief.brief_id).usage) loadRunLog(brief.brief_id);
  const tick = setInterval(() => {
    const job = store.compose.get(brief.brief_id);
    if (job && !job.finishedAt && durEl) durEl.textContent = clock(Date.now() - job.startedAt);
  }, 1000);
  ctx.onCleanup(() => clearInterval(tick));
}
