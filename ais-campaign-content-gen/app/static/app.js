import { api, MOCK } from "./api.js";
import { clear, h, toast } from "./dom.js";
import { ensureFonts } from "./composer.js";
import { store, on, loadPlan, putBrief, markVisited, visualOf, qaVerdict, queuePaint, mergedRuns, loadRunLog, optionsFor, loadHealth } from "./store.js";
import { openPalette, paletteOpen, repaintPalette } from "./palette.js";
import { runKindLabel, shortModel, factsLocked, isApproved, lifecycle } from "./labels.js";
import { campaignName, segmentShort, segmentText, traceChip } from "./format.js";
import { errorDetail, errorState } from "./views/common.js";
import { renderOverview } from "./views/overview.js";
import { renderOffer, renderOffersPage } from "./views/offer.js";
import { renderFacts, missingFacts } from "./views/facts.js";
import { renderCompose } from "./views/compose.js";
import { renderJourney } from "./views/journey.js";
import { renderCreatives } from "./views/creatives.js";
import { renderLaunch } from "./views/launch.js";
import { renderRuns, runStatus, duration, tokens, sourceNote } from "./views/runs.js";
import { renderQa } from "./views/qa.js";
import { renderReview } from "./views/review.js";
import { renderAsk } from "./views/ask.js";
import { renderSettings } from "./views/settings.js";

const STEPS = [
  { key: "offer", label: "Offer", render: renderOffer },
  { key: "facts", label: "Facts", render: renderFacts },
  { key: "compose", label: "Compose", render: renderCompose },
  { key: "journey", label: "Journey", render: renderJourney },
  { key: "creatives", label: "Creatives", render: renderCreatives },
  { key: "review", label: "Review", render: renderReview },
  { key: "launch", label: "Launch pack", render: renderLaunch },
];

// Views other agents own load on demand; until a module ships, the page says so instead of failing.
function lazyPage(path, names, title) {
  return async (root, ctx) => {
    let render = null;
    try {
      const mod = await import(path);
      render = names.map((n) => mod[n]).find((f) => typeof f === "function") ?? null;
    } catch {
      render = null;
    }
    if (ctx.stale()) return;
    if (render) return render(root, ctx);
    root.append(h("div.empty", h("h2", `${title} is coming soon`), h("p", "This page ships with the next release of Campaign Studio."), h("a.btn.secondary", { href: "#/" }, "Back to campaigns")));
  };
}
const PAGES = {
  campaigns: { label: "Campaigns", render: renderOverview, href: "#/", key: "C" },
  offers: { label: "Offers", render: renderOffersPage, href: "#/offers", key: "O" },
  styles: { label: "Style kits", render: lazyPage("./views/styles.js", ["renderStyles", "renderStyleKits", "render", "default"], "Style kits"), href: "#/styles", key: "Y" },
  ask: { label: "Ask (Genie)", render: renderAsk, href: "#/ask", key: "G" },
  qa: { label: "Brand QA", render: renderQa, href: "#/qa", key: "Q" },
  runs: { label: "Runs", render: renderRuns, href: "#/runs", key: "R" },
  platform: { label: "Platform", render: lazyPage("./views/platform.js", ["renderPlatform"], "Platform"), href: "#/platform", key: "P" },
  settings: { label: "Settings", render: renderSettings, href: "#/settings", key: "," },
};
const indexOf = (key) => STEPS.findIndex((s) => s.key === key);
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform);
const MOD = IS_MAC ? "⌘" : "Ctrl ";

// Routes: #/ campaigns, #/new (describe) and #/new/nbo (ranked offer) step 1 without a brief, #/c/<id>/<step>, and #/<page> for every other nav page.
function parseHash() {
  const m = /^#\/c\/([^/]+)\/([a-z]+)/.exec(location.hash);
  if (m && indexOf(m[2]) >= 0) return { page: "flow", briefId: decodeURIComponent(m[1]), step: m[2] };
  const start = /^#\/new(?:\/(nbo))?$/.exec(location.hash);
  if (start) return { page: "flow", briefId: null, step: "offer", source: start[1] ?? "describe" };
  const p = /^#\/([a-z]+)(?:\?.*)?$/.exec(location.hash)?.[1];
  return { page: p in PAGES ? p : "campaigns", briefId: null, step: null };
}
let route = parseHash();

