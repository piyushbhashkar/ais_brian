// Review step: every check that failed, approve or reject with a reason, a comment thread and the version history.
import { api } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { fullTime, messageTag, creativeTag, count } from "../format.js";
import { isApproved, lifecycle, statusLabel } from "../labels.js";
import { putBrief, qaOf, qaVerdict } from "../store.js";
import { pageHead, pill, errorsIn, warningsIn, ruleName, spin, errorDetail } from "./common.js";

// What a reviewer can do about each rule. Issues that carry their own suggestion use it instead.
const FIXES = {
  R1: "Open the first message with the exclusive-for-you line from the brief.",
  R3: "State the price, data, speed after the allowance and voice minutes in the main offer.",
  R5: "Put the VAT phrase right after every price.",
  R7: "Write the end date in the Thai or Gregorian calendar the language expects.",
  R8: "Use the USSD code or the tap wording the channel needs in the call to action.",
  R9: "Rewrite so Thai and English say the same thing.",
  R13: "Regenerate the creative copy or fix the on-image text so the numbers match the offer.",
  R14: "Remove the repeated price or phrase from the creative.",
  F1: "Replace the number with one from the offer facts.",
  F2: "Make the Thai and English numbers match.",
  P: "Rewrite one of the repeated openers or offers.",
  G1: "Remove the prohibited word or phrase, or rewrite with a note.",
  S1: "Shorten or lengthen the SMS to the configured target, or rewrite with a note.",
  SMS: "Shorten the SMS so it fits fewer parts.",
  L1: "Shorten the words before the phrase, or move it, so it stays on one line.",
};
const fixFor = (i) => i.suggestion ?? i.suggested_fix ?? i.fix ?? FIXES[i.rule] ?? "Edit the text on the Journey step, or rewrite it with a note.";

// Server shapes differ by route version; each list is read through one adapter.
const asList = (x, key) => (Array.isArray(x) ? x : x?.[key] ?? []);
const commentOf = (c) => ({ text: c.body ?? c.text ?? c.comment ?? "", by: c.author ?? c.user ?? c.actor ?? "Reviewer", at: c.created_at ?? c.at ?? null });
// One row per saved version of one message or creative (Lakebase asset_versions).
const versionOf = (v) => ({ item: v.item_id ?? "plan", n: v.version ?? 1, at: v.created_at ?? null, by: v.actor ?? v.author ?? "", payload: v.payload ?? {} });
const changeOf = (c) => ({ from: c.from_status ?? c.from ?? null, to: c.to_status ?? c.status ?? c.to, by: c.actor ?? c.by ?? c.author ?? "", at: c.at ?? c.created_at ?? null, reason: c.reason ?? "" });

const LANG = { th: "TH", en: "EN" };

// One entry per creative and finding, with the languages it was seen in. A QA re-run or the TH and EN files of the
// same creative repeat a finding; ocr_noise repairs (the copy is right, the vision model misread it) and info drop out.
export function creativeChecks(brief, creatives) {
  const groups = new Map();
  for (const c of creatives) {
    for (const f of qaOf(c).findings) {
      f.report.issues.forEach((i, n) => {
        const repair = f.repair?.[n] ?? null;
        if (i.severity === "info" || repair?.kind === "ocr_noise") return;
        const key = `${c.creative_id}|${i.rule}|${i.message}`;
        const g = groups.get(key) ?? { ...i, repair, creative: c, languages: new Set(), where: creativeTag(brief, c), step: "creatives" };
        const lang = i.language ?? f.language;
        if (lang) g.languages.add(lang);
        groups.set(key, g);
      });
    }
  }
  return [...groups.values()].map((g) => ({ ...g, languages: [...g.languages].sort() }));
}

