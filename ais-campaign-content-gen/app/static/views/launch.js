import { creativeChecks } from "./review.js";
import { api, assetUrl, MOCK } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { renderBlob, fileName } from "../composer.js";
import { clock, ago, campaignName, segmentShort, messageTag, creativeTag, count } from "../format.js";
import { store, visualOf, qaVerdict, queueQa, queuePaint, planUsage, loadRunLog, putBrief } from "../store.js";
import { zipBlobs } from "../zip.js";
import { pageHead, pill, errorDetail, errorsIn, warningsIn, ruleName, spin } from "./common.js";
import { isApproved, lifecycle, statusLabel, shortModel } from "../labels.js";


export async function renderLaunch(root, ctx) {
  const brief = ctx.brief;
  const plan = ctx.plan;
  await Promise.all([
    store.health ? null : api("GET", "/api/health").then((x) => (store.health = x)).catch(() => null),
    plan.usage ? null : loadRunLog(brief.brief_id),
  ]);
  if (ctx.stale()) return;
  const langs = brief.creative_languages?.length ? brief.creative_languages : ["th", "en"];
  const byChannel = ["SMS", "MMS", "PNS"].map((c) => [c, plan.messages.filter((m) => m.channel === c).length]).filter(([, n]) => n);
  const msgIssues = plan.messages.flatMap((m) => (plan.reports[m.message_id]?.issues ?? []).map((i) => ({ ...i, where: messageTag(brief, m.message_id) })));
  const creativeIssues = creativeChecks(brief, plan.creatives).map((g) => ({ ...g, where: g.languages.length ? `${g.where} (${g.languages.map((l) => l.toUpperCase()).join(", ")})` : g.where }));
  const planIssues = (plan.reports.PLAN?.issues ?? []).map((i) => ({ ...i, where: "Plan" }));
  const errors = errorsIn([...msgIssues, ...creativeIssues, ...planIssues]);
  const warnings = warningsIn([...msgIssues, ...creativeIssues, ...planIssues]);
  const passing = plan.messages.filter((m) => !errorsIn(plan.reports[m.message_id]?.issues ?? []).length).length;
  const painted = plan.creatives.filter((c) => visualOf(c).status === "done").length;
  const checked = plan.creatives.filter((c) => qaVerdict(c) === "checked").length;
  // Never checked, still checking, or the check itself failed: nothing proves what these images print.
  const unchecked = plan.creatives.filter((c) => !["checked", "issues"].includes(qaVerdict(c)));
  const job = store.compose.get(brief.brief_id);
  const files = plan.creatives.flatMap((c) => langs.map((l) => ({ c, l })));
  const approved = isApproved(brief.status);
  const blocked = errors.length > 0 || !approved;
  const creativesLocked = blocked || unchecked.length > 0;
  const usage = planUsage(plan);
  const reviewHref = `#/c/${encodeURIComponent(brief.brief_id)}/review`;
  const pack = activationPack(brief.brief_id);
  // Launch never sends the user back to Creatives for a chore: painted creatives with no verdict are read back here,
  // and the page redraws once every check has finished.
  // A creative whose scene failed to paint settles too, so the page never waits on it.
  const settled = (c) => !["unchecked", "running"].includes(qaVerdict(c)) || visualOf(c).status === "error";
  const toPaint = unchecked.filter((c) => !c.background_path && visualOf(c).status === "idle");
  const toCheck = unchecked.filter((c) => c.background_path && qaVerdict(c) === "unchecked" && visualOf(c).status !== "painting");
  const autoChecking = !unchecked.every(settled);

  const row = (label, value, note = "") => h("div.mf-row", h("dt", label), h("dd", h("b", value), note ? h("span", note) : null));
  const stateEl = h("span.launch-state");
  const savedPill = h("span.pill", h("span.pill-dot", { "aria-hidden": "true" }), "Not saved");

  // One lock sentence, in the action bar. Other pages and the cards say what to fix; this line says what unlocks Save.
  function lockHint() {
    if (unchecked.length) return autoChecking
      ? `Brand QA is reading back ${unchecked.length === 1 ? "1 creative" : `${unchecked.length} creatives`}. Save unlocks when all ${plan.creatives.length} pass.`
      : `Save unlocks when all ${plan.creatives.length} creatives pass Brand QA.`;
    if (errors.length) return `Exports are locked: ${count(errors.length, "error")} outstanding.`;
    if (!approved) return "Exports are locked until a reviewer approves the campaign on the Review step.";
    return `Renders ${files.length} PNGs in the browser and writes them to the Unity Catalog volume.`;
  }

  // running: a save or render is in progress (the button waits); status: the line that reports progress or the result.
  function paintAction({ running = false, status = null } = {}) {
    if (ctx.stale()) return;
    ctx.action({
      hint: lockHint(),
      label: "Save creatives to Unity Catalog",
      disabled: creativesLocked || running,
      status,
      onClick: saveToVolume,
    });
  }

  async function renderAll(onEach) {
    const out = [];
    for (const [i, { c, l }] of files.entries()) {
      const { blob } = await renderBlob(c, l, { backgroundUrl: assetUrl(c.background_path) });
      out.push({ c, l, blob, name: fileName(c, l) });
      onEach(i + 1);
    }
    return out;
  }

  // Saves every PNG to the volume. Progress and the outcome go to the action bar; a failure reports how many were saved.
  async function saveToVolume() {
    const total = files.length;
    let saved = 0;
    paintAction({ running: true, status: `Rendering 1 of ${total}` });
    try {
      const rendered = await renderAll((n) => paintAction({ running: true, status: `Rendering ${n} of ${total}` }));
      for (const [i, r] of rendered.entries()) {
        paintAction({ running: true, status: `Saving ${i + 1} of ${rendered.length}` });
        const b64 = await new Promise((res) => {
          const fr = new FileReader();
          fr.onload = () => res(fr.result);
          fr.readAsDataURL(r.blob);
        });
        await api("POST", `/api/creatives/${encodeURIComponent(r.c.creative_id)}/render`, { language: r.l, png_base64: b64 });
        saved = i + 1;
      }
      markExported();
      savedPill.className = "pill done";
      savedPill.lastChild.textContent = `Saved ${new Date().toLocaleTimeString("en-GB", { hour12: false })}`;
      paintAction({ status: `Saved ${saved} of ${total} to the volume.` });
      toast(`Saved ${saved} creatives to Unity Catalog`);
    } catch (e) {
      paintAction({ status: `Saved ${saved} of ${total}. ${total - saved} not saved.` });
      toast(`Saving stopped: ${e.message}`, "error");
    }
  }

  // Downloading a zip only reads the PNGs; it does not mark the campaign exported (saving to the volume does).
  async function downloadZip(btn) {
    btn.disabled = true;
    try {
      const rendered = await renderAll((n) => paintAction({ running: true, status: `Rendering ${n} of ${files.length}` }));
      const zip = await zipBlobs(rendered.map((r) => ({ name: r.name, blob: r.blob })));
      const a = h("a", { href: URL.createObjectURL(zip), download: `${brief.brief_id}_creatives.zip` });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      paintAction({ status: `Zip with ${rendered.length} PNGs downloaded.` });
    } catch (e) {
      paintAction({ status: `Zip not downloaded: ${e.message}` });
    } finally {
      btn.disabled = creativesLocked;
    }
  }

  // exported is the last lifecycle state; a failed status write leaves the campaign approved, which still allows exports.
  async function markExported() {
    if (lifecycle(brief.status) === "exported") return;
    try {
      const out = await api("POST", `/api/campaigns/${encodeURIComponent(brief.brief_id)}/status`, { status: "exported" });
      brief.status = out?.status ?? "exported";
      putBrief({ ...brief });
      ctx.refreshRail();
    } catch (e) {
      console.warn("status exported not recorded", e);
    }
  }

  const mcpCall = JSON.stringify({ tool: "get_comm_plan", arguments: { brief_id: brief.brief_id } }, null, 2);
  const xlsxHref = `/api/plans/${encodeURIComponent(brief.brief_id)}/export.xlsx`;

  const modelNote = store.health?.models ? `judge ${shortModel(store.health.models.judge) || "n/a"} · image ${shortModel(store.health.models.image) || "n/a"}` : "";
  const exportsSection = h("section.exports", { "aria-label": "Hand-off" },
    h("h2", "Hand-off"),
    // The workbook is built server-side from the saved plan; sample data has no server, so the row is left out.
    MOCK ? null : exportRow("Comm plan workbook (.xlsx)", "AIS comm plan layout, one row per message, TH and EN.",
      h("a.btn.secondary.small", { href: blocked ? undefined : xlsxHref, download: "", "aria-disabled": blocked ? "true" : undefined }, "Download .xlsx")),
    exportRow("Creatives to Unity Catalog", [`${files.length} PNGs to `, path(store.health?.creatives_dir ?? "the assets volume")], savedPill),
    exportRow("Creatives as a zip", ["Named like ", path(plan.creatives[0] ? fileName(plan.creatives[0], langs[0]) : "MMS_plan_V1_TH.png")],
      h("button.btn.secondary.small", { type: "button", disabled: creativesLocked, onclick: (e) => downloadZip(e.currentTarget) }, "Download all (.zip)")),
    exportRow("Campaign Agent hand-off", "MCP tool call that fetches this plan.",
      h("button.btn.secondary.small", {
        type: "button",
        onclick: async () => {
          try {
            await navigator.clipboard.writeText(mcpCall);
            toast("MCP tool call copied");
          } catch {
            toast("Clipboard is blocked; select the text below and copy it", "error");
          }
        },
      }, "Copy tool call")),
    h("details.mcp-wrap", h("summary", "Show the tool call"), h("pre.mcp", mcpCall)));

  root.append(
    pageHead("Launch pack", `${plan.messages.length} messages and ${files.length} creative files for ${campaignName(brief)}, ${segmentShort(brief)}.`, stateEl),
    h("div.launch-layout",
      h("section.manifest", { "aria-label": "Launch manifest" },
        h("h2", "Manifest"),
        h("dl",
          row("Messages", String(plan.messages.length), byChannel.map(([c, n]) => `${n} ${c}`).join(" · ")),
          row("Creatives", `${plan.creatives.length} × ${langs.length}`, `${files.length} PNG files in ${langs.map((l) => l.toUpperCase()).join(", ")} · ${painted} with painted scenes`),
          row("Copy checks", `${passing} of ${plan.messages.length}`, "messages pass every rule"),
          row("On-image checks", `${checked} of ${plan.creatives.length}`, "creatives read back and verified"),
          row("Outstanding", errors.length === 1 ? "1 error" : `${errors.length} errors`, [unchecked.length ? `${unchecked.length} not checked yet` : null,
            warnings.length ? `${count(warnings.length, "warning")}, which do not block export` : "no warnings"].filter(Boolean).join(" · "))),
        h("details.run-details", h("summary", "Run details"),
          h("dl",
            h("div.mf-row", h("dt", "Models"), h("dd", h("b", { title: plan.model }, shortModel(plan.model) || "n/a"), modelNote ? h("span", modelNote) : null)),
            row("LLM usage", usage ? `${usage.calls} calls` : "—", usage ? `${usage.prompt_tokens.toLocaleString("en-US")} tokens in · ${usage.completion_tokens.toLocaleString("en-US")} out` : "recorded on the compose run"),
            row("Time taken", job?.finishedAt ? clock(job.finishedAt - job.startedAt) : "—", job?.finishedAt ? "for the copy run" : `plan generated ${ago(plan.generated_at)}`))),
        errors.length ? h("div.blockers", h("h3", "Fix these first"), h("ul.issues", errors.map((i) => h("li.issue.error", h("span.issue-rule", i.rule),
          h("span.issue-text", h("b", `${i.where}: ${ruleName(i.rule)}`), " ", i.message)))),
        h("a.btn.secondary.small", { href: `#/c/${encodeURIComponent(brief.brief_id)}/${creativeIssues.some((x) => x.severity === "error") ? "creatives" : "journey"}` }, "Go and fix")) : null,
        unchecked.length ? h("div.unchecked", h("h3", "Not checked yet"),
          h("p", `${unchecked.slice(0, 6).map((c) => creativeTag(brief, c)).join(", ")}${unchecked.length > 6 ? `, and ${unchecked.length - 6} more` : ""}.`),
          autoChecking ? null : h("button.btn.secondary.small", { type: "button", onclick: () => queueQa(plan, unchecked) }, `Check ${unchecked.length === 1 ? "1 creative" : `${unchecked.length} creatives`}`)) : null,
        !approved ? h("a.btn.secondary.small", { href: reviewHref }, "Open review") : null),
      h("div.launch-side",
        exportsSection,
        customerLakeCard(brief, approved, pack))),
    resultsForm(brief, plan, approved ? pack : null));

  clear(stateEl,
    lifecycle(brief.status) === "exported" ? pill("done", "Exported")
      : errors.length ? pill("error", `${count(errors.length, "error")} to fix`)
        : unchecked.length ? pill("queued", `${unchecked.length} not checked yet`)
          : !approved ? pill("queued", statusLabel(brief.status))
            : pill("done", "Ready"));
  paintAction();
  if (!autoChecking) return;
  if (toPaint.length) queuePaint(plan, toPaint);
  if (toCheck.length) queueQa(plan, toCheck);
  const progress = () => {
    const done = plan.creatives.filter((c) => ["checked", "issues", "failed"].includes(qaVerdict(c))).length;
    if (plan.creatives.every(settled)) return ctx.go("launch");
    paintAction({ status: `Brand QA ${done} of ${plan.creatives.length}` });
  };
  ctx.on("qa", progress);
  ctx.on("visual", progress);
  progress();
}