const startHref = (source) => (source === "nbo" ? "#/new/nbo" : "#/new");
const stepHref = (step, briefId) => (briefId ? `#/c/${encodeURIComponent(briefId)}/${step}` : startHref(route.source));

function go(step, briefId = route.briefId) {
  const hash = stepHref(step, briefId);
  if (location.hash === hash) render();
  else location.hash = hash;
}

function reachable(brief, stepKey) {
  if (stepKey === "offer") return true;
  if (!brief) return false;
  const plan = store.plans.get(brief.brief_id);
  if (stepKey === "facts") return true;
  if (stepKey === "compose") return !!plan || store.compose.has(brief.brief_id) || (factsLocked(brief.status) && missingFacts(brief).length === 0);
  return !!plan;
}

function stepStates() {
  const brief = store.briefs.get(route.briefId);
  const plan = brief ? store.plans.get(brief.brief_id) : null;
  const visited = store.visited.get(route.briefId) ?? new Set();
  const done = {
    offer: !!brief,
    facts: !!brief && factsLocked(brief.status),
    compose: !!plan,
    journey: !!plan && (visited.has("creatives") || plan.creatives.some((c) => visualOf(c).status === "done")),
    creatives: !!plan && plan.creatives.length > 0 && plan.creatives.every((c) => visualOf(c).status === "done" && qaVerdict(c) === "checked"),
    review: !!brief && isApproved(brief.status),
    launch: !!brief && lifecycle(brief.status) === "exported",
  };
  return STEPS.map((s) => ({ ...s, state: s.key === route.step ? "current" : done[s.key] ? "done" : reachable(brief, s.key) ? "open" : "locked" }));
}

function svgIcon(d, size = 16) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = d;
  return svg;
}
const CHECK = '<path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>';
const CLOCK = '<circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M8 4.5V8l2.5 1.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/>';

// A campaign that failed to load is recorded here, so the crumb says so instead of showing a skeleton forever.
const briefFailure = new Map();

function crumbWithoutBrief() {
  if (!route.briefId) return h("b", "New campaign");
  const failure = briefFailure.get(route.briefId);
  if (!failure) return h("span.skeleton-line.crumb-wait", { "aria-label": "Loading campaign" });
  return h("b", failure.status === 404 ? "Campaign not found" : "Campaign unavailable");
}

function renderStepper() {
  const el = document.getElementById("stepper");
  if (route.page !== "flow") {
    el.hidden = true;
    return;
  }
  el.hidden = false;
  const brief = store.briefs.get(route.briefId);
  const running = brief && mergedRuns(brief.brief_id).some((r) => !r.finishedAt && r.status !== "error");
  clear(el, h("div.shell.stepper-inner",
    h("div.stepper-title",
      h("div.crumbs", h("a.crumb", { href: "#/" }, "Campaigns"), h("span.crumb-sep", { "aria-hidden": "true" }, "/"),
        brief ? [h("b", campaignName(brief)), h("span.muted.crumb-seg", { title: brief.segment_name }, segmentShort(brief)), copyId(brief.brief_id)]
          : crumbWithoutBrief()),
      brief ? h("button.btn.ghost.small", {
        type: "button", "aria-pressed": String(ui.activity), "aria-controls": "activity", "aria-keyshortcuts": "A", onclick: toggleActivity,
      }, svgIcon(CLOCK, 14), "Activity", running ? h("span.tab-dot", { "aria-label": "runs in progress" }) : null, h("kbd", "A")) : null),
    h("ol.steps", stepStates().map((s, i) => h("li", { class: `step ${s.state}` },
      h(s.state === "locked" ? "span" : "a", {
        class: "step-link",
        href: s.state === "locked" ? undefined : stepHref(s.key, route.briefId),
        "aria-current": s.state === "current" ? "step" : undefined,
        "aria-disabled": s.state === "locked" ? "true" : undefined,
        "aria-keyshortcuts": String(i + 1),
        title: s.state === "locked" ? `Unlocks after ${STEPS[i - 1].label}`
          : s.key === "launch" && !isApproved(brief?.status) ? `${s.label} (press ${i + 1}). Exports unlock after approval on Review.` : `${s.label} (press ${i + 1})`,
      }, h("span.step-num", s.state === "done" ? svgIcon(CHECK, 12) : String(i + 1)), h("span.step-label", s.label)))))));
}

