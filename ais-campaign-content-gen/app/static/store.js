// App state shared by every step, plus the long-running jobs (compose run, background queue, Brand QA)
// that must keep going while the user moves between steps.
import { api, assetUrl } from "./api.js";
import { renderBlob, fileName } from "./composer.js";
import { creativeTag } from "./format.js";

export const store = {
  briefs: new Map(),
  briefsError: null,
  offers: null,
  offersError: null,
  plans: new Map(),
  health: null,
  options: new Map(),   // brief_id -> compose options
  confirmed: new Map(), // brief_id -> Set of fact keys the user confirmed on a draft
  compose: new Map(),   // brief_id -> {runId, startedAt, finishedAt, status, progress, log, error}
  visuals: new Map(),   // creative_id -> {status: idle|queued|painting|done|error, progress, error}
  qa: new Map(),        // creative_id -> {status: idle|running|done|error, findings, error}
  visited: new Map(),   // brief_id -> Set of step keys
  runs: [],             // every background run started in this session, newest first
  runLog: { status: "idle", rows: [], error: null, missing: false, at: 0 }, // GET /api/runs history (all replicas, batch job)
  journeyLang: "th",
  wallLang: "th",
};

const listeners = new Map();
export function on(topic, fn) {
  if (!listeners.has(topic)) listeners.set(topic, new Set());
  listeners.get(topic).add(fn);
  return () => listeners.get(topic).delete(fn);
}
export const emit = (topic, payload) => listeners.get(topic)?.forEach((fn) => fn(payload));

export const MODELS = { quality: "databricks-claude-opus-5-5", fast: "databricks-claude-sonnet-5-5", image: "databricks-gemini-3-pro-image", imageFast: "databricks-gemini-3-1-flash-image", vision: "databricks-gemini-3-8-flash" };

const POLL_MS = 1500;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Starts a background run, records it for the Runs page and polls it every 1.5 s until it finishes.
export async function tracked({ kind, briefId, model = null, label = "" }, method, path, body, onProgress = () => {}) {
  const rec = { id: null, kind, briefId, model, label, status: "queued", progress: "", startedAt: Date.now(), finishedAt: null, error: null, usage: null };
  store.runs.unshift(rec);
  emit("runs");
  try {
    const { run_id } = await api(method, path, body);
    rec.id = run_id;
    for (;;) {
      const run = await api("GET", `/api/runs/${run_id}`);
      rec.status = run.status;
      rec.progress = run.progress || run.status;
      onProgress(rec.progress, run);
      emit("runs");
      if (run.status === "done") {
        rec.finishedAt = Date.now();
        rec.usage = run.result?.usage ?? null;
        emit("runs");
        return run.result;
      }
      if (run.status === "error") throw new Error(run.error || "The run stopped with an error");
      await sleep(POLL_MS);
    }
  } catch (e) {
    // A 409 refused the request before any run started (generate over an existing plan), so it is not a run.
    if (e.status === 409 && !rec.id) store.runs.splice(store.runs.indexOf(rec), 1);
    else Object.assign(rec, { status: "error", error: String(e.message || e), finishedAt: Date.now() });
    emit("runs");
    throw e;
  }
}

// One row shape for the Runs page and campaign activity: server history merged with this session's runs.
// Session rows keep what only the browser knows (label, live progress, error text); server rows add usage and other replicas.
const toMs = (iso) => (iso ? new Date(iso).getTime() : null);
function fromServer(r) {
  return { id: r.run_id, kind: r.kind, briefId: r.brief_id, status: r.status, startedAt: toMs(r.started_at), finishedAt: toMs(r.finished_at),
    model: r.model, usage: r.usage, label: r.target ?? "", error: r.error ?? null, progress: "", origin: "log" };
}

export function mergedRuns(briefId = null) {
  const rows = new Map(store.runLog.rows.map((r) => [r.run_id, fromServer(r)]));
  for (const r of store.runs) {
    const key = r.id ?? `local-${r.startedAt}-${r.kind}-${r.label}`;
    const server = rows.get(key);
    // A session row starts with an empty label and no error; keep the server's target and error until this session sets its own.
    rows.set(key, { ...server, ...r, id: r.id, label: r.label || server?.label || "", error: r.error ?? server?.error ?? null,
      usage: r.usage ?? server?.usage ?? null, model: r.model ?? server?.model ?? null, origin: "session" });
  }
  return [...rows.values()].filter((r) => !briefId || r.briefId === briefId).sort((a, b) => b.startedAt - a.startedAt);
}