// Delivery and response figures per sent message, recorded after the send (POST /api/campaigns/{id}/results).
// Approved campaigns pick a content_activation row, so the result carries its content_key into the pipeline;
// otherwise the choice is a channel and variant.
const METRICS = [["sends", "Sent"], ["opens", "Opened"], ["clicks", "Clicks"], ["conversions", "Conversions"], ["revenue_thb", "Revenue (THB)"]];
function resultsForm(brief, plan, pack) {
  const channels = [...new Set(brief.stages.flatMap((s) => s.channels))];
  // One option per variant the plan actually has (creative.variant is 1, 2, 3 ...).
  const variants = [...new Set(plan.creatives.map((c) => c.variant))].sort((a, b) => a - b);
  const sentTo = h("select", { name: "sent" },
    channels.flatMap((c) => variants.map((v) => h("option", { value: JSON.stringify({ channel: c, variant: `V${v}` }) }, `${c} V${v}`))));
  pack?.().then((p) => clear(sentTo, p.rows.map((r) => h("option", {
    value: JSON.stringify({ channel: r.channel, variant: r.variant ? `V${r.variant}` : "TEXT", content_key: r.content_key }),
  }, `${r.stage_key} ${r.channel}${r.variant ? ` V${r.variant}` : ""} ${r.language.toUpperCase()} · ${r.send_date ?? "no date"}`))))
    .catch(() => {});
  const note = h("span.muted.small", { role: "status" });
  const field = (name, label, input) => h("label.fact", h("span.fact-label", label), input);
  const form = h("form.results-form", {
    onsubmit: async (e) => {
      e.preventDefault();
      const data = new FormData(form);
      const row = JSON.parse(data.get("sent"));
      for (const [k] of METRICS) row[k] = Number(data.get(k) || 0);
      if (row.conversions > row.sends || row.clicks > row.sends) return toast("Clicks and conversions can't exceed the number sent.", "error");
      note.textContent = "Saving";
      try {
        await api("POST", `/api/campaigns/${encodeURIComponent(brief.brief_id)}/results`, { results: [row] });
        note.textContent = `Saved ${row.channel} ${row.variant} at ${new Date().toLocaleTimeString("en-GB", { hour12: false })}`;
        form.querySelectorAll("input[type=number]").forEach((i) => (i.value = ""));
      } catch (err) {
        note.textContent = "";
        toast(`Results not saved: ${err.message}`, "error");
      }
    },
  },
  h("div.results-grid",
    field("sent", "Message", sentTo),
    METRICS.map(([k, label]) => field(k, label, h("input", { type: "number", name: k, min: "0", step: k === "revenue_thb" ? "0.01" : "1", required: k === "sends" })))),
  h("div.results-actions", note,
    h("a.btn.ghost.small", { href: `#/ask?q=${encodeURIComponent(`Compare click-through and conversion rates by channel and variant for campaign ${brief.brief_id}`)}` }, "Compare in Ask"),
    h("button.btn.secondary.small", { type: "submit" }, "Record results")));
  return h("details.results-details.panel", { "aria-label": "Record results" },
    h("summary", "Record results after the send"),
    h("p.muted.small", "Record what each message delivered. The rows reach gold_campaign_results under the message's content_key, and Ask (Genie) compares them across campaigns."),
    form);
}