const COPY = '<rect x="5.5" y="5.5" width="8" height="8" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M10.5 3.5v-.5A1.5 1.5 0 0 0 9 1.5H4A1.5 1.5 0 0 0 2.5 3v5A1.5 1.5 0 0 0 4 9.5h.5" fill="none" stroke="currentColor" stroke-width="1.3"/>';

// The campaign id lives in a tooltip; one click copies it for a ticket or the batch job.
function copyId(id) {
  return h("button.crumb-id", {
    type: "button", title: `Campaign id ${id}. Click to copy.`, "aria-label": `Copy campaign id ${id}`,
    onclick: async () => {
      try {
        await navigator.clipboard.writeText(id);
        toast("Campaign id copied");
      } catch {
        toast(`Clipboard is blocked. The campaign id is ${id}.`, "error");
      }
    },
  }, svgIcon(COPY, 13));
}

function renderNav() {
  const active = route.page === "flow" ? "campaigns" : route.page;
  const running = store.runs.some((r) => !r.finishedAt && r.status !== "error");
  clear(document.getElementById("tabs"), Object.entries(PAGES).map(([key, p]) =>
    h("a.tab", { href: p.href, "aria-current": key === active ? "page" : undefined, "aria-keyshortcuts": p.key, title: `${p.label} (${p.key})` },
      p.label, key === "runs" && running ? h("span.tab-dot", { "aria-label": "runs in progress" }) : null)));
}

// ---------- campaign activity: GET /api/runs?brief_id= merged with this session's runs ----------

const ui = { activity: localStorage.getItem("activity") === "1", primary: null };

function toggleActivity() {
  ui.activity = !ui.activity;
  localStorage.setItem("activity", ui.activity ? "1" : "0");
  if (ui.activity && route.briefId) loadRunLog(route.briefId);
  renderStepper();
  renderActivity();
}