export function planChecks(brief, plan) {
  const msg = plan.messages.flatMap((m) => (plan.reports[m.message_id]?.issues ?? []).map((i) => ({ ...i, where: messageTag(brief, m.message_id), step: "journey" })));
  const cre = creativeChecks(brief, plan.creatives);
  const pl = (plan.reports.PLAN?.issues ?? []).map((i) => ({ ...i, where: "Plan", step: "journey" }));
  const all = [...msg, ...cre, ...pl];
  const checked = plan.creatives.filter((c) => ["checked", "issues"].includes(qaVerdict(c)));
  const open = new Set(errorsIn(cre).map((i) => i.creative.creative_id));
  const fixed = checked.filter((c) => !open.has(c.creative_id) && (qaOf(c).repairs ?? []).length).length;
  const passing = plan.messages.filter((m) => !errorsIn(plan.reports[m.message_id]?.issues ?? []).length).length;
  return { errors: errorsIn(all), warnings: warningsIn(all), unchecked: plan.creatives.length - checked.length, passing,
    creatives: { checked: checked.length, clean: checked.length - open.size - fixed, fixed, open: open.size } };
}

// Brand QA gate for Approve: a creative with no result (never checked, checking, or a read-back that stopped) or with a
// failed check holds approval back. A reviewer's reason cannot override it.
export function brandQaGate(plan) {
  const verdicts = plan.creatives.map((c) => qaVerdict(c));
  const unchecked = verdicts.filter((v) => v !== "checked" && v !== "issues").length;
  const failing = verdicts.filter((v) => v === "issues").length;
  return { unchecked, failing, blocked: unchecked + failing > 0 };
}

function gateText({ unchecked, failing }) {
  const parts = [];
  if (unchecked) parts.push(`${count(unchecked, "creative")} ${unchecked === 1 ? "has" : "have"} no Brand QA result yet`);
  if (failing) parts.push(`${count(failing, "creative")} ${failing === 1 ? "fails" : "fail"} Brand QA`);
  return `${parts.join(" and ")}. Approve unlocks when they pass.`;
}

// What the system already did about a finding, from the creatives loop's record (qa.repairs) and the repair kind.
// The record lives in this session only; after a reload the card says so instead of guessing.
const TRIED = {
  copy_mismatch: (r) => `Regenerated the ${r.field ?? "copy"} field`,
  render_clipped: () => "Re-rendered the image",
  needs_human: () => null,
};
function triedText(i) {
  const field = i.repair?.field ?? null;
  const done = (qaOf(i.creative).repairs ?? []).filter((r) => r.rule === i.rule && (!r.field || r.field === field));
  if (i.repair?.kind === "copy_mismatch") {
    const rewrites = done.filter((r) => r.kind === "copy_mismatch").length;
    const what = field ? `the ${field} field` : "the copy";
    const remains = `What remains: edit ${field ? `the ${field}` : "the copy"} on the creative so it matches the offer.`;
    if (rewrites >= 2) return `The system rewrote ${what} twice and the check still fails. ${remains}`;
    if (rewrites === 1) return `The system rewrote ${what} once and the check still fails. ${remains}`;
    return `No automatic rewrite is recorded in this session. ${remains}`;
  }
  if (done.length) return `${done.map((r) => r.label ?? TRIED[r.kind]?.(r) ?? r.kind).join(", then ")}. The check still fails.`;
  return i.repair?.kind === "needs_human" || !i.repair ? "Nothing yet. This one needs a person." : `${TRIED[i.repair.kind](i.repair)} is queued.`;
}