// The content_activation rows for an approved brief (GET /api/campaigns/{id}/activation), fetched once per page view.
// A failed fetch is forgotten so Try again fetches again. null for sample data, which has no view.
function activationPack(briefId) {
  if (MOCK) return null;
  let p = null;
  return () => (p ??= api("GET", `/api/campaigns/${encodeURIComponent(briefId)}/activation`).catch((e) => {
    p = null;
    throw e;
  }));
}

// The content contract for this brief: rows of content_activation, joined to audiences by segment_code (docs/ACTIVATION_CONTRACT.md).
function customerLakeCard(brief, approved, pack) {
  const row = (label, value, note) => h("div.mf-row", h("dt", label), h("dd", h("b", value), h("span", note)));
  const body = h("div.customerlake-body", { "aria-live": "polite" });
  const card = h("section.exports.customerlake", { "aria-label": "Hand-off to CustomerLake or Braze" }, h("h2", "Hand-off to CustomerLake or Braze"), body);
  if (!approved) {
    body.append(h("p.muted.small", "Available once the campaign is approved."));
    return card;
  }
  if (!pack) {
    body.append(h("p.muted.small", "Sample data has no Unity Catalog view."));
    return card;
  }
  const load = () => {
    clear(body, h("p.muted.small", spin(), " Loading the content contract"));
    pack().then((p) => {
      const call = JSON.stringify(p.mcp_call, null, 2);
      const tags = p.merge_variables.map((v) => `{{${v}}} → ${p.braze_tags[v]}`).join(", ");
      clear(body,
        h("dl",
          row("View", p.view, "one row per message, creative and language"),
          row("Rows", String(p.row_count), "each with a content_key; record results against it"),
          row("Segment", p.segment_code ?? "none", p.segment_code ? `${p.audience_view} joins the audience on it` : "brief is not from the offer catalog, so no audience joins it"),
          row("Merge variables", tags || "none", "body keeps {{tags}}; body_braze has Braze Liquid"),
          row("Image URLs", `${p.creatives_published} of ${p.creatives_total}`, "public URLs published; Braze needs one per image")),
        exportRow("SQL", "Content rows for this campaign.", copyButton(p.sql, "SQL copied")),
        h("details.mcp-wrap", h("summary", "Show the SQL"), h("pre.mcp", `${p.sql};\n${p.audience_sql};`)),
        exportRow("MCP tool call", "Agents fetch the same rows over MCP.", copyButton(call, "MCP tool call copied")),
        h("details.mcp-wrap", h("summary", "Show the MCP tool call"), h("pre.mcp", call)));
    }).catch((e) => {
      clear(body,
        h("p.field-error", errorDetail(e, "The content contract")),
        h("p.muted.small", "Nothing was changed."),
        h("button.btn.secondary.small", { type: "button", onclick: load }, "Try again"));
    });
  };
  load();
  return card;
}

function copyButton(text, done) {
  return h("button.btn.secondary.small", {
    type: "button",
    onclick: async () => {
      try {
        await navigator.clipboard.writeText(text);
        toast(done);
      } catch {
        toast("Clipboard is blocked; select the text below and copy it", "error");
      }
    },
  }, "Copy");
}

// Paths and file names break only after "/" and "_", never mid-word.
function path(text) {
  return h("span.path", String(text).split(/(?<=[/_])/).flatMap((part, i) => (i ? [h("wbr"), part] : [part])));
}

function exportRow(title, text, control) {
  return h("div.export-row", h("div", h("h3", title), h("p", text)), control);
}