function renderActivity() {
  const el = document.getElementById("activity");
  const briefId = route.page === "flow" ? route.briefId : null;
  el.hidden = !(briefId && ui.activity);
  document.body.classList.toggle("with-activity", !el.hidden);
  if (el.hidden) return;
  const rows = mergedRuns(briefId);
  const loading = store.runLog.status === "loading" && !rows.length;
  const open = new Set([...el.querySelectorAll("details.act-group[open]")].map((d) => d.dataset.key));
  // The list rebuilds on every run update; the control that had focus gets it back by its data-focus-key.
  const focused = el.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
  clear(el,
    h("div.act-head", h("h2", "Activity"), h("button.icon-btn", { type: "button", "aria-label": "Close activity", "data-focus-key": "close", onclick: toggleActivity }, "×")),
    loading ? h("ol.act-list", [0, 1, 2].map(() => h("li.act-item.skeleton-row", { "aria-hidden": "true" }, h("span.skeleton-line.wide"), h("span.skeleton-line"))))
      : rows.length ? h("ol.act-list", activityGroups(rows).map((g) => (g.runs.length === 1 ? actItem(g.runs[0]) : actGroup(g, open))))
        : h("p.act-empty", "No runs for this campaign yet. Drafts, compose runs, rewrites, scenes and Brand QA appear here."),
    h("div.act-foot", sourceNote("campaign"), h("a.btn.secondary.small", { href: "#/runs", "data-focus-key": "all-runs" }, "All runs")));
  if (focused) el.querySelector(`[data-focus-key="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
}

const when = (r) => (r.startedAt ? new Date(r.startedAt).toLocaleString("en-GB", { hour12: false, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "Not started");

function actItem(r) {
  return h("li.act-item",
    h("div.act-top", h("b", runKindLabel(r.kind), r.label ? h("span.act-label", ` · ${r.label}`) : null), runStatus(r)),
    h("div.act-meta.mono", h("span", when(r)), h("span", duration(r)), r.model ? h("span", { title: r.model }, shortModel(r.model)) : null, tokens(r.usage) ? h("span", tokens(r.usage)) : null),
    r.error ? h("p.field-error", r.error) : null);
}

// Scenes and Brand QA arrive in batches of 20 or 40; one row per batch keeps the drawer readable.
const BATCHED = new Set(["background", "qa_creative"]);
const BATCH_GAP_MS = 10 * 60 * 1000;

function activityGroups(rows) {
  const groups = [];
  const lastOf = new Map();
  for (const r of rows) {
    const g = BATCHED.has(r.kind) ? lastOf.get(r.kind) : null;
    if (g && g.oldest - (r.startedAt ?? 0) < BATCH_GAP_MS) {
      g.runs.push(r);
      g.oldest = r.startedAt ?? g.oldest;
      continue;
    }
    const ng = { kind: r.kind, runs: [r], oldest: r.startedAt ?? 0 };
    groups.push(ng);
    if (BATCHED.has(r.kind)) lastOf.set(r.kind, ng);
  }
  return groups;
}

function actGroup(g, open) {
  const n = (st) => g.runs.filter((r) => r.status === st).length;
  const running = g.runs.filter((r) => !r.finishedAt && r.status !== "error").length;
  const done = n("done"), failed = n("error");
  const start = Math.min(...g.runs.map((r) => r.startedAt ?? Infinity));
  const end = running ? Date.now() : Math.max(...g.runs.map((r) => r.finishedAt ?? 0));
  const word = g.kind === "qa_creative" ? "passed" : "done";
  const key = `${g.kind}-${start}`;
  const status = failed ? runStatus({ status: "error" }) : running ? runStatus({ status: "running" }) : runStatus({ status: "done" });
  return h("li.act-item.act-batch",
    h("details.act-group", { "data-key": key, open: open.has(key) },
      h("summary", { "data-focus-key": `group-${key}` },
        h("div.act-top", h("b", `${runKindLabel(g.kind)} × ${g.runs.length}`), status),
        h("div.act-meta.mono", h("span", when({ startedAt: start })),
          h("span", `${done} ${word}${failed ? ` · ${failed} failed` : ""}${running ? ` · ${running} running` : ""}`),
          h("span", duration({ startedAt: start, finishedAt: end })))),
      h("ol.act-members", g.runs.map((r) => h("li", { title: r.id ?? "" },
        h("span.act-member-label", r.label || runKindLabel(r.kind)), h("span.mono", duration(r)), runStatus(r),
        r.error ? h("p.field-error", r.error) : null)))));
}

// ---------- the single primary action of the current step, bottom-right ----------

// status: a running job's progress, shown in place of the primary button while there is nothing to press.
function setAction({ hint = "", label, onClick, disabled = false, busy = false, secondary = [], status = null } = {}) {
  const bar = document.getElementById("action");
  ui.primary = label ? { label, onClick, disabled: disabled || busy } : null;
  bar.hidden = !label && !secondary.length && !hint && !status;
  clear(bar, h("div.shell.action-inner",
    h("p.action-hint", hint),
    h("div.action-buttons",
      status ? h("span.action-status", { role: "status" }, h("span.spinner", { "aria-hidden": "true" }), status) : null,
      secondary.map((s) => h("button.btn.secondary", { type: "button", onclick: s.onClick, disabled: s.disabled }, s.label)),
      label ? h("button.btn.primary", { id: "primary-action",
        type: "button", onclick: onClick, disabled: disabled || busy, "aria-busy": busy ? "true" : undefined, "aria-keyshortcuts": "Meta+Enter Control+Enter",
      }, busy ? h("span.spinner", { "aria-hidden": "true" }) : null, label, busy ? null : h("kbd.on-primary", `${MOD}↵`)) : null)));
  repaintPalette();
}

// ---------- command palette and shortcuts ----------

function toggleTheme() {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
}

function startDraft(offer) {
  store.autoDraft = offer.offering_id;
  if (location.hash === "#/new/nbo") render();
  else location.hash = "#/new/nbo";
}

function commands() {
  const out = [];
  const brief = route.page === "flow" ? store.briefs.get(route.briefId) : null;
  const plan = brief ? store.plans.get(brief.brief_id) : null;
  if (ui.primary && !ui.primary.disabled) out.push({ group: "This step", label: ui.primary.label, hint: `${MOD}↵`, run: () => ui.primary?.onClick() });
  if (route.page === "flow") {
    stepStates().forEach((s, i) => s.state !== "locked" && s.state !== "current" && out.push({
      group: "Go to step", label: s.label, hint: String(i + 1), run: () => go(s.key),
    }));
  }
  if (plan) {
    const left = plan.creatives.filter((c) => ["idle", "error"].includes(visualOf(c).status));
    if (left.length) out.push({ group: "Generate", label: `Generate ${left.length} creatives`, sub: "Paints a scene for each", run: () => (queuePaint(plan, left), go("creatives")) });
    out.push({ group: "Generate", label: "Re-run compose with fresh openers", sub: "Weekly re-run", run: () => ((optionsFor(brief.brief_id).rerun = true), go("facts")) });
    out.push({ group: "Export", label: "Open launch pack", sub: "xlsx, zip, Unity Catalog", run: () => go("launch") });
  } else if (brief) {
    out.push({ group: "Generate", label: "Compose the comm plan", run: () => go("facts") });
  }
  if (brief) out.push({ group: "View", label: ui.activity ? "Hide campaign activity" : "Show campaign activity", hint: "A", run: toggleActivity });
  out.push({ group: "View", label: document.documentElement.dataset.theme === "dark" ? "Switch to light theme" : "Switch to dark theme", hint: "⇧T", run: toggleTheme });
  out.push({ group: "View", label: "Keyboard shortcuts", hint: "?", run: showShortcuts });
  Object.entries(PAGES).forEach(([, p]) => out.push({ group: "Go to page", label: p.label, hint: p.key, run: () => (location.hash = p.href) }));
  const toNbo = () => (location.hash = "#/new/nbo");
  out.push({ group: "New campaign", label: "Describe a campaign", hint: "N", run: () => (location.hash = "#/new") });
  out.push({ group: "New campaign", label: "New campaign from an NBO offer", run: toNbo });
  [...store.briefs.values()].forEach((b) => out.push({
    group: "Open campaign", label: campaignName(b), sub: segmentText(b.segment_name),
    run: () => go(store.plans.get(b.brief_id) || ["in_review", "approved", "exported"].includes(lifecycle(b.status)) ? "journey" : "facts", b.brief_id),
  }));
  if (store.offers) {
    // With no query typed, the palette lists the first five offers; a query searches all of them.
    const typed = document.querySelector(".palette-input")?.value.trim() ?? "";
    (typed ? store.offers : store.offers.slice(0, 5)).forEach((o) => out.push({
      group: "New campaign", label: `Draft from ${o.offering_name}`,
      sub: `${o.list_price} ${o.currency} · ${o.ranked_customers.toLocaleString("en-US")} ranked`, run: () => startDraft(o),
    }));
  } else if (store.offersError) {
    out.push({ group: "New campaign", label: "Offers failed to load", sub: errorDetail(store.offersError, "The offer table"), run: toNbo });
  } else {
    out.push({ group: "New campaign", label: "Loading NBO offers…", run: toNbo });
  }
  return out;
}

async function ensureOffers() {
  if (store.offers || store.offersLoading) return;
  store.offersLoading = true;
  try {
    store.offers = await api("GET", "/api/nbo/offers?limit=50");
    store.offersError = null;
  } catch (e) {
    store.offersError = e;
  }
  store.offersLoading = false;
  repaintPalette();
}

function showPalette() {
  ensureOffers();
  openPalette(commands);
}

const typing = (t) => t.closest?.("input, textarea, select, [contenteditable]:not([contenteditable='false'])");

function shortcuts(e) {
  const mod = e.metaKey || e.ctrlKey;
  const overlay = paletteOpen() || document.querySelector(".side-panel.open, .sheet-back");
  if (mod && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (!paletteOpen()) showPalette();
    return;
  }
  if (mod && e.key === "Enter") {
    // A text field that wants ⌘↵ handles it and stops it; anywhere else in a field it must not press the step's action.
    if (e.target.closest?.("textarea, input")) return;
    const btn = document.getElementById("primary-action");
    if (btn && !btn.disabled) {
      e.preventDefault();
      if (document.activeElement && typing(document.activeElement)) document.activeElement.blur();
      btn.click();
    }
    return;
  }
  if (e.key === "Escape" && ui.activity && route.page === "flow" && !overlay && !e.defaultPrevented && !typing(e.target)) {
    e.preventDefault();
    toggleActivity();
    document.querySelector('#stepper button[aria-controls="activity"]')?.focus();
    return;
  }
  if (mod || e.altKey || e.defaultPrevented || typing(e.target) || overlay) return;
  if (e.key === "T" && e.shiftKey) {
    e.preventDefault();
    toggleTheme();
    return;
  }
  if (e.key === "?") {
    e.preventDefault();
    showShortcuts();
    return;
  }
  const k = e.key.toLowerCase();
  if (/^[1-7]$/.test(k) && route.page === "flow") {
    const s = stepStates()[Number(k) - 1];
    if (s.state === "locked") toast(`${s.label} unlocks after the earlier steps.`);
    else go(s.key);
  } else if (k === "n") location.hash = "#/new";
  else if (k === "p") location.hash = "#/platform";
  else if (k === "c") location.hash = "#/";
  else if (k === "r") location.hash = "#/runs";
  else if (k === "q") location.hash = "#/qa";
  else if (k === "o") location.hash = "#/offers";
  else if (k === "y") location.hash = "#/styles";
  else if (k === "g") location.hash = "#/ask";
  else if (k === ",") location.hash = "#/settings";
  else if (k === "a" && route.page === "flow" && route.briefId) toggleActivity();
  else if (k === "/") showPalette();
  else return;
  e.preventDefault();
}

// The keys the app already answers to, in one sheet (?).
const SHORTCUTS = [
  ["Command palette", [`${MOD.trim()}`, "K"]], ["Run this step's primary action", [`${MOD.trim()}`, "↵"]],
  ["Go to step 1 to 7", ["1", "–", "7"]], ["New campaign", ["N"]], ["Campaigns", ["C"]], ["Offers", ["O"]], ["Style kits", ["Y"]],
  ["Ask (Genie)", ["G"]], ["Brand QA", ["Q"]], ["Runs", ["R"]], ["Settings", [","]],
  ["Campaign activity", ["A"]], ["Switch theme", ["⇧", "T"]], ["Move between stages, offers or options", ["←", "→"]],
  ["Previous or next creative in the editor", ["J", "K"]], ["Close a panel or revert an edit", ["Esc"]], ["This sheet", ["?"]],
];

function showShortcuts() {
  if (document.querySelector(".sheet-back")) return;
  const opener = document.activeElement;
  const close = () => {
    back.remove();
    document.removeEventListener("keydown", onKey, true);
    opener?.focus?.();
  };
  const onKey = (e) => {
    if (e.key === "Escape" || e.key === "?") {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  };
  const closeBtn = h("button.icon-btn", { type: "button", "aria-label": "Close shortcuts", onclick: close }, "×");
  const back = h("div.palette-back.sheet-back", { onmousedown: (e) => e.target === back && close() },
    h("div.palette.sheet", { role: "dialog", "aria-modal": "true", "aria-labelledby": "sheet-title" },
      h("header.sheet-head", h("h2", { id: "sheet-title" }, "Keyboard shortcuts"), closeBtn),
      h("dl.sheet-list", SHORTCUTS.map(([what, keys]) => h("div.sheet-row", h("dt", what), h("dd", keys.map((k) => (k === "–" ? h("span.muted", " to ") : h("kbd", k)))))))));
  document.body.append(back);
  document.addEventListener("keydown", onKey, true);
  closeBtn.focus();
}

// ---------- render ----------

let cleanup = [];
let token = 0;

let lastHash = null;

async function render() {
  route = parseHash();
  if (location.hash !== lastHash) {
    lastHash = location.hash;
    window.scrollTo(0, 0);
  }
  cleanup.forEach((fn) => fn());
  cleanup = [];
  const my = ++token;
  const view = document.getElementById("view");
  setAction();
  renderNav();
  renderActivity();
  if (route.page === "flow" && route.briefId && ui.activity) loadRunLog(route.briefId);
  const ctx = {
    get brief() {
      return store.briefs.get(route.briefId) ?? null;
    },
    get plan() {
      return store.plans.get(route.briefId) ?? null;
    },
    source: route.source,
    go,
    action: (spec) => my === token && setAction(spec),
    stale: () => my !== token,
    on: (topic, fn) => cleanup.push(on(topic, fn)),
    onCleanup: (fn) => cleanup.push(fn),
    refreshRail: () => my === token && renderStepper(),
  };
  if (route.page !== "flow") {
    renderStepper();
    document.title = `${PAGES[route.page].label} · AIS Campaign Studio`;
    view.className = `view shell page-${route.page}`;
    clear(view);
    await PAGES[route.page].render(view, ctx);
    return;
  }
  if (route.briefId && !store.briefs.has(route.briefId)) {
    briefFailure.delete(route.briefId);
    renderStepper();
    clear(view, h("div.loading-page", { role: "status" }, h("span.spinner", { "aria-hidden": "true" }), "Loading the campaign"));
    try {
      putBrief(await api("GET", `/api/briefs/${encodeURIComponent(route.briefId)}`));
    } catch (e) {
      briefFailure.set(route.briefId, e);
      if (my !== token) return;
      renderStepper();
      clear(view, e.status === 404
        ? h("div.empty", h("h2", "Campaign not found"), h("p", `No campaign has the id ${route.briefId}. It may have been created in a session that has ended.`), h("a.btn.primary", { href: "#/" }, "Back to campaigns"))
        : errorState("Couldn't load this campaign", e, "The briefs table", { retry: render }));
      return;
    }
  }
  if (route.briefId) {
    if (!store.plans.has(route.briefId)) {
      renderStepper();
      clear(view, h("div.loading-page", { role: "status" }, h("span.spinner", { "aria-hidden": "true" }), "Loading the plan"));
    }
    try {
      await loadPlan(route.briefId);
    } catch (e) {
      if (my === token) toast(`Could not load the plan: ${e.message}`, "error");
    }
    markVisited(route.briefId, route.step);
  }
  if (my !== token) return;
  const step = STEPS[indexOf(route.step)];
  renderStepper();
  document.title = `${step.label} · ${ctx.brief ? `${campaignName(ctx.brief)} · ` : ""}AIS Campaign Studio`;
  view.className = `view shell step-${step.key}`;
  clear(view);
  const brief = ctx.brief;
  if (!reachable(brief, step.key)) {
    const back = stepStates().slice(0, indexOf(step.key)).findLast((s) => s.state !== "locked");
    const noPlan = brief && ["journey", "creatives", "review", "launch"].includes(step.key) && !store.plans.get(brief.brief_id);
    clear(view, h("div.empty",
      h("h2", noPlan ? "No plan yet, compose it" : `${step.label} is not ready yet`),
      h("p", noPlan ? "This campaign has no comm plan. Check the offer facts, then compose to write every message." : "Finish the earlier steps first. The stepper above shows what is done."),
      back ? h("a.btn.primary", { href: stepHref(back.key, route.briefId) }, noPlan ? "Check facts and compose" : `Go to ${back.label}`) : null));
    return;
  }
  try {
    await step.render(view, ctx);
  } catch (e) {
    console.warn(e);
    if (my === token) clear(view, h("div.empty.error-state", { role: "alert" }, h("h2", `Couldn't show ${step.label}`),
      h("p", `${e?.status ? `The server returned HTTP ${e.status}.` : `The page stopped with an error (${String(e?.message || e)}).`} Your campaign and plan were not changed.`),
      h("div.empty-actions", h("button.btn.primary", { type: "button", onclick: render }, "Try again"), h("a.btn.secondary", { href: "#/runs" }, "View runs"))));
  }
}

