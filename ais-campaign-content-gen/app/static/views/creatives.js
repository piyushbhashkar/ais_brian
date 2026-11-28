import { clear, h, debounce, toast } from "../dom.js";
import { compose, renderBlob, fileName, loadPlacements, placementIssues, LOGO_ANCHORS, MMS_PLACEMENT, TEMPLATES, THEMES } from "../composer.js";
import { zipBlobs } from "../zip.js";
import { conceptLabel, templateLabel, themeLabel, audienceLabel } from "../labels.js";
import { api, assetUrl } from "../api.js";
import { store, queuePaint, visualOf, qaOf, qaIssues, qaVerdict, queueQa, forgetQa, runQa, tracked, MODELS } from "../store.js";
import { pageHead, segmented, issueList, errorsIn, spin } from "./common.js";
import { creativeTag, count } from "../format.js";

const LANG_LABEL = { th: "ไทย TH", en: "English EN", bilingual: "Bilingual" };
// Named components (Deloitte row 8): each edits on its own; brand_logo is the locked approved asset.
const COMPONENTS = [["headline", "headline", "Headline"], ["body_copy", "subheadline", "Body copy"], ["cta", "cta", "Call to action"], ["disclaimer", "footer", "Disclaimer"]];
const COMPONENT_FIELDS = new Set(COMPONENTS.map(([, f]) => f));
const ANCHOR_LABEL = { top_right: "Top right", top_left: "Top left", bottom_right: "Bottom right", bottom_left: "Bottom left" };
const MODE_LABEL = { house: "House style", blend: "Blend with kit", supersede: "Kit replaces style" };
const FIELDS = [
  ["headline", "Headline"], ["subheadline", "Subheadline"], ["hero_value", "Hero value"], ["hero_unit", "Hero unit"], ["badge", "Badge"],
  ["price_main", "Price"], ["price_sub", "Price detail"], ["benefit_main", "Benefit"], ["benefit_sub", "Benefit detail"], ["footer", "Footer"], ["cta", "Call to action"],
];

// One vocabulary for Brand QA on every page: Checked, N issues, Checking, Not checked yet. `extra` holds the issues
// that come from the copy check and the placement fit, which the panel lists with the read-back.
export function qaState(creative, extra = []) {
  const verdict = qaVerdict(creative);
  if (verdict === "running") return { kind: "busy", text: "Checking" };
  const errs = errorsIn([...extra, ...qaIssues(creative)]).length;
  if (errs || verdict === "issues") return { kind: "error", text: count(Math.max(errs, 1), "issue") };
  if (verdict === "checked") return { kind: "pass", text: "Checked" };
  return { kind: "", text: "Not checked yet" };
}

// Auto-repair. A QA finding's `repair` list runs parallel to report.issues ({kind: copy_mismatch | render_clipped |
// ocr_noise | needs_human, field?}). Without it, R13/F1 are copy mismatches and placement_* are clipped renders.
function repairFor(finding, k) {
  const rep = finding.repair?.[k];
  if (rep?.kind) return rep;
  const rule = String(finding.report.issues[k].rule);
  return { kind: ["R13", "F1"].includes(rule) ? "copy_mismatch" : rule.startsWith("placement_") ? "render_clipped" : "needs_human" };
}
const MAX_COPY_ROUNDS = 2;
const ON_IMAGE = FIELDS.map(([k]) => k);
const repairs = new Map(); // creative_id -> { copyRounds, layoutTried, fixed, busy, unresolved }
const repairOf = (c) => repairs.get(c.creative_id) ?? repairs.set(c.creative_id, { copyRounds: 0, layoutTried: false, fixed: 0, busy: false, unresolved: [], log: [] }).get(c.creative_id);
// review.js reads qaOf(creative).repairs for its "fixed automatically" count and "Already tried" lines.
function logRepair(c, entry) {
  const r = repairOf(c);
  r.log.push(entry);
  const qa = qaOf(c);
  if (store.qa.get(c.creative_id) === qa) qa.repairs = r.log;
}

// R13/F1 on read-back text name no field, so the field is the one whose copy holds a value the message quotes.
function fieldFor(c, issue, lang) {
  if (issue.field && ON_IMAGE.includes(issue.field)) return issue.field;
  if (issue.field) return null;
  const copy = c[`copy_${lang}`];
  if (!copy) return null;
  const quoted = [...String(issue.message).matchAll(/['"“‘]([^'"”’]+)['"”’]|(\d[\d,.]*)/g)].map((m) => m[1] ?? m[2]);
  return ON_IMAGE.find((f) => copy[f] && quoted.some((q) => String(copy[f]).includes(q))) ?? null;
}

