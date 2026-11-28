import { clear, h } from "../dom.js";
import { ago, campaignName, clock, fullTime, messageTag, middleTruncate } from "../format.js";
import { runKindLabel, shortModel } from "../labels.js";
import { store, mergedRuns, loadRunLog } from "../store.js";
import { pageHead, pill, empty, segmented } from "./common.js";

const FILTERS = ["All", "Errors", "Comm plan", "Rewrite", "Scene", "Brand QA", "Draft brief"];
const PAGE = 50;
const GROUP_GAP_MS = 15 * 60 * 1000;
const STEP_OF = { generate_plan: "compose", background: "creatives", qa_creative: "creatives", regenerate_message: "journey", draft_brief: "facts", qa_samples: null };
const MESSAGE_ID = /^(?:SMS|MMS|PNS)-S\d+$/;
const CREATIVE_TAIL = /^((?:SMS|MMS|PNS)-S\d+)-V(\d+)$/;
const num = (n) => Number(n).toLocaleString("en-US");
const isoOf = (ms) => new Date(ms).toISOString();

export const tokens = (u) => (u ? `${num(u.prompt_tokens)} in · ${num(u.completion_tokens)} out` : null);
export const duration = (r) => (r.startedAt ? clock((r.finishedAt ?? Date.now()) - r.startedAt) : "—");
export const runStatus = (r) => pill(r.status, r.status === "running" ? "Running" : r.status === "queued" ? "Queued" : r.status === "done" ? "Done" : r.status === "error" ? "Error" : r.status);
// In a dense table a finished run is the normal case: a dot says it; running and failed runs keep the pill.
const statusCell = (r) => (r.status === "done" ? h("span.status-dot.done", { role: "img", "aria-label": "Done", title: "Done" }) : runStatus(r));

// Source note shown under every run list: where the rows come from and whether the history route answered.
export function sourceNote(scope = "all") {
  const log = store.runLog;
  if (log.status === "error") return h("p.field-error", `Run history could not be read (${log.error}). Showing runs from this browser session.`);
  if (log.missing) return h("p.muted.small", "Run history is not available. Showing runs started in this browser session.");
  return h("p.muted.small", scope === "campaign" ? "Runs for this campaign, including batch jobs." : "Every run, including batch jobs.");
}

// What the run worked on, in words. Session rows already carry a human label; server rows carry the raw target id.
function targetText(r) {
  const t = String(r.label ?? "");
  if (!t) return "";
  if (r.kind === "draft_brief") return store.offers?.find((o) => o.offering_id === t)?.offering_name ?? t;
  const brief = store.briefs.get(r.briefId);
  if (MESSAGE_ID.test(t)) return messageTag(brief, t);
  // Creative ids are "<brief id>-<channel>-<stage>-V<n>"; the brief id is already in the campaign column.
  const tail = r.briefId && t.startsWith(`${r.briefId}-`) ? CREATIVE_TAIL.exec(t.slice(r.briefId.length + 1)) : null;
  return tail ? `${messageTag(brief, tail[1])} V${tail[2]}` : t;
}

// Launch day for telling two plans of the same product apart: "23 Nov". Fixed month names, since en-GB writes "Sept".
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const shortDay = (iso) => {
  const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(iso ?? "");
  return m ? `${Number(m[2])} ${MONTHS[Number(m[1]) - 1]}` : "";
};

// Plans that share a name (an original and its rerun) get the launch day appended.
function campaignLabeler() {
  const counts = new Map();
  for (const b of store.briefs.values()) counts.set(campaignName(b), (counts.get(campaignName(b)) ?? 0) + 1);
  return (brief) => {
    const name = campaignName(brief);
    const day = shortDay(brief.launch_date);
    return counts.get(name) > 1 && day ? `${name} · ${day}` : name;
  };
}

// Failed and finished runs group separately; a running run never folds into a finished group.
const statusClass = (r) => (r.status === "error" ? "error" : r.status === "done" ? "done" : "active");
const keyOf = (r) => r.id ?? `local-${r.startedAt}-${r.kind}`;

// Consecutive rows (the list is newest first) with the same kind, campaign and status class, each started within
// 15 minutes of the row before it, form one group. A lone row stays a plain row.
function groupRuns(rows) {
  const groups = [];
  for (const r of rows) {
    const last = groups.at(-1);
    const prev = last?.runs.at(-1);
    if (last && prev.kind === r.kind && prev.briefId === r.briefId && last.cls === statusClass(r) && Math.abs(prev.startedAt - r.startedAt) <= GROUP_GAP_MS) last.runs.push(r);
    else groups.push({ runs: [r], cls: statusClass(r) });
  }
  return groups;
}