function renderTraceChip() {
  const el = document.getElementById("trace-chip");
  const chip = traceChip(store.health?.tracing);
  el.hidden = !chip;
  el.title = chip?.title ?? "";
  // A failing export links to Platform, whose MLflow tracing card shows the last error.
  clear(el, chip && !store.health.tracing.ok ? h("a", { href: "#/platform" }, chip.text) : chip?.text ?? "");
}

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
  const btn = document.getElementById("theme");
  btn.setAttribute("aria-label", theme === "dark" ? "Switch to light theme" : "Switch to dark theme");
  btn.setAttribute("aria-pressed", String(theme === "dark"));
  repaintPalette();
}

// brand.json names the nav logo once the file exists, so a missing logo never costs a 404 in the console.
async function loadBrandMark() {
  try {
    const res = await fetch("/static/brand/brand.json", { cache: "no-cache" });
    const file = res.ok ? ((b) => b.logo_ui ?? b.ui_logo)(await res.json()) : null;
    if (!file) return;
    const img = h("img.brand-logo", { src: `/static/brand/${file}`, alt: "AIS", height: "22" });
    img.addEventListener("load", () => {
      const mark = document.querySelector(".brand-mark");
      mark.classList.add("has-logo");
      clear(mark, img);
    }, { once: true });
  } catch {
    // The text mark stays.
  }
}

