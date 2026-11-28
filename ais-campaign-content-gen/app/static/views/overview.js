import { api } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { ago, fullTime, campaignName, enDate, sortChannels, segmentText, lifecycleOf, STATUS_LABEL, STATUS_ORDER, LIFECYCLE_LEGEND, count } from "../format.js";
import { granularityLabel } from "../labels.js";
import { store, optionsFor, loadPlan, putBrief } from "../store.js";
import { pageHead, empty, errorState, spin } from "./common.js";
import { trustOf } from "./journey.js";

const HAS_PLAN = new Set(["in_review", "approved", "exported"]);
const filters = { status: "", segment: "", granularity: "" };
let importState = null; // {file, preview, dropPath, runId, run, selected:Set, seg, gran, creating, error, done}
let importOpen = false; // the Import catalog button opened the panel; it stays open until the preview is discarded

// Message counts by trust kind. "pass" means every fact verified. Notes and errors are reported apart from it.
export function planChecks(plan) {
  const kinds = plan.messages.map((m) => trustOf(m, plan.reports[m.message_id]).kind);
  const n = (kind) => kinds.filter((k) => k === kind).length;
  return { pass: n("pass"), notes: n("warning"), errors: n("error"), unchecked: n("unknown"), total: kinds.length };
}

function checksText(c) {
  return [`${c.pass} pass`, c.notes ? `${c.notes} with notes` : null, c.errors ? count(c.errors, "error") : null, c.unchecked ? `${c.unchecked} not checked` : null]
    .filter(Boolean).join(" · ");
}

// Two campaigns can share a plan and price (a re-run of the same offer). The launch date tells their rows apart.
function nameFor(briefs) {
  const seen = new Map();
  for (const b of briefs) seen.set(campaignName(b), (seen.get(campaignName(b)) ?? 0) + 1);
  return (b) => {
    const name = campaignName(b);
    if ((seen.get(name) ?? 0) < 2 || !b.launch_date) return name;
    return `${name} · ${enDate(b.launch_date).replace(/ \d{4}$/, "")}`;
  };
}