// "SMS · D1+5, MMS · D0 +16 more": the first two distinct targets, then how many distinct ones are left.
function targetSummary(runs) {
  const labels = [...new Set(runs.map(targetText).filter(Boolean))];
  return labels.length <= 2 ? labels.join(", ") : `${labels.slice(0, 2).join(", ")} +${labels.length - 2} more`;
}

const sumUsage = (runs) => {
  const used = runs.map((r) => r.usage).filter(Boolean);
  return used.length ? used.reduce((t, u) => ({ prompt_tokens: t.prompt_tokens + u.prompt_tokens, completion_tokens: t.completion_tokens + u.completion_tokens }), { prompt_tokens: 0, completion_tokens: 0 }) : null;
};

// The step a run belongs to: its campaign and step, or the Brand QA page for runs with no step of their own.
const stepHref = (brief, kind) => (STEP_OF[kind] ? `#/c/${encodeURIComponent(brief.brief_id)}/${STEP_OF[kind]}` : "#/qa");

function startedCell(r) {
  return r.startedAt ? h("td.mono", { title: fullTime(isoOf(r.startedAt)) }, ago(isoOf(r.startedAt))) : h("td.mono", "—");
}

// The campaign link stays in every row; the whole row also goes to the same step.
function campaignCell(r, brief, campaignOf) {
  if (!brief) return h("td.campaign", h("span.muted", r.briefId ? "Other campaign" : "—"));
  return h("td.campaign", h("a.row-link", { href: stepHref(brief, r.kind) }, campaignOf(brief)));
}

function targetCell(r) {
  if (r.error) return h("td.small.target", { title: [targetText(r), r.error].filter(Boolean).join("\n") }, h("span.field-error", middleTruncate(r.error, 48)));
  const t = targetText(r);
  return h("td.small.target", { title: t }, t ? middleTruncate(t, 40) : h("span.muted", "—"));
}