const PLAIN = { copy: "The words on the image still do not match the offer", layout: "Some text is still clipped at this size" };

const PLACEHOLDER_SVG = '<svg viewBox="0 0 120 90" width="96" height="72" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" opacity="0.55"><rect x="4" y="4" width="112" height="82" rx="8" stroke-dasharray="5 5"/><circle cx="86" cy="26" r="8"/><path d="M12 76 L44 44 L64 64 L78 52 L108 76"/><circle cx="40" cy="30" r="6"/><path d="M40 36 v14 M32 44 h16"/></svg>';

export function renderCreatives(root, ctx) {
  const brief = ctx.brief;
  const plan = ctx.plan;
  const langs = brief.creative_languages?.length ? brief.creative_languages : ["th", "en"];
  if (!langs.includes(store.wallLang)) store.wallLang = langs[0];
  const tiles = new Map();
  const order = []; // wall order, for J/K in the editor
  const summary = h("p.wall-summary", { role: "status", "aria-live": "polite" });
  const wall = h("div.wall");
  let panelFor = null;

  root.append(
    pageHead("Creatives", "Every MMS and PNS creative by stage. Words are typeset from checked copy; the image model paints only the scene. Select a tile to edit it.",
      h("div.head-tools", segmented("Creative language", langs.map((l) => [l, LANG_LABEL[l]]), store.wallLang, (v) => {
        store.wallLang = v;
        tiles.forEach((t) => t.draw());
      }), summary)),
    wall);

  for (const stage of brief.stages) {
    const creatives = plan.creatives.filter((c) => c.message_id.endsWith(`-${stage.key}`)).sort((a, b) => a.channel.localeCompare(b.channel) || a.variant - b.variant);
    if (!creatives.length) continue;
    // Stages read as a timeline: day and tone in a fixed left column, the stage's creatives to its right.
    wall.append(h("section.wall-group", { "aria-label": `${stage.send_offset} ${stage.tone}` },
      h("header.wall-head", h("b.wall-day", stage.send_offset), h("h2", stage.tone), h("p", `${count(creatives.length, "creative")} · ${[...new Set(creatives.map((c) => c.channel))].join(" and ")}`)),
      h("div.wall-row", creatives.map((c) => {
        const t = tile(c);
        tiles.set(c.creative_id, t);
        order.push(c);
        return t.el;
      }))));
  }

  function tile(c) {
    const canvas = h("canvas.creative-canvas", { width: 1040, height: 1040 });
    const veil = h("div.tile-veil");
    const placeholder = h("span.tile-placeholder", { style: { position: "absolute", inset: "0", display: "none", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: "8px",
      background: "repeating-linear-gradient(135deg, rgba(127,127,127,0.06) 0 12px, rgba(127,127,127,0.11) 12px 24px)", color: "var(--muted, #888)", font: "500 13px var(--sans, sans-serif)", textAlign: "center", pointerEvents: "none" } });
    placeholder.innerHTML = PLACEHOLDER_SVG;
    const placeholderText = h("span");
    placeholder.append(placeholderText);
    const chip = h("span.tile-qa");
    const el = h("button.tile", { type: "button", "aria-label": `${creativeTag(brief, c, " ")}, ${conceptLabel(c.concept)}. Open editor`, onclick: () => openPanel(c) },
      h("span.tile-frame", canvas, placeholder, veil),
      h("span.placard", h("span.placard-top", h("b", `${c.channel} · V${c.variant}`), chip),
        h("span.placard-concept", c.concept ? conceptLabel(c.concept) : "Scene"),
        h("span.placard-meta", `${templateLabel(c.template)} · ${themeLabel(c.theme)}${c.audience_variant && c.audience_variant !== "core" ? ` · ${audienceLabel(c.audience_variant)}` : ""}`)));
    let lastBg = undefined;
    const t = {
      el,
      draw() {
        const v = visualOf(c);
        el.dataset.state = v.status;
        // A tile without a scene never shows the composed layout, so it cannot pass for a finished creative.
        const unpainted = !c.background_path;
        el.dataset.scene = unpainted ? "none" : "painted";
        canvas.style.visibility = unpainted ? "hidden" : "";
        placeholder.style.display = unpainted ? "flex" : "none";
        placeholderText.textContent = v.status === "idle" ? "Scene not generated yet" : v.status === "error" ? "Scene not generated" : "Generating scene";
        clear(veil,
          v.status === "queued" ? h("span.veil-text", "Queued") : null,
          v.status === "painting" ? [h("span.veil-text", spin(), sentence(v.progress)), h("span.veil-bar")] : null,
          v.status === "error" ? h("span.veil-text.err", `Scene failed: ${v.error}`, h("span.veil-retry", "Select to retry")) : null);
        const r = repairs.get(c.creative_id);
        const q = r?.busy ? { kind: "busy", text: "Checking" } : qaState(c);
        chip.className = `tile-qa ${q.kind}`;
        clear(chip, q.kind === "busy" ? spin() : null, q.text);
        el.title = r?.unresolved.length ? r.unresolved.join(". ") : r?.fixed ? `Fixed automatically: ${count(r.fixed, "issue")}` : "";
        if (v.status === "queued" || v.status === "painting") return;
        if (v.status === "done" && lastBg !== c.background_path && lastBg !== undefined) el.classList.add("landed");
        lastBg = c.background_path;
        compose(canvas, c, store.wallLang, { backgroundUrl: assetUrl(c.background_path) }).then((report) => layoutRepair(c, report)).catch((e) => console.warn(e));
      },
    };
    t.draw();
    return t;
  }

  function updateSummary() {
    const st = plan.creatives.map((c) => visualOf(c).status);
    const n = (s) => st.filter((x) => x === s).length;
    const verdicts = plan.creatives.map(qaVerdict);
    const v = (x) => verdicts.filter((y) => y === x).length;
    const total = plan.creatives.length;
    const progressLine = [`${n("done")} of ${st.length} painted`, n("painting") ? `${n("painting")} painting` : null,
      n("queued") ? `${n("queued")} waiting` : null, n("error") ? `${n("error")} failed` : null].filter(Boolean).join(" · ");
    const qaLine = [`${v("checked")} of ${total} checked`, v("issues") ? `${v("issues")} with issues` : null,
      v("running") ? `${v("running")} checking` : null, fixedTotal() ? `${fixedTotal()} fixed automatically` : null].filter(Boolean).join(" · ");
    clear(summary, h("span.sum-progress", h("b", progressLine)), h("span.sum-qa", qaLine));
    const remaining = plan.creatives.filter((c) => ["idle", "error"].includes(visualOf(c).status));
    const unchecked = plan.creatives.filter((c, i) => ["unchecked", "failed"].includes(verdicts[i]) && !["queued", "painting"].includes(visualOf(c).status));
    const busy = n("painting") + n("queued");
    ctx.action({
      hint: busy ? `Painting ${count(busy, "scene")}, 3 at a time. You can edit finished tiles meanwhile.`
        : fixing() ? `Fixing ${count(fixing(), "creative")} automatically: rewriting the mismatched words or refitting clipped text, then checking again.`
        : v("issues") ? unresolvedLine(v("issues"))
          : remaining.length ? `${remaining.length === 1 ? "1 creative has" : `${remaining.length} creatives have`} no painted scene yet. The launch pack can include layout previews, but painted scenes look like the samples.`
            : v("running") ? `Reading the text back from each image: ${v("checked")} of ${total} checked.`
              : v("checked") < total ? `${v("checked")} of ${total} creatives checked. Brand QA reads the text back from each image; the launch pack saves only checked creatives.`
                : `Every creative is painted and all ${total} passed Brand QA.`,
      label: "Build launch pack",
      onClick: () => ctx.go("launch"),
      secondary: [
        remaining.length ? { label: `Paint ${remaining.length} ${remaining.length === 1 ? "scene" : "scenes"}`, onClick: () => queuePaint(plan, remaining) } : null,
        unchecked.length ? { label: `Check ${unchecked.length} ${unchecked.length === 1 ? "creative" : "creatives"}`, onClick: () => queueQa(plan, unchecked) } : null,
      ].filter(Boolean),
    });
  }

  ctx.on("visual", (id) => {
    tiles.get(id)?.draw();
    updateSummary();
    if (panelFor?.creative.creative_id === id) panelFor.refresh();
    ctx.refreshRail();
  });
  const fixedTotal = () => [...repairs.values()].reduce((n, r) => n + r.fixed, 0);
  const fixing = () => plan.creatives.filter((c) => repairs.get(c.creative_id)?.busy).length;
  function unresolvedLine(n) {
    const kinds = new Set(plan.creatives.flatMap((c) => repairs.get(c.creative_id)?.unresolved ?? []));
    const why = kinds.size ? [...kinds].join("; ") : "The words on the image do not match the offer";
    return `${n === 1 ? "1 creative still needs" : `${n} creatives still need`} a person: ${why}. Open the tile to edit the copy.`;
  }

  // Copy mismatch: regenerate only the named field, re-render, re-check; at most MAX_COPY_ROUNDS rounds.
  async function copyRepair(c) {
    const r = repairOf(c);
    if (r.busy || qaVerdict(c) !== "issues") return;
    const qa = qaOf(c);
    const todo = [], other = [];
    let clipped = false;
    for (const f of qa.findings) {
      const lang = f.language ?? (f.file_name?.includes("_en") ? "en" : "th");
      f.report.issues.forEach((i, k) => {
        if (i.severity !== "error") return;
        const rep = repairFor(f, k);
        if (rep.kind === "copy_mismatch") todo.push({ i, lang, field: fieldFor(c, { ...i, field: rep.field ?? i.field }, lang) });
        else if (rep.kind === "render_clipped") clipped = true;
        else if (rep.kind === "needs_human") other.push(i.message);
      });
    }
    if (clipped && !r.layoutTried) return retryLayout(c, f0rule(qa));
    const targets = [...new Map(todo.filter((t) => t.field).map((t) => [`${t.lang}:${t.field}`, t])).values()];
    if (!targets.length || r.copyRounds >= MAX_COPY_ROUNDS) {
      r.unresolved = [...new Set([...(todo.length ? [PLAIN.copy] : []), ...(clipped ? [PLAIN.layout] : []), ...other])];
      tiles.get(c.creative_id)?.draw();
      updateSummary();
      return;
    }
    r.copyRounds += 1;
    r.busy = true;
    tiles.get(c.creative_id)?.draw();
    updateSummary();
    let changedAny = false;
    for (const t of targets) {
      try {
        const res = await api("POST", `/api/creatives/${encodeURIComponent(c.creative_id)}/regenerate-field`, { field: t.field, language: t.lang, note: t.i.message });
        const value = res.creative?.[`copy_${t.lang}`]?.[t.field] ?? res.value;
        if (value != null && c[`copy_${t.lang}`]) {
          c[`copy_${t.lang}`][t.field] = value;
          changedAny = true;
          logRepair(c, { rule: t.i.rule, kind: "copy_mismatch", field: t.field, label: `Rewrote the ${t.lang.toUpperCase()} ${t.field}` });
        }
      } catch {
        // The unresolved line below reports it; one failed field does not stop the others.
      }
    }
    r.busy = false;
    if (!changedAny) {
      r.copyRounds = MAX_COPY_ROUNDS;
      r.unresolved = [PLAIN.copy];
      tiles.get(c.creative_id)?.draw();
      updateSummary();
      return;
    }
    r.pending = targets.length;
    tiles.get(c.creative_id)?.draw();
    runQa(plan, c);
  }

  // Clipped text: one retry with the composer's auto-fit shrink, then a fresh Brand QA on the new render.
  const f0rule = (qa) => qa.findings.flatMap((f) => f.report.issues.filter((i, k) => repairFor(f, k).kind === "render_clipped").map((i) => i.rule))[0] ?? "placement_overflow";
  function retryLayout(c, rule) {
    const r = repairOf(c);
    r.layoutTried = true;
    c.layout_fit = "shrink";
    r.layoutPending = true;
    logRepair(c, { rule, kind: "render_clipped", label: "Refit the text with auto-fit shrink" });
    tiles.get(c.creative_id)?.draw();
    if (qaOf(c).status === "done") runQa(plan, c);
  }
  function layoutRepair(c, report) {
    const r = repairOf(c);
    const clipped = report.some((b) => b.overflow);
    if (clipped && !r.layoutTried) return retryLayout(c, "placement_overflow");
    if (r.layoutPending) {
      r.layoutPending = false;
      if (!clipped) r.fixed += 1;
      else r.unresolved = [...new Set([...r.unresolved, PLAIN.layout])];
      updateSummary();
    }
  }

  ctx.on("qa", (id) => {
    const c = plan.creatives.find((x) => x.creative_id === id);
    const r = c && repairs.get(id);
    if (c && qaOf(c).status === "done") {
      if (r) qaOf(c).repairs = r.log;
      if (r?.pending) {
        const left = qaOf(c).findings.flatMap((f) => f.report.issues.filter((i, k) => i.severity === "error" && repairFor(f, k).kind === "copy_mismatch")).length;
        if (!left) {
          r.fixed += r.pending;
          r.unresolved = r.unresolved.filter((u) => u !== PLAIN.copy);
        }
        r.pending = 0;
      }
      copyRepair(c);
    }
    tiles.get(id)?.draw();
    updateSummary();
    if (panelFor?.creative.creative_id === id) panelFor.refreshQa();
  });
  updateSummary();
  // Arriving on Creatives starts a scene for every creative that has none, through the shared 3-slot paint queue.
  const unpaintedOnArrival = plan.creatives.filter((c) => visualOf(c).status === "idle");
  if (unpaintedOnArrival.length) queuePaint(plan, unpaintedOnArrival);
  // Painted creatives with no saved Brand QA verdict are read back on arrival. A saved verdict stands until the copy or
  // the scene changes (the server clears it), so reloading never repeats a finished check.
  const unverifiedOnArrival = plan.creatives.filter((c) => c.background_path && !c.qa && qaOf(c).status === "idle");
  if (unverifiedOnArrival.length) queueQa(plan, unverifiedOnArrival);

  function openPanel(c) {
    panelFor?.close({ keep: true });
    const step = (d) => {
      const next = order[(order.indexOf(c) + d + order.length) % order.length];
      tiles.get(next.creative_id)?.el.scrollIntoView({ block: "nearest", behavior: "auto" });
      openPanel(next);
    };
    panelFor = creativePanel(brief, plan, c, () => {
      tiles.get(c.creative_id)?.draw();
      updateSummary();
    }, () => {
      panelFor = null;
      tiles.get(c.creative_id)?.el.focus();
    }, step);
    tiles.forEach((t, id) => t.el.classList.toggle("editing", id === c.creative_id));
  }
  ctx.onCleanup(() => panelFor?.close());
  // A Review card links to one creative (#/c/<id>/creatives?creative=<creative_id>): open its editor on arrival.
  const linkedId = new URLSearchParams(location.hash.split("?")[1] ?? "").get("creative");
  const linked = linkedId && plan.creatives.find((c) => c.creative_id === linkedId);
  if (linked) {
    tiles.get(linked.creative_id)?.el.scrollIntoView({ block: "nearest", behavior: "auto" });
    openPanel(linked);
  }
}