// Plans read back from Delta have usage null; the generate_plan run that wrote the plan still carries it.
export function planUsage(plan) {
  return plan?.usage ?? mergedRuns(plan?.brief_id).find((r) => r.kind === "generate_plan" && r.status === "done" && r.usage)?.usage ?? null;
}

let runLogSeq = 0;
// Loads GET /api/runs; a 404 or 405 means the route is not deployed yet, so the views fall back to session runs only.
export async function loadRunLog(briefId = null) {
  const seq = ++runLogSeq;
  store.runLog = { ...store.runLog, status: "loading", error: null };
  emit("runlog");
  try {
    const q = new URLSearchParams({ limit: "50" });
    if (briefId) q.set("brief_id", briefId);
    const rows = await api("GET", `/api/runs?${q}`);
    if (seq !== runLogSeq) return;
    store.runLog = { status: "ok", rows: Array.isArray(rows) ? rows : [], error: null, missing: false, at: Date.now(), briefId };
  } catch (e) {
    if (seq !== runLogSeq) return;
    const missing = e.status === 404 || e.status === 405;
    store.runLog = { status: missing ? "ok" : "error", rows: [], error: missing ? null : String(e.message || e), missing, at: Date.now(), briefId };
  }
  emit("runlog");
}

export function optionsFor(briefId) {
  if (!store.options.has(briefId)) store.options.set(briefId, { variants: 2, audiences: ["core"], model: "quality", rerun: false });
  return store.options.get(briefId);
}

export function confirmedFor(briefId) {
  if (!store.confirmed.has(briefId)) store.confirmed.set(briefId, new Set());
  return store.confirmed.get(briefId);
}

export function markVisited(briefId, step) {
  if (!store.visited.has(briefId)) store.visited.set(briefId, new Set());
  store.visited.get(briefId).add(step);
}

export function putBrief(brief) {
  store.briefs.set(brief.brief_id, brief);
  emit("briefs");
}

export async function loadPlan(briefId, force = false) {
  if (!force && store.plans.has(briefId)) return store.plans.get(briefId);
  try {
    const plan = await api("GET", `/api/plans/${encodeURIComponent(briefId)}`);
    store.plans.set(briefId, plan);
    return plan;
  } catch (e) {
    if (e.status === 404) {
      store.plans.set(briefId, null);
      return null;
    }
    throw e;
  }
}

// ---------- hand edits ----------

// Saves an edited message through PUT /api/plans/{brief}/messages/{id} and returns the fresh report.
// Falls back to POST /api/validate when the PUT route is not deployed, so edits still get checked (session only).
export async function saveMessage(plan, msg) {
  const prev = plan.reports[msg.message_id];
  const path = `/api/plans/${encodeURIComponent(plan.brief_id)}/messages/${encodeURIComponent(msg.message_id)}`;
  let report, persisted = true;
  try {
    ({ report } = await api("PUT", path, msg));
  } catch (e) {
    if (e.status !== 404 && e.status !== 405) throw e;
    persisted = false;
    report = await api("POST", "/api/validate", { brief_id: plan.brief_id, message: msg, with_judge: false });
  }
  // The server gives the judge score back when the saved text is the text it judged (an edit reverted). Any other
  // edit has no score yet; the last one stays as context.
  const scored = report.judge_score !== null && report.judge_score !== undefined;
  const judgedBefore = report.judged?.score ?? prev?.judge_score ?? prev?.judge_before ?? null;
  plan.reports[msg.message_id] = scored || judgedBefore === null ? report : { ...report, judge_score: null, judge_notes: null, judge_stale: true, judge_before: judgedBefore };
  if (persisted) refreshPlanReport(plan);
  emit("plan", plan.brief_id);
  return { report: plan.reports[msg.message_id], persisted };
}

// The PUT route re-runs plan-level checks server-side; pull the new PLAN report without touching local edits.
async function refreshPlanReport(plan) {
  try {
    const fresh = await api("GET", `/api/plans/${encodeURIComponent(plan.brief_id)}`);
    if (fresh?.reports?.PLAN) {
      plan.reports.PLAN = fresh.reports.PLAN;
      emit("plan", plan.brief_id);
    }
  } catch {
    // The edit itself is saved; a stale plan-level summary is refreshed on the next load.
  }
}

// ---------- compose run ----------

// What a replace throws away: messages, creatives, and the creatives Brand QA checked in this session.
export function replaceSummary(plan) {
  return { messages: plan.messages.length, creatives: plan.creatives.length, checked: plan.creatives.filter((c) => qaVerdict(c) === "checked").length };
}