export async function renderReview(root, ctx) {
  const brief = ctx.brief;
  const plan = ctx.plan;
  const id = encodeURIComponent(brief.brief_id);
  const stateEl = h("span.review-state");
  const checksEl = h("div.review-checks-body", { "aria-live": "polite" });
  const statusEl = h("div.review-status");
  const commentsEl = h("ol.comments", { "aria-live": "polite" });
  const historyEl = h("div.history");
  // The note box is built once, so a repaint from a Brand QA event never takes focus or text away from it.
  const reason = h("textarea.review-reason", { name: "reason", rows: 3, "aria-label": "Reason",
    placeholder: "Note for the history. Required to reject, or to approve while message checks fail." });
  reason.addEventListener("input", () => paintAction());

  root.append(
    pageHead("Review", "Every check on the journey and the creatives. Approve unlocks the launch pack; Reject sends the campaign back for changes.", stateEl),
    h("div.review-layout",
      h("section.review-checks.panel", { "aria-label": "Checks" }, h("h2", "Checks"), checksEl),
      h("aside.review-side",
        h("section.panel", { "aria-label": "Decision" }, h("h2", "Decision"), statusEl, reason,
          h("div.review-buttons",
            h("button.btn.secondary", { type: "button", id: "review-reject", onclick: () => decide("ready") }, "Reject"))),
        h("section.panel", { "aria-label": "Comments" }, h("h2", "Comments"), commentsEl, commentForm()))),
    h("section.panel.history-panel", { "aria-label": "Version history" },
      h("div.section-title", h("h2", "Version history"),
        h("button.btn.secondary.small", { type: "button", id: "history-download", onclick: downloadHistory }, "Download JSON")),
      historyEl));

  // Every Brand QA event and every edit re-derives the checks, the gate and the action bar from the plan in memory.
  function evaluate() {
    const checks = planChecks(brief, plan);
    const gate = brandQaGate(plan);
    const overridable = checks.errors.filter((i) => i.step === "journey").length;
    return { checks, gate, overridable, needReason: overridable > 0 && !reason.value.trim() };
  }

  function paintAll() {
    const state = evaluate();
    paintState(state);
    paintChecks(state);
    paintDecision(state);
    paintAction(state);
  }

  function paintState({ checks, gate }) {
    const st = lifecycle(brief.status);
    clear(stateEl, isApproved(st) ? pill("done", statusLabel(brief.status))
      : checks.errors.length ? pill("error", count(checks.errors.length, "failed check"))
        : gate.blocked ? pill("queued", gate.unchecked ? `${gate.unchecked} not checked yet` : `${gate.failing} with issues`)
          : pill("done", "Ready to approve"));
  }

  function paintChecks({ checks, gate }) {
    const ok = checks.creatives.fixed ? "Nothing needs you. The failed checks were fixed automatically."
      : gate.blocked ? "No failed checks so far." : "No failed checks.";
    clear(checksEl,
      h("p.review-summary", { id: "review-summary" }, summaryLine(checks)),
      checks.errors.length ? h("ul.issues.review-issues", checks.errors.map(card)) : h("p.review-ok", ok),
      h("details.review-details", h("summary", "Warnings and passing messages"),
        h("p.muted.small", `${checks.passing} of ${plan.messages.length} messages pass every rule · ${count(checks.warnings.length, "warning")}, which do not block approval`),
        h("ul.issues.review-raw", checks.warnings.map(issueRow))));
  }

  function paintDecision({ gate, overridable }) {
    const st = lifecycle(brief.status);
    const line = isApproved(st) ? (st === "exported" ? "The launch pack was exported." : "Approved. The launch pack is unlocked.")
      : gate.blocked ? "Brand QA has not passed for every creative yet."
        : overridable ? "Approval needs a written reason while message checks fail."
          : "Not approved yet. Approving records who approved and when.";
    clear(statusEl,
      h("p", h("span", { class: `status ${st}` }, h("span.status-dot", { "aria-hidden": "true" }), statusLabel(brief.status))),
      h("p.review-decision", line));
  }

  function paintAction({ gate, overridable, needReason } = evaluate()) {
    if (isApproved(brief.status)) {
      ctx.action({ hint: "Approved. The launch pack exports are unlocked.", label: "Open the launch pack", onClick: () => ctx.go("launch") });
      return;
    }
    const hint = gate.blocked ? gateText(gate)
      : needReason ? `Approve is blocked: ${count(overridable, "check")} failed. Fix them, or write an override reason.`
        : "Approving records who approved and when, then unlocks the launch pack.";
    ctx.action({ hint, label: "Approve", disabled: gate.blocked || needReason, onClick: () => decide("approved") });
  }

  function summaryLine(checks) {
    const c = checks.creatives;
    const msgErrors = checks.errors.filter((i) => i.step === "journey").length;
    return [`${count(c.checked, "creative")} checked. ${c.clean} clean, ${c.fixed} fixed automatically, ${c.open} need you.`,
      checks.unchecked ? `${checks.unchecked} not checked yet.` : null,
      msgErrors ? `${count(msgErrors, "message check")} failed.` : null].filter(Boolean).join(" ");
  }

  // A plain-language card: what the image or message says, what the offer says, what the system already tried.
  function card(i) {
    const langs = i.languages?.length ? ` (${i.languages.map((l) => LANG[l] ?? l).join(" and ")})` : "";
    const facts = i.repair ? [
      i.repair.found ? h("p", h("b", "The image says "), h("span.mono", i.repair.found)) : null,
      i.repair.expected ? h("p", h("b", "The offer says "), h("span.mono", i.repair.expected)) : null,
      h("p", h("b", "Already tried "), triedText(i)),
    ] : [h("p", i.message)];
    return h("li.issue.error.review-card", h("span.issue-text", h("b", `${i.where}${langs}`), i.repair ? h("p", i.message) : null, ...facts,
      h("span.issue-fix", h("b", "What to do: "), fixFor(i), " ", fixLink(i))));
  }

  function fixLink(i) {
    return i.step === "creatives"
      ? h("a", { href: `#/c/${id}/creatives?creative=${encodeURIComponent(i.creative.creative_id)}` }, "Open this creative")
      : h("a", { href: `#/c/${id}/journey` }, "Open journey");
  }

  function issueRow(i) {
    return h(`li.issue.${i.severity}`, h("span.issue-rule", i.rule),
      h("span.issue-text", h("b", `${i.where}: ${ruleName(i.rule)}`), " ", i.message,
        h("span.issue-fix", h("b", "Suggested fix: "), fixFor(i), " ", fixLink(i))));
  }

  async function decide(status) {
    const why = reason.value.trim();
    if (status === "ready" && !why) {
      reason.focus();
      toast("Write what needs to change before rejecting.", "error");
      return;
    }
    try {
      const out = await api("POST", `/api/campaigns/${id}/status`, why ? { status, reason: why } : { status });
      putBrief({ ...brief, status: out?.status ?? status });
      brief.status = out?.status ?? status;
      reason.value = "";
      toast(status === "approved" ? "Approved. The launch pack is unlocked." : "Rejected and sent back to Ready to compose.");
      if (ctx.stale()) return;
      ctx.refreshRail();
      paintAll();
      loadHistory();
    } catch (e) {
      toast(`Could not change the status: ${e.message}`, "error");
    }
  }

  function commentForm() {
    const box = h("textarea", { name: "comment", rows: 2, placeholder: "Add a comment", "aria-label": "Comment" });
    const send = h("button.btn.secondary.small", {
      type: "button",
      onclick: async () => {
        const text = box.value.trim();
        if (!text) return box.focus();
        send.disabled = true;
        try {
          await api("POST", `/api/campaigns/${id}/comments`, { body: text });
          box.value = "";
          await loadComments();
        } catch (e) {
          toast(`Comment not saved: ${e.message}`, "error");
        }
        send.disabled = false;
      },
    }, "Comment");
    return h("div.comment-form", box, send);
  }

  async function loadComments() {
    clear(commentsEl, h("li.muted.small", spin(), " Loading comments"));
    try {
      const rows = asList(await api("GET", `/api/campaigns/${id}/comments`), "comments").map(commentOf);
      if (ctx.stale()) return;
      clear(commentsEl, rows.length ? rows.map((c) => h("li.comment", h("div.comment-meta", h("b", c.by), h("span.muted", fullTime(c.at))), h("p", c.text)))
        : h("li.muted.small", "No comments yet."));
    } catch (e) {
      if (!ctx.stale()) clear(commentsEl, h("li.field-error", errorDetail(e, "The comments service")));
    }
  }

  let history = null;
  async function loadHistory() {
    clear(historyEl, h("p.muted.small", spin(), " Loading history"));
    try {
      history = await api("GET", `/api/campaigns/${id}/history`);
      if (!ctx.stale()) paintHistory();
    } catch (e) {
      if (!ctx.stale()) clear(historyEl, h("p.field-error", errorDetail(e, "The history service")));
    }
  }

  function paintHistory() {
    const versions = asList(history, "versions").map(versionOf);
    const changes = asList(history, "status_changes").map(changeOf);
    const byItem = new Map();
    for (const v of versions) byItem.set(v.item, [...(byItem.get(v.item) ?? []), v]);
    const comparable = [...byItem.entries()].filter(([, vs]) => vs.length > 1);
    clear(historyEl,
      h("div.history-cols",
        h("div", h("h3", "Versions"), versions.length ? h("ol.timeline", versions.slice(-30).reverse().map((v) => h("li", h("b", `${v.item} v${v.n}`), " ",
          h("span.muted", [fullTime(v.at), v.by].filter(Boolean).join(" · ")))))
          : h("p.muted.small", "No saved versions yet. Each edit, rewrite or regenerated field saves one.")),
        h("div", h("h3", "Status changes"), changes.length ? h("ol.timeline", changes.slice().reverse().map((c) => h("li", h("b", statusLabel(c.to)), c.from ? h("span.muted", ` from ${statusLabel(c.from)}`) : null, " ",
          h("span.muted", [fullTime(c.at), c.by].filter(Boolean).join(" · ")), c.reason ? h("p.small", c.reason) : null)))
          : h("p.muted.small", "No status changes yet."))),
      comparable.length ? compareEl(comparable) : null);
  }

  function compareEl(items) {
    const diff = h("div.diff");
    const pickItem = h("select", { name: "compare-item", "aria-label": "Message or creative" }, items.map(([id]) => h("option", { value: id }, id)));
    const pickA = h("select", { name: "version-a", "aria-label": "Compare from version" });
    const pickB = h("select", { name: "version-b", "aria-label": "Compare to version" });
    const list = () => items.find(([id]) => id === pickItem.value)[1];
    const fill = () => {
      const vs = list();
      clear(pickA, vs.map((v, i) => h("option", { value: String(i), selected: i === vs.length - 2 }, `v${v.n}`)));
      clear(pickB, vs.map((v, i) => h("option", { value: String(i), selected: i === vs.length - 1 }, `v${v.n}`)));
      paint();
    };
    const paint = () => clear(diff, compare(list()[pickA.value], list()[pickB.value]));
    pickItem.onchange = fill;
    pickA.onchange = paint;
    pickB.onchange = paint;
    const el = h("div.compare", h("div.compare-pick", h("h3", "Compare"), pickItem, pickA, h("span.muted", "with"), pickB), diff);
    fill();
    return el;
  }

  function downloadHistory() {
    if (!history) return toast("History has not loaded yet.", "error");
    const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(history, null, 2)], { type: "application/json" })), download: `${brief.brief_id}_history.json` });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  }

  ctx.on("qa", paintAll);
  ctx.on("visual", paintAll);
  paintAll();
  await Promise.all([loadComments(), loadHistory()]);
}

// Every text field of a saved message or creative, flattened to "copy_th.headline" style paths.
function flat(obj, prefix = "", out = new Map()) {
  for (const [k, v] of Object.entries(obj ?? {})) {
    const key = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === "object" && !Array.isArray(v)) flat(v, key, out);
    else out.set(key, Array.isArray(v) ? JSON.stringify(v) : v === null || v === undefined ? "" : String(v));
  }
  return out;
}

function compare(a, b) {
  if (!a || !b) return null;
  const was = flat(a.payload), now = flat(b.payload);
  const rows = [...new Set([...was.keys(), ...now.keys()])].filter((k) => (was.get(k) ?? "") !== (now.get(k) ?? ""));
  if (!rows.length) return h("p.muted.small", `v${a.n} and v${b.n} are the same.`);
  return h("table.table.diff-table", h("thead", h("tr", h("th", "Field"), h("th", `v${a.n}`), h("th", `v${b.n}`))),
    h("tbody", rows.map((k) => h("tr", h("td.mono", k), h("td.diff-was", was.get(k) ?? ""), h("td.diff-now", now.get(k) ?? "")))));
}