async function boot() {
  applyTheme(localStorage.getItem("theme") === "dark" ? "dark" : "light");
  document.getElementById("theme").addEventListener("click", toggleTheme);
  document.getElementById("palette-open").addEventListener("click", showPalette);
  document.getElementById("palette-kbd").textContent = `${MOD}K`;
  loadBrandMark();
  if (MOCK) document.querySelector(".workspace").append(h("span.ws-chip", { title: "Offers, plans and scenes come from recorded runs" }, "Sample data"));
  new ResizeObserver(() => {
    const bottom = Math.round(document.querySelector(".nav").offsetHeight + (document.getElementById("stepper").hidden ? 0 : document.getElementById("stepper").offsetHeight));
    document.documentElement.style.setProperty("--chrome-h", `${bottom}px`);
  }).observe(document.getElementById("stepper"));
  window.addEventListener("hashchange", render);
  document.addEventListener("keydown", shortcuts);
  let busyKey = "";
  on("runs", () => {
    const key = store.runs.filter((r) => !r.finishedAt && r.status !== "error").map((r) => r.briefId).join(",");
    if (key !== busyKey) {
      busyKey = key;
      loadHealth();
      renderNav();
      if (route.page === "flow") renderStepper();
    }
    if (route.page === "flow") renderActivity();
  });
  on("runlog", () => route.page === "flow" && renderActivity());
  on("health", renderTraceChip);
  loadHealth();
  setInterval(loadHealth, 60000);
  ensureFonts().catch((e) => toast(`Creative fonts failed to load: ${e.message}`, "error"));
  const view = document.getElementById("view");
  route = parseHash();
  renderNav();
  renderStepper();
  clear(view, h("div.loading-page", { role: "status" }, h("span.spinner", { "aria-hidden": "true" }), "Loading campaigns"));
  try {
    for (const b of await api("GET", "/api/briefs")) store.briefs.set(b.brief_id, b);
  } catch (e) {
    store.briefsError = e;
  }
  render();
}

boot();