function creativePanel(brief, plan, c, onChange, onClose, step) {
  const langs = (brief.creative_languages?.length ? brief.creative_languages : ["th", "en"]);
  let lang = langs.includes(store.wallLang) ? store.wallLang : langs[0];
  const canvas = h("canvas.creative-canvas", { width: 1040, height: 1040 });
  const fieldsEl = h("div.panel-fields");
  const componentsEl = h("div.panel-fields");
  const placementEl = h("div.panel-placements");
  const fitEl = h("div.panel-fit", { "aria-live": "polite" });
  let placements = [MMS_PLACEMENT], safeMargin = 0.02, preview = MMS_PLACEMENT, fitIssues = [];
  let layout = { logo_anchor: "top_right", placements: [c.channel === "PNS" ? "pns" : "mms"] };
  const saveLayout = debounce(() => api("PUT", `/api/creatives/${encodeURIComponent(c.creative_id)}/layout`, layout).catch(() => {}), 500);
  const kitSel = h("select", { name: "style_kit" }, h("option", { value: "" }, "No kit"));
  const modeSel = h("select", { name: "style_mode" }, Object.entries(MODE_LABEL).map(([v, l]) => h("option", { value: v }, l)));
  const qaEl = h("div.panel-qa", { "aria-live": "polite" });
  const paintState = h("p.paint-state", { "aria-live": "polite" });
  const scene = conceptLabel(c.concept);
  const art = h("textarea", { name: "art_direction", rows: 2, placeholder: `e.g. tighter crop on the ${scene.toLowerCase()}`, id: "art-dir" });
  const repaint = h("button.btn.secondary", { type: "button", title: "Repainting changes only the background image. Copy, CTA, logo and layout stay as they are.", onclick: () => paintBackground() }, "Repaint background only");
  // House mode goes through the shared paint queue; blend and supersede send the kit to the same route.
  async function paintBackground() {
    const mode = modeSel.value, kit = kitSel.value;
    if (mode === "house") return queuePaint(plan, [c], { artDirection: art.value.trim() });
    if (!kit) return toast("Pick a style kit for this mode.", "error");
    repaint.disabled = true;
    clear(paintState, spin(), `Painting with ${MODE_LABEL[mode].toLowerCase()}`);
    try {
      const updated = await tracked({ kind: "background", briefId: plan.brief_id, model: MODELS.image, label: `${creativeTag(brief, c, " ")} ${mode}` },
        "POST", `/api/creatives/${encodeURIComponent(c.creative_id)}/background`, { mode, reference_kit_id: kit, art_direction: art.value.trim() || undefined });
      Object.assign(c, updated);
      forgetQa(c);
      onChange();
      refresh();
      runQa(plan, c);
    } catch (e) {
      clear(paintState, h("span.field-error", e.message));
    } finally {
      repaint.disabled = false;
    }
  }

  const save = debounce(async () => {
    try {
      await api("PUT", `/api/creatives/${encodeURIComponent(c.creative_id)}`, c);
    } catch (e) {
      toast(`Could not save ${creativeTag(brief, c, " ")}: ${e.message}`, "error");
    }
  }, 700);
  const recheck = debounce(() => runQa(plan, c), 1200);
  // styles.css draws .creative-canvas square; the preview follows the placement's own aspect ratio instead.
  const redraw = () => (canvas.style.aspectRatio = `${preview.width} / ${preview.height}`, compose(canvas, c, lang, { backgroundUrl: assetUrl(c.background_path), placement: preview, logoAnchor: layout.logo_anchor })
    .then(() => checkFit()).catch((e) => console.warn(e)));

  // Single-screen fit (Deloitte rows 4 and 7): lays the creative out at every selected placement off-screen and lists
  // anything clipped, outside the frame or under the logo as Brand QA issues.
  async function checkFit() {
    const chosen = placements.filter((p) => layout.placements.includes(p.id) || p.id === preview.id);
    const off = document.createElement("canvas");
    const found = [];
    for (const p of chosen) found.push(...placementIssues(await compose(off, c, lang === "bilingual" ? "th" : lang, { placement: p, logoAnchor: layout.logo_anchor }), p, safeMargin));
    fitIssues = found;
    clear(fitEl, found.length ? h(`p.trust-badge.${errorsIn(found).length ? "error" : "warning"}`, `${count(found.length, "fit issue")} across ${count(chosen.length, "placement")}, listed under On-image text`)
      : h("p.trust-badge.pass", `Fits ${count(chosen.length, "placement")}: nothing clipped or outside the safe area`));
    refreshQa();
  }

  async function regenerate(field, btn) {
    btn.disabled = true;
    const language = lang === "en" ? "en" : "th";
    try {
      const res = await api("POST", `/api/creatives/${encodeURIComponent(c.creative_id)}/regenerate-field`, { field, language });
      const value = res.creative?.[`copy_${language}`]?.[field] ?? res.value ?? res[field];
      if (value == null) throw new Error("no new value returned");
      c[`copy_${language}`][field] = value;
      renderComponents();
      renderFields();
      changed();
    } catch (e) {
      toast(`Could not regenerate ${field}: ${e.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  }

  function renderComponents() {
    const editLang = lang === "en" ? "en" : "th";
    const copy = c[`copy_${editLang}`];
    clear(componentsEl, copy ? COMPONENTS.map(([name, field, label]) => {
      const btn = h("button.btn.secondary.small", { type: "button", title: `Regenerate only the ${label.toLowerCase()}`, onclick: () => regenerate(field, btn) }, "Regenerate");
      return h("div.component-row", { "data-component": name },
        h("label.pfield", h("span", label), h("input", { name: field, value: copy[field] ?? "", lang: editLang,
          oninput: (e) => (copy[field] = e.target.value, forgetQa(c), redraw(), onChange()), onchange: changed })), btn);
    }) : h("p.muted", `No ${editLang.toUpperCase()} copy for this creative.`),
    h("div.component-row", { "data-component": "brand_logo" },
      h("label.pfield", { title: "The approved logo asset is locked. Only its position changes." }, h("span", "Logo position"), h("select", { name: "logo_anchor", onchange: (e) => (layout.logo_anchor = e.target.value, saveLayout(), redraw()) },
        LOGO_ANCHORS.map((a) => h("option", { value: a, selected: a === layout.logo_anchor }, ANCHOR_LABEL[a]))))));
  }

  function renderPlacements() {
    clear(placementEl,
      h("label.pfield", h("span", "Preview at"), h("select", { name: "preview_placement", onchange: (e) => (preview = placements.find((p) => p.id === e.target.value), redraw()) },
        placements.map((p) => h("option", { value: p.id, selected: p.id === preview.id }, `${p.label} ${p.width}x${p.height}`)))),
      h("fieldset.placement-picks", h("legend", "Export placements"), placements.map((p) => h("label.check", h("input", { type: "checkbox", value: p.id, checked: layout.placements.includes(p.id),
        onchange: (e) => {
          layout.placements = e.target.checked ? [...new Set([...layout.placements, p.id])] : layout.placements.filter((x) => x !== p.id);
          saveLayout();
          checkFit();
        } }), ` ${p.label}`))),
      h("button.btn.secondary", { type: "button", onclick: (e) => downloadPackage(e.currentTarget) }, "Download this creative (.zip)"));
  }

  // The package is zipped in the browser: placement PNGs need the composer's Thai shaping and fonts, which only the
  // browser canvas has, so the server cannot render them. zip.js writes a stored (uncompressed) zip with no library.
  async function downloadPackage(btn) {
    btn.disabled = true;
    try {
      const language = lang === "en" ? "en" : "th";
      const copy = c[`copy_${language}`] ?? {};
      const text = (t) => new Blob([t ?? ""], { type: "text/plain" });
      const files = [["headline.txt", "headline"], ["body.txt", "subheadline"], ["cta.txt", "cta"], ["disclaimer.txt", "footer"]].map(([name, f]) => ({ name, blob: text(copy[f]) }));
      const brand = await fetch("/static/brand/brand.json").then((r) => r.json());
      files.push({ name: "logo.png", blob: await fetch(`/static/brand/${brand.logo}`).then((r) => r.blob()) });
      if (c.background_path) files.push({ name: "background.png", blob: await fetch(assetUrl(c.background_path)).then((r) => r.blob()) });
      const rendered = {}, issues = [];
      for (const p of placements.filter((x) => layout.placements.includes(x.id))) {
        const { blob, report } = await renderBlob(c, language, { backgroundUrl: assetUrl(c.background_path), placement: p, logoAnchor: layout.logo_anchor });
        const name = `placements/${fileName(c, language, p)}`;
        files.push({ name, blob });
        rendered[p.id] = { file: name, width: p.width, height: p.height };
        issues.push(...placementIssues(report, p, safeMargin));
      }
      const manifest = { creative_id: c.creative_id, language, logo_anchor: layout.logo_anchor, placements: rendered, fit_issues: issues,
        components: { background_image: "background.png", headline: "headline.txt", body_copy: "body.txt", cta: "cta.txt", brand_logo: "logo.png (locked)", disclaimer: "disclaimer.txt" } };
      files.push({ name: "manifest.json", blob: new Blob([JSON.stringify(manifest, null, 2)], { type: "application/json" }) });
      const zip = await zipBlobs(files);
      const a = h("a", { href: URL.createObjectURL(zip), download: `${c.file_stem}_${language}_package.zip` });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    } catch (e) {
      toast(`Could not build the package: ${e.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  }
  const changed = () => {
    redraw();
    onChange();
    save();
    forgetQa(c);
    recheck();
  };

  function renderFields() {
    const editLang = lang === "en" ? "en" : "th";
    const copy = c[`copy_${editLang}`];
    clear(fieldsEl,
      lang === "bilingual" ? h("p.muted.small", "Bilingual prints the Thai fields large and the English fields small. Editing Thai here; switch to EN to edit English.") : null,
      copy ? FIELDS.filter(([k]) => !COMPONENT_FIELDS.has(k)).map(([k, label]) => h("label.pfield", h("span", label), h("input", {
        name: k, value: copy[k] ?? "", lang: editLang,
        oninput: (e) => {
          copy[k] = e.target.value;
          forgetQa(c);
          redraw();
          onChange();
        },
        onchange: changed,
      }))) : h("p.muted", `No ${editLang.toUpperCase()} copy for this creative.`));
  }

  function refresh() {
    const v = visualOf(c);
    repaint.disabled = v.status === "queued" || v.status === "painting";
    clear(paintState, v.status === "painting" ? [spin(), sentence(v.progress)] : v.status === "queued" ? "Queued behind other scenes" : v.status === "error" ? h("span.field-error", v.error)
      : v.status === "idle" ? "No scene painted yet." : "Scene painted");
    if (v.status === "done" || v.status === "idle") redraw();
  }

  // One block for the words on the image: the copy check from compose plus the read-back of the rendered PNG.
  function refreshQa() {
    const qa = qaOf(c);
    const copyIssues = [...(plan.reports[c.creative_id]?.issues ?? []), ...fitIssues];
    const state = qaState(c, copyIssues);
    const badge = h(`p.trust-badge${state.kind === "pass" ? ".pass" : state.kind === "error" ? ".error" : state.kind === "busy" ? ".busy" : ""}`,
      state.kind === "busy" ? spin() : null, state.text);
    clear(qaEl, h("h3", "On-image text"), badge,
      qa.status === "idle" ? h("p.muted.small", "Not read back from the image yet. It is read back after each render and edit.") : null,
      qa.status === "error" ? h("p.field-error", `The read-back stopped: ${qa.error}`) : null,
      issueList([...copyIssues, ...(qa.status === "done" ? qaIssues(c) : [])]),
      qa.status === "done" ? h("details.judge-notes", h("summary", "Text read from the image"), qa.findings.map((f) => h("pre", { lang: f.language ?? "th" }, f.extracted_text))) : null);
  }

  const panel = h("aside.side-panel", { role: "dialog", "aria-modal": "false", "aria-label": `Edit ${creativeTag(brief, c, " ")}, ${scene}` },
    h("header.panel-head", h("div", h("p.eyebrow", creativeTag(brief, c)), h("h2", scene)),
      h("div.panel-nav",
        h("button.icon-btn.small", { type: "button", "aria-label": "Previous creative", title: "Previous creative (K)", "aria-keyshortcuts": "K ArrowLeft", onclick: () => step(-1) }, "‹"),
        h("button.icon-btn.small", { type: "button", "aria-label": "Next creative", title: "Next creative (J)", "aria-keyshortcuts": "J ArrowRight", onclick: () => step(1) }, "›"),
        h("button.icon-btn", { type: "button", "aria-label": "Close editor", onclick: () => close() }, "×"))),
    h("div.panel-scroll",
      h("div.panel-preview", canvas),
      segmented("Preview language", langs.map((l) => [l, LANG_LABEL[l]]), lang, (v) => {
        lang = v;
        redraw();
        renderFields();
        renderComponents();
      }, { small: true }),
      qaEl,
      h("section.panel-block", h("h3", "Scene"), h("p.scene-name", scene), c.scene_prompt ? h("details.judge-notes", h("summary", "Scene prompt"), h("p", c.scene_prompt)) : null,
        h("label.pfield", { for: "art-dir" }, h("span", "Art direction (optional)"), art),
        h("div.panel-row", h("label.pfield", h("span", "Style"), modeSel), h("label.pfield", h("span", "Style kit"), kitSel)),
        h("div.panel-actions", repaint, paintState)),
      h("section.panel-block", h("h3", "Components"), componentsEl),
      h("section.panel-block", h("h3", "Placements"), placementEl, fitEl),
      h("div.panel-row",
        h("label.pfield", h("span", "Template"), h("select", { name: "template", onchange: (e) => (c.template = e.target.value, changed()) }, TEMPLATES.map((t) => h("option", { value: t, selected: t === c.template }, templateLabel(t))))),
        h("label.pfield", h("span", "Theme"), h("select", { name: "theme", onchange: (e) => (c.theme = e.target.value, changed()) }, Object.keys(THEMES).map((k) => h("option", { value: k, selected: k === c.theme }, themeLabel(k)))))),
      h("section.panel-block", h("h3", "Offer details on the image"), fieldsEl)));
  const typing = (t) => t.closest?.("input, textarea, select, [contenteditable]");
  const onKey = (e) => {
    if (e.key === "Escape") return close();
    if (e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
    const d = { j: 1, ArrowRight: 1, k: -1, ArrowLeft: -1 }[e.key];
    if (d && !e.target.closest?.(".seg")) {
      e.preventDefault();
      step(d);
    }
  };
  document.addEventListener("keydown", onKey);
  const reopening = document.body.classList.contains("panel-open");
  document.body.append(panel);
  document.body.classList.add("panel-open");
  if (reopening) panel.classList.add("open", "instant");
  else requestAnimationFrame(() => panel.classList.add("open"));
  panel.querySelector(".panel-head .icon-btn:last-child").focus();
  renderFields();
  renderComponents();
  renderPlacements();
  refresh();
  refreshQa();
  Promise.all([
    loadPlacements().then((cfg) => {
      placements = cfg.list;
      safeMargin = cfg.safeMargin;
      preview = placements.find((p) => p.id === layout.placements[0]) ?? placements[0];
    }),
    api("GET", `/api/creatives/${encodeURIComponent(c.creative_id)}/layout`).then((l) => (layout = { ...layout, ...l })).catch(() => {}),
    api("GET", "/api/style-kits").then((kits) => kits.forEach((k) => kitSel.append(h("option", { value: k.id ?? k.kit_id }, k.name)))).catch(() => {}),
  ]).then(() => {
    renderComponents();
    renderPlacements();
    redraw();
    refreshQa();
  });

  // keep: another creative's panel replaces this one in place, so skip the slide-out and leave focus to it.
  function close({ keep = false } = {}) {
    document.removeEventListener("keydown", onKey);
    if (keep) {
      panel.remove();
      return;
    }
    document.body.classList.remove("panel-open");
    document.querySelectorAll(".tile.editing").forEach((t) => t.classList.remove("editing"));
    panel.classList.remove("open");
    setTimeout(() => panel.remove(), 260);
    onClose();
  }
  return { creative: c, refresh, refreshQa, close };
}

const sentence = (s) => (s ? s[0].toUpperCase() + s.slice(1) : "");