// A campaign that already has a plan stops at a confirm step (job.status "confirm", job.replaces) before anything is
// saved; only confirmReplace sends replace: true. A 409 from the server (a plan written elsewhere meanwhile) lands on
// the same confirm step.
export async function startCompose(brief, { replace = false } = {}) {
  const opts = optionsFor(brief.brief_id);
  const model = MODELS[opts.model];
  const job = { startedAt: Date.now(), finishedAt: null, status: "queued", model, log: [], error: null, run: null, brief };
  const line = (text) => {
    if (text && text !== job.log.at(-1)?.text) job.log.push({ t: Date.now(), text });
  };
  const confirm = (summary) => {
    Object.assign(job, { status: "confirm", replaces: summary, finishedAt: Date.now() });
    emit("compose", brief.brief_id);
  };
  store.compose.set(brief.brief_id, job);
  emit("compose", brief.brief_id);
  try {
    const existing = replace ? null : await loadPlan(brief.brief_id);
    if (existing) return confirm(replaceSummary(existing));
    line("Saving brief");
    emit("compose", brief.brief_id);
    const saved = await api("POST", "/api/briefs", { ...brief, status: brief.status === "draft" ? "ready" : brief.status });
    putBrief(saved);
    line(`Brief ${brief.brief_id} saved`);
    const plan = await tracked({ kind: "generate_plan", briefId: brief.brief_id, model }, "POST", "/api/plans/generate", {
      brief_id: brief.brief_id, model, with_judge: true,
      variants_per_message: opts.variants, audience_variants: opts.audiences, rerun: opts.rerun, replace,
    }, (progress, run) => {
      job.run = run.run_id;
      job.status = run.status === "queued" ? "queued" : "running";
      line(progress === "queued" ? "Queued, waiting for a worker" : progress);
      emit("compose", brief.brief_id);
    });
    store.plans.set(brief.brief_id, plan);
    resetVisuals(plan);
    putBrief({ ...store.briefs.get(brief.brief_id), status: "generated" });
    opts.rerun = false;
    line(`Plan ready: ${plan.messages.length} messages, ${plan.creatives.length} creatives`);
    Object.assign(job, { status: "done", finishedAt: Date.now() });
  } catch (e) {
    if (e.status === 409 && e.detail?.replaces) {
      const known = store.plans.get(brief.brief_id);
      return confirm(known ? replaceSummary(known) : { ...e.detail.replaces, checked: 0 });
    }
    line(`Error: ${e.message || e}`);
    Object.assign(job, { status: "error", error: String(e.message || e), finishedAt: Date.now() });
  }
  emit("compose", brief.brief_id);
}

export const confirmReplace = (briefId) => startCompose(store.compose.get(briefId).brief, { replace: true });

export function cancelReplace(briefId) {
  store.compose.delete(briefId);
  emit("compose", briefId);
}

// ---------- health ----------

// GET /api/health; the nav shows a chip while trace export is failing.
export async function loadHealth() {
  try {
    store.health = await api("GET", "/api/health");
  } catch {
    store.health = null;
  }
  emit("health");
  return store.health;
}

// ---------- creative backgrounds ----------

// Runs at most n jobs at once; each job is a function returning a promise.
function limiter(n) {
  const waiting = [];
  let active = 0;
  const pump = () => {
    while (active < n && waiting.length) {
      active += 1;
      waiting.shift()().finally(() => {
        active -= 1;
        pump();
      });
    }
  };
  return (job) => {
    waiting.push(job);
    pump();
  };
}

const paintSlot = limiter(3);
const qaSlot = limiter(3);

function resetVisuals(plan) {
  for (const c of plan.creatives) {
    store.visuals.delete(c.creative_id);
    store.qa.delete(c.creative_id);
  }
}

export function visualOf(creative) {
  return store.visuals.get(creative.creative_id) ?? { status: creative.background_path ? "done" : "idle", progress: "", error: null };
}

function setVisual(creative, patch) {
  store.visuals.set(creative.creative_id, { ...visualOf(creative), ...patch });
  emit("visual", creative.creative_id);
}

export function queuePaint(plan, creatives, opts = {}) {
  for (const c of creatives) {
    if (["queued", "painting"].includes(visualOf(c).status)) continue;
    forgetQa(c);
    setVisual(c, { status: "queued", progress: "Waiting for a free slot", error: null });
    paintSlot(() => paint({ plan, creative: c, opts }));
  }
}