const row2 = { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap" };
const OVERLAY = { position: "fixed", inset: "0", zIndex: 40, display: "grid", placeItems: "center", padding: "24px", background: "color-mix(in srgb, var(--bg) 85%, transparent)" };

export function renderOverview(root, ctx) {
  const importBox = h("div");
  const body = h("div.table-wrap");
  const filterBar = h("div", { style: { ...row2, margin: "8px 0 12px" } });
  let dragDepth = 0;
  let dragging = false;

  function openImport() {
    importOpen = true;
    drawImport();
    importBox.querySelector("input[type=file]")?.click();
  }

  root.append(
    pageHead("Campaigns", "Every campaign starts from an offer. Import the product catalog, describe one offer, or pick a ranked NBO offer.",
      [h("button.btn.primary", { type: "button", onclick: openImport }, "Import catalog"),
        h("a.btn.secondary", { href: "#/new" }, "Describe a campaign"),
        h("a.btn.secondary", { href: "#/new/nbo" }, "Use a ranked NBO offer")]),
    importBox,
    filterBar, body);

  // The dashed zone appears only while a file is dragged over the page, or while the import panel is open.
  const hasFiles = (e) => [...(e.dataTransfer?.types ?? [])].includes("Files");
  const setDragging = (on) => {
    if (dragging === on) return;
    dragging = on;
    drawImport();
  };
  const onDragEnter = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth += 1;
    setDragging(true);
  };
  const onDragOver = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  };
  const onDragLeave = (e) => {
    if (!hasFiles(e)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (!dragDepth) setDragging(false);
  };
  const onDrop = (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    setDragging(false);
    const f = e.dataTransfer.files[0];
    if (f) upload(f);
  };
  window.addEventListener("dragenter", onDragEnter);
  window.addEventListener("dragover", onDragOver);
  window.addEventListener("dragleave", onDragLeave);
  window.addEventListener("drop", onDrop);
  ctx.onCleanup(() => {
    window.removeEventListener("dragenter", onDragEnter);
    window.removeEventListener("dragover", onDragOver);
    window.removeEventListener("dragleave", onDragLeave);
    window.removeEventListener("drop", onDrop);
  });

  function drawImport() {
    clear(importBox, importView(importState, {
      open: importOpen, dragging, onFile: upload, onChange: drawImport, onCreate: create,
      onReset: () => ((importState = null), (importOpen = false), drawImport()),
    }));
  }

  async function upload(file) {
    importOpen = true;
    if (!/\.(xlsx|csv)$/i.test(file.name)) {
      importState = { file, preview: null, selected: new Set(), seg: "", gran: "", error: `${file.name} is not an xlsx or csv file.`, creating: false, run: null };
      drawImport();
      return;
    }
    importState = { file, preview: null, selected: new Set(), seg: "", gran: "", error: null, creating: false, run: null };
    drawImport();
    const form = new FormData();
    form.append("file", file);
    try {
      const res = await api("POST", "/api/offers/import", form);
      Object.assign(importState, { preview: res.preview, dropPath: res.drop_path, runId: res.run_id });
      for (const r of res.preview.rows) if (r.buildable) importState.selected.add(r.key);
      pollRun(importState);
    } catch (e) {
      importState.error = e.detail?.missing ? `${e.message}. Expected header: ${e.detail.expected.join(", ")}` : `Could not import ${file.name}: ${e.message}`;
    }
    if (!ctx.stale()) drawImport();
  }

  async function pollRun(st) {
    while (st === importState && st.runId) {
      try {
        st.run = await api("GET", `/api/runs/${encodeURIComponent(st.runId)}`);
      } catch (e) {
        st.run = { status: "error", error: e.message };
      }
      if (ctx.stale()) return;
      drawImport();
      if (["done", "error"].includes(st.run.status)) return;
      await new Promise((r) => setTimeout(r, 2000));
    }
  }

  async function create() {
    const st = importState;
    const rows = st.preview.rows.filter((r) => st.selected.has(r.key));
    st.creating = true;
    st.error = null;
    drawImport();
    try {
      const res = await api("POST", "/api/offers/to-briefs", {
        offer_keys: rows.map((r) => ({ offer_code: r.offer_code, segment_code: r.segment_code })), drop_path: st.dropPath, lock_facts: !!st.lock,
      });
      res.created.forEach(putBrief);
      toast(`${count(res.created.length, "campaign")} created${res.skipped.length ? `, ${res.skipped.length} skipped` : ""}`, "info");
      st.done = res;
    } catch (e) {
      st.error = `Could not create campaigns: ${e.message}`;
    }
    st.creating = false;
    if (!ctx.stale()) {
      drawImport();
      draw();
    }
  }

  function row(b, nameOf) {
    const status = lifecycleOf(b);
    const plan = store.plans.get(b.brief_id);
    const loading = HAS_PLAN.has(status) && plan === undefined;
    const chans = sortChannels(b.stages.flatMap((s) => s.channels));
    const checks = plan ? planChecks(plan) : null;
    const href = `#/c/${encodeURIComponent(b.brief_id)}/${HAS_PLAN.has(status) ? "journey" : "facts"}`;
    return h("tr", { class: "clickable", onclick: (e) => !e.target.closest("a,button") && (location.hash = href) },
      h("td", h("span.status", { class: status }, h("span.status-dot", { "aria-hidden": "true" }), STATUS_LABEL[status] ?? status)),
      h("td", h("a.row-link", { href, title: `Campaign id ${b.brief_id}\nOffer id ${b.offer.offer_id}` }, nameOf(b))),
      h("td", h("div.seg-cell", { title: b.segment_name }, segmentText(b.segment_name)), b.catalog?.granularity ? h("span.tag.tag-plain", granularityLabel(b.catalog.granularity)) : null),
      h("td", h("span.chan-list", chans.map((c) => h("span.tag", c)))),
      h("td.when", loading ? h("span.skeleton-line") : plan ? h("span", { title: fullTime(plan.generated_at) }, ago(plan.generated_at)) : h("span.muted", "Not run")),
      h("td.mono", loading ? h("span.skeleton-line") : checks ? h("span.checks", { class: checks.errors ? "bad" : checks.notes || checks.unchecked ? "warn" : "ok" }, checksText(checks)) : null),
      h("td.row-actions", HAS_PLAN.has(status) ? h("button.btn.secondary.small", {
        type: "button", title: "Writes fresh openers and concepts that do not repeat the last run",
        onclick: () => {
          optionsFor(b.brief_id).rerun = true;
          ctx.go("facts", b.brief_id);
        },
      }, "Re-run…") : h("a.btn.secondary.small", { href }, status === "ready" ? "Compose" : "Check facts")));
  }

  function drawFilters(briefs) {
    const sel = (label, key, options) => h("label.pfield", { style: { width: "auto" } }, h("span.sr-only", label),
      h("select", { "aria-label": label, onchange: (e) => ((filters[key] = e.target.value), draw()) },
        options.map(([v, t]) => h("option", { value: v, selected: filters[key] === v }, t))));
    const n = (st) => briefs.filter((b) => lifecycleOf(b) === st).length;
    clear(filterBar,
      sel("Status", "status", [["", "All statuses"], ...STATUS_ORDER.map((s) => [s, `${STATUS_LABEL[s]} (${n(s)})`])]),
      sel("Granularity", "granularity", [["", "Any granularity"], ["micro", "Micro"], ["broad", "Broad"]]),
      h("label.pfield", { style: { width: "260px" } }, h("span.sr-only", "Segment"),
        h("input", { type: "search", placeholder: "Filter by segment", value: filters.segment, "aria-label": "Filter by segment",
          oninput: (e) => ((filters.segment = e.target.value), drawTable()) })));
  }

  function visible(briefs) {
    const q = filters.segment.trim().toLowerCase();
    return briefs.filter((b) => (!filters.status || lifecycleOf(b) === filters.status)
      && (!filters.granularity || b.catalog?.granularity === filters.granularity)
      && (!q || `${b.segment_name} ${b.catalog?.segment_code ?? ""}`.toLowerCase().includes(q)));
  }

  function drawTable() {
    const briefs = [...store.briefs.values()];
    const shown = visible(briefs);
    if (!shown.length) {
      clear(body, empty("No campaigns match", "Clear the filters to see every campaign."));
      return;
    }
    const nameOf = nameFor(briefs);
    clear(body, h("table.table",
      h("thead", h("tr",
        h("th", { scope: "col", title: LIFECYCLE_LEGEND }, "Status"),
        ["Campaign", "Segment", "Channels", "Composed", "Checks"].map((t) => h("th", { scope: "col" }, t)),
        h("th", { scope: "col" }, h("span.sr-only", "Actions")))),
      h("tbody", shown.map((b) => row(b, nameOf)))));
  }

  function draw() {
    const briefs = [...store.briefs.values()];
    if (store.briefsError) {
      clear(filterBar);
      clear(body, errorState("Couldn't load campaigns", store.briefsError, "The briefs table", { retry: () => location.reload() }));
      return;
    }
    if (!briefs.length) {
      clear(filterBar);
      clear(body, empty("No campaigns yet", "Import the offer catalog or describe a campaign to start."));
      return;
    }
    drawFilters(briefs);
    drawTable();
  }

  drawImport();
  draw();
  const pending = [...store.briefs.values()].filter((b) => HAS_PLAN.has(lifecycleOf(b)) && !store.plans.has(b.brief_id));
  Promise.all(pending.map((b) => loadPlan(b.brief_id).catch(() => null))).then(() => !ctx.stale() && draw());
  ctx.on("briefs", draw);
}