export function renderRuns(root, ctx) {
  const body = h("div.table-wrap");
  const note = h("div.runs-note");
  const expanded = new Set();
  let kind = "All";
  let shown = PAGE;
  const counts = h("span.muted.small.mono.counts");
  root.append(pageHead("Runs", "Every model and image run, newest first. Failed runs stay listed with their error.",
    [counts, segmented("Filter by kind", FILTERS.map((k) => [k, k]), kind, (v) => (kind = v, shown = PAGE, draw()), { small: true })]), body, note);

  function skeleton() {
    return h("table.table.runs-table", head(true), h("tbody", [0, 1, 2, 3, 4].map(() => h("tr.skeleton-row", { "aria-hidden": "true" },
      Array.from({ length: 8 }, () => h("td", h("span.skeleton-line")))))));
  }

  function head(withTokens) {
    return h("thead", h("tr", ["", "Kind", "Campaign", "Target", "Started", "Duration", "Model", withTokens ? "Tokens" : null].filter((t) => t !== null)
      .map((t) => h("th", { scope: "col", class: t ? "" : "col-status" }, t || h("span.sr-only", "Status")))));
  }

  // Click and Enter run the same action. A click on the campaign link or the caret belongs to that control, and
  // Enter on a focused control is that control's own activation, so the row ignores both.
  const activable = (act) => ({
    tabindex: "0",
    onclick: (e) => { if (!e.target.closest("a, button")) act(); },
    onkeydown: (e) => { if (e.key === "Enter" && e.target === e.currentTarget) act(); },
  });

  function runRow(r, { brief, campaignOf, withTokens, child = false }) {
    const go = brief ? () => { location.hash = stepHref(brief, r.kind); } : null;
    return h(`tr.run-row${child ? ".run-child" : ""}`, {
      title: [`Run id ${r.id ?? "not started"}`, r.briefId ? `Campaign id ${r.briefId}` : null].filter(Boolean).join("\n"),
      "data-focus": `r-${keyOf(r)}`,
      ...(go ? activable(go) : {}),
    },
    h("td.col-status", statusCell(r)),
    h("td.run-kind", runKindLabel(r.kind)),
    campaignCell(r, brief, campaignOf),
    targetCell(r),
    startedCell(r),
    h("td.mono", duration(r)),
    h("td.mono.small", { title: r.model ?? "" }, shortModel(r.model) || "—"),
    withTokens ? h("td.mono.small", tokens(r.usage) ?? h("span.muted", "—")) : null);
  }

  function groupRow(g, { key, withTokens, campaignOf }) {
    const { runs } = g;
    const [newest] = runs;
    const oldest = runs.at(-1);
    const brief = store.briefs.get(newest.briefId);
    const isOpen = expanded.has(key);
    const label = runKindLabel(newest.kind);
    const running = runs.some((r) => !r.finishedAt);
    const finishedAt = running ? null : Math.max(...runs.map((r) => r.finishedAt));
    const timed = runs.filter((r) => r.finishedAt);
    const avg = timed.length ? clock(timed.reduce((s, r) => s + (r.finishedAt - r.startedAt), 0) / timed.length) : null;
    const models = [...new Set(runs.map((r) => r.model).filter(Boolean))];
    const summary = targetSummary(runs);
    const toggle = () => { if (expanded.has(key)) expanded.delete(key); else expanded.add(key); draw(); };
    const failure = runs.find((r) => r.error)?.error;
    const targetTd = g.cls === "error"
      ? h("td.small.target", { title: failure ?? "" }, h("span.field-error", middleTruncate(failure ?? "", 48)), summary ? h("span.sub", summary) : null)
      : h("td.small.target", { title: summary }, summary || h("span.muted", "—"));
    return h("tr.run-row.run-group", {
      title: `Newest ${fullTime(isoOf(newest.startedAt))}. Oldest ${fullTime(isoOf(oldest.startedAt))}.`,
      "data-focus": `g-${key}`,
      ...activable(toggle),
    },
    h("td.col-status", statusCell(newest)),
    h("td.run-kind",
      h("button.run-caret", {
        type: "button", "aria-expanded": String(isOpen), "aria-label": `${isOpen ? "Hide" : "Show"} ${runs.length} ${label} runs`,
        "data-focus": `g-${key}-toggle`, onclick: (e) => { e.stopPropagation(); toggle(); },
      }, h("span.caret", { "aria-hidden": "true" })),
      label, h("span.run-count.mono", `×${runs.length}`)),
    campaignCell(newest, brief, campaignOf),
    targetTd,
    startedCell(newest),
    h("td.mono", { title: avg ? `${avg} on average per run` : "" }, duration({ startedAt: oldest.startedAt, finishedAt })),
    h("td.mono.small", { title: models.join(", ") }, models.length > 1 ? `${models.length} models` : shortModel(models[0]) || "—"),
    withTokens ? h("td.mono.small", tokens(sumUsage(runs)) ?? h("span.muted", "—")) : null);
  }

  function emptyState(all) {
    if (kind === "Errors") return empty("No failed runs", "Every run in this list finished without an error.");
    return all.length ? empty(`No ${kind.toLowerCase()} runs`, "Pick another kind above to see the rest.")
      : empty("No runs yet", "Runs appear here when you draft a brief, compose a plan, paint a scene or check a creative.", h("a.btn.primary", { href: "#/new" }, "New campaign"));
  }

  function draw() {
    const all = mergedRuns();
    const rows = all.filter((r) => kind === "All" || (kind === "Errors" ? r.status === "error" : runKindLabel(r.kind) === kind));
    const active = all.filter((r) => !r.finishedAt && r.status !== "error").length;
    counts.textContent = `${all.length} runs${active ? ` · ${active} running` : ""}`;
    clear(note, sourceNote());
    if (store.runLog.status === "loading" && !all.length) {
      clear(body, skeleton());
      return;
    }
    if (!rows.length) {
      clear(body, emptyState(all));
      return;
    }
    // The page redraws every second while runs are active; keep keyboard focus on the element that had it.
    const focused = body.contains(document.activeElement) ? document.activeElement.closest?.("[data-focus]")?.dataset.focus : null;
    const groups = groupRuns(rows);
    const page = groups.slice(0, shown);
    // Tokens show when any run in this filter has them, so the column does not come and go while paging.
    const withTokens = rows.some((r) => r.usage);
    const campaignOf = campaignLabeler();
    const trs = page.flatMap((g) => {
      if (g.runs.length === 1) return [runRow(g.runs[0], { brief: store.briefs.get(g.runs[0].briefId), campaignOf, withTokens })];
      const key = keyOf(g.runs.at(-1));
      const children = expanded.has(key) ? g.runs.map((r) => runRow(r, { brief: store.briefs.get(r.briefId), campaignOf, withTokens, child: true })) : [];
      return [groupRow(g, { key, withTokens, campaignOf }), ...children];
    });
    clear(body, h("table.table.runs-table", head(withTokens), h("tbody", trs)),
      groups.length > shown ? h("div.table-more", h("button.btn.secondary.small", { type: "button", "data-focus": "more", onclick: () => ((shown += PAGE), draw()) }, `Show ${Math.min(PAGE, groups.length - shown)} more`),
        h("span.muted.small", `${Math.min(shown, groups.length)} of ${groups.length} rows`)) : null);
    if (focused) body.querySelector(`[data-focus="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
  draw();
  ctx.on("runs", draw);
  ctx.on("runlog", draw);
  loadRunLog();
  const tick = setInterval(() => store.runs.some((r) => !r.finishedAt) && draw(), 1000);
  const poll = setInterval(() => store.runs.some((r) => !r.finishedAt) && loadRunLog(), 5000);
  const refresh = setInterval(() => loadRunLog(), 15000);
  ctx.onCleanup(() => (clearInterval(tick), clearInterval(poll), clearInterval(refresh)));
}