async function paint({ plan, creative, opts }) {
  setVisual(creative, { status: "painting", progress: "Starting" });
  try {
    const label = creativeTag(store.briefs.get(plan.brief_id), creative, " ");
    const updated = await tracked({ kind: "background", briefId: plan.brief_id, model: opts.fast ? MODELS.imageFast : MODELS.image, label },
      "POST", `/api/creatives/${encodeURIComponent(creative.creative_id)}/background`,
      { fast: !!opts.fast, art_direction: opts.artDirection || undefined },
      (progress) => setVisual(creative, { status: "painting", progress }));
    Object.assign(plan.creatives.find((c) => c.creative_id === creative.creative_id), { ...updated, qa: null });
    setVisual(creative, { status: "done", progress: "" });
    runQa(plan, updated);
  } catch (e) {
    setVisual(creative, { status: "error", error: String(e.message || e) });
  }
}

const qaSeq = new Map(); // creative_id -> latest QA request, so a slow older check never overwrites a newer one

// A verdict saved on the creative (creative.qa, from PUT /api/creatives/{id}/qa) seeds the session entry on first read,
// so a reload shows the same result without another read-back.
export function qaOf(creative) {
  if (!store.qa.has(creative.creative_id) && creative.qa) {
    store.qa.set(creative.creative_id, { status: "done", findings: creative.qa.findings, error: null });
  }
  return store.qa.get(creative.creative_id) ?? { status: "idle", findings: [], error: null };
}

// checked: Brand QA read back every file this creative prints and none has an error. A result is dropped whenever
// the scene or the copy changes, so "checked" always describes the current image.
export function qaVerdict(creative) {
  const qa = qaOf(creative);
  if (qa.status === "running") return "running";
  if (qa.status === "error") return "failed";
  if (qa.status !== "done" || !qa.findings.length) return "unchecked";
  return qa.findings.every((f) => f.report.passed && !f.report.issues.some((i) => i.severity === "error")) ? "checked" : "issues";
}

export function forgetQa(creative) {
  creative.qa = null;
  if (!store.qa.has(creative.creative_id)) return;
  qaSeq.set(creative.creative_id, (qaSeq.get(creative.creative_id) ?? 0) + 1);
  store.qa.delete(creative.creative_id);
  emit("qa", creative.creative_id);
}

// Saves the finished read-back on the creative so a reload shows the same verdict. The server refuses it (409) when the
// copy or the scene changed while the check ran; the check then has to run again.
async function saveQa(plan, creative, findings) {
  const body = { findings, background_path: creative.background_path, copy_th: creative.copy_th, copy_en: creative.copy_en };
  try {
    const saved = await api("PUT", `/api/creatives/${encodeURIComponent(creative.creative_id)}/qa`, body);
    for (const c of [creative, plan.creatives.find((x) => x.creative_id === creative.creative_id)]) if (c) c.qa = saved;
  } catch (e) {
    console.warn("Brand QA verdict not saved", e);
  }
}

// Brand QA for many creatives, three at a time. Creatives whose scene is still painting are checked when it lands.
export function queueQa(plan, creatives) {
  for (const c of creatives) {
    if (qaOf(c).status === "running" || ["queued", "painting"].includes(visualOf(c).status)) continue;
    store.qa.set(c.creative_id, { status: "running", findings: [], error: null });
    emit("qa", c.creative_id);
    qaSlot(() => runQa(plan, c));
  }
}

// Brand QA on the exact PNGs the composer prints, one per creative language.
export async function runQa(plan, creative) {
  const brief = store.briefs.get(plan.brief_id);
  const langs = (brief?.creative_languages ?? ["th", "en"]).filter((l) => l !== "bilingual");
  const seq = (qaSeq.get(creative.creative_id) ?? 0) + 1;
  qaSeq.set(creative.creative_id, seq);
  const current = () => qaSeq.get(creative.creative_id) === seq;
  store.qa.set(creative.creative_id, { status: "running", findings: [], error: null });
  emit("qa", creative.creative_id);
  try {
    const findings = [];
    for (const lang of langs) {
      const { blob } = await renderBlob(creative, lang, { backgroundUrl: assetUrl(creative.background_path) });
      const form = new FormData();
      form.append("brief_id", plan.brief_id);
      form.append("file", blob, fileName(creative, lang));
      const label = `${creativeTag(brief, creative, " ")} ${lang.toUpperCase()}`;
      findings.push(await tracked({ kind: "qa_creative", briefId: plan.brief_id, model: MODELS.vision, label }, "POST", "/api/qa/creative", form));
    }
    if (!current()) return;
    store.qa.set(creative.creative_id, { status: "done", findings, error: null });
    if (findings.length) saveQa(plan, creative, findings);
  } catch (e) {
    if (!current()) return;
    store.qa.set(creative.creative_id, { status: "error", findings: [], error: String(e.message || e) });
  }
  emit("qa", creative.creative_id);
}

export function qaIssues(creative) {
  return qaOf(creative).findings.flatMap((f) => f.report.issues.map((i) => ({ ...i, file: f.file_name })));
}