function importView(st, { open, dragging, onFile, onChange, onCreate, onReset }) {
  const input = h("input", { type: "file", accept: ".xlsx,.csv", hidden: true, "aria-label": "Offer catalog file",
    onchange: (e) => e.target.files[0] && onFile(e.target.files[0]) });
  const zone = h("div.card", {
    role: "button", tabindex: "0", "aria-label": "Drop an offer catalog here or press Enter to choose a file",
    style: { padding: "20px", border: "1px dashed var(--border-strong)", textAlign: "center", cursor: "pointer" },
    onclick: () => input.click(),
    onkeydown: (e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), input.click()),
  }, h("b", st?.file ? st.file.name : "Drop the offer catalog here"), h("p.muted.small", st?.file ? "Drop another file to replace it." : "xlsx or csv, one row per offer x segment, header in row 1"));
  // Files dropped anywhere on the page land on the window listeners, so the zone is only a visual target while dragging.
  if (dragging) return [input, h("div", { style: OVERLAY }, h("div", { style: { width: "100%", maxWidth: "520px" } }, zone))];
  if (!st) return open ? [input, zone] : [input];
  if (st.error && !st.preview) return [input, zone, h("p.field-error", { role: "alert", style: { marginTop: "8px" } }, st.error)];
  if (!st.preview) return [input, zone, h("p.muted", { role: "status", style: { marginTop: "8px" } }, spin(), ` Reading ${st.file.name}`)];

  const p = st.preview;
  const segs = [...new Set(p.rows.map((r) => r.segment_name).filter(Boolean))].sort();
  const match = (r) => (!st.gran || r.granularity === st.gran) && (!st.seg || r.segment_name === st.seg);
  const shown = p.rows.filter(match);
  const pickable = shown.filter((r) => r.buildable);
  const allOn = pickable.length > 0 && pickable.every((r) => st.selected.has(r.key));
  const runText = !st.run ? "Starting the catalog pipeline" : st.run.status === "error" ? `Pipeline: ${st.run.error}` : st.run.progress || st.run.status;
  const issueRows = p.rows.filter((r) => r.issues.length).length;
  const selectedN = p.rows.filter((r) => st.selected.has(r.key)).length;
  const MAX_SHOWN = 300;
  return [input, zone,
    h("section.card", { style: { padding: "16px", marginTop: "12px", display: "grid", gap: "12px" }, "aria-label": "Import preview" },
      h("div", { style: { ...row2, justifyContent: "space-between" } },
        h("div", h("h2.card-title", `${p.file_name}: ${count(p.row_count, "row")}`),
          h("p.card-sub", `${count(issueRows, "row")} with quality issues. Saved to ${st.dropPath}.`)),
        h("span.muted.small", { role: "status" }, st.run && !["done", "error"].includes(st.run.status) ? spin() : null, ` ${runText}`)),
      p.header_warnings.length ? h("details", h("summary.small", count(p.header_warnings.length, "header warning")), h("ul.small", p.header_warnings.map((w) => h("li", w)))) : null,
      h("div", { style: row2 },
        h("label.pfield", { style: { width: "auto" } }, h("span.sr-only", "Granularity"), h("select", { "aria-label": "Preview granularity", onchange: (e) => ((st.gran = e.target.value), onChange()) },
          [["", "Any granularity"], ["micro", "Micro"], ["broad", "Broad"]].map(([v, t]) => h("option", { value: v, selected: st.gran === v }, t)))),
        h("label.pfield", { style: { width: "320px" } }, h("span.sr-only", "Segment"), h("select", { "aria-label": "Preview segment", onchange: (e) => ((st.seg = e.target.value), onChange()) },
          h("option", { value: "" }, `All segments (${segs.length})`), segs.map((s) => h("option", { value: s, selected: st.seg === s }, segmentText(s))))),
        h("button.btn.secondary.small", { type: "button", onclick: () => (pickable.forEach((r) => (allOn ? st.selected.delete(r.key) : st.selected.add(r.key))), onChange()) },
          allOn ? `Clear ${pickable.length} shown` : `Select all ${pickable.length} shown`),
        h("label.fact-check", h("input", { type: "checkbox", checked: !!st.lock, onchange: (e) => (st.lock = e.target.checked) }),
          h("span", "The catalog facts are confirmed (rows with every fact go straight to Ready to compose)"))),
      h("div.table-wrap", { style: { maxHeight: "420px", overflow: "auto" } }, h("table.table",
        h("thead", h("tr", ["", "Row", "Offer", "Price", "Segment", "Size", "Channels", "Ends", "Quality issues"].map((t) => h("th", { scope: "col" }, t || h("span.sr-only", "Select"))))),
        h("tbody", shown.slice(0, MAX_SHOWN).map((r) => h("tr",
          h("td", h("input", { type: "checkbox", "aria-label": `Select ${r.offer_code} for ${r.segment_code}`, checked: st.selected.has(r.key), disabled: !r.buildable,
            onchange: (e) => (e.target.checked ? st.selected.add(r.key) : st.selected.delete(r.key), onChange()) })),
          h("td.mono", r.row_number),
          h("td", h("div", r.package_name_en ?? ""), h("div.mono.muted.small", r.offer_code ?? "no offer code")),
          h("td.mono", r.target_price_thb ?? ""),
          h("td", h("div.seg-cell", { title: r.segment_name }, segmentText(r.segment_name)), r.granularity ? h("span.tag.tag-plain", granularityLabel(r.granularity)) : null),
          h("td.mono", r.segment_size?.toLocaleString("en-US") ?? ""),
          h("td", h("span.chan-list", r.channels_supported.map((c) => h("span.tag", c)))),
          h("td.mono", r.offer_end_date ?? ""),
          h("td.small", r.issues.length ? h("ul", { style: { margin: 0, paddingLeft: "16px", color: "var(--warn)" } }, r.issues.map((i) => h("li", i))) : h("span.muted", "None"))))))),
      shown.length > MAX_SHOWN ? h("p.muted.small", `Showing the first ${MAX_SHOWN} of ${shown.length} rows. Filter by segment or granularity to see the rest; Select all covers every row shown by the filter.`) : null,
      st.error ? h("p.field-error", { role: "alert" }, st.error) : null,
      st.done ? h("p.small", { role: "status" }, `${count(st.done.created.length, "campaign")} created. They are in the table below as Imported, Needs facts or Ready to compose.`,
        st.done.skipped.length ? h("details", h("summary", `${st.done.skipped.length} skipped`), h("ul", st.done.skipped.map((s) => h("li", `${s.key}: ${s.reason}`)))) : null) : null,
      h("div", { style: { ...row2, justifyContent: "flex-end" } },
        h("button.btn.secondary", { type: "button", onclick: onReset }, "Discard preview"),
        h("button.btn.primary", { type: "button", disabled: !selectedN || st.creating, onclick: onCreate },
          st.creating ? [spin(), " Creating"] : `Create ${count(selectedN, "campaign")}`)))];
}
