import { api } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { smsSegments } from "../sms.js";
import { store, queuePaint, visualOf, tracked, saveMessage } from "../store.js";
import { pageHead, segmented, issueList, errorsIn, warningsIn, spin, rovingIndex } from "./common.js";
import { messageTag, count as plural, todayIso, bothDates, offsetDays } from "../format.js";
import { smsPhone, mmsPhone, pnsPhone } from "./devices.js";

const selectedStage = new Map();
const CTA_LONG = { soft: "Soft call to action", medium: "Medium call to action", urgent: "Urgent call to action", final: "Final call" };

const numbersIn = (m) => new Set(`${m.header_th ?? ""} ${m.body_th} ${m.header_en ?? ""} ${m.body_en}`.match(/\d+(?:[.,]\d+)?/g) ?? []).size;

// SMS length targets from Settings (GET /api/config/guardrails); the defaults hold until it answers.
const smsTargets = { th: { min: 50, max: 70 }, en: { min: 100, max: 120 } };
let targetsLoaded = null;
function loadTargets() {
  targetsLoaded ??= api("GET", "/api/config/guardrails").then((g) => Object.assign(smsTargets, g?.sms_length ?? {})).catch(() => null);
  return targetsLoaded;
}

// Thai is counted in grapheme clusters, as the validator's S1 rule counts it; a vowel mark is not a character of its own.
const graphemes = new Intl.Segmenter("th", { granularity: "grapheme" });
const charCount = (text, lang) => (lang === "th" ? [...graphemes.segment(String(text ?? ""))].length : String(text ?? "").length);

// An SMS whose Thai or English body is outside its length target, which the facts check does not measure.
const lengthOff = (msg) => msg.channel === "SMS" && ["th", "en"].some((lang) => {
  const t = smsTargets[lang];
  const n = charCount(msg[`body_${lang}`], lang);
  return !!t && (n < t.min || n > t.max);
});

export function trustOf(msg, report) {
  if (!report) return { kind: "unknown", text: "Not checked yet" };
  const errs = errorsIn(report.issues), warns = warningsIn(report.issues);
  if (errs.length) return { kind: "error", text: `${errs.length === 1 ? "1 issue" : `${errs.length} issues`} to fix` };
  if (warns.length) return { kind: "warning", text: `Facts verified, ${warns.length === 1 ? "1 note" : `${warns.length} notes`}` };
  if (lengthOff(msg)) return { kind: "warning", text: "Facts verified, length off target" };
  return { kind: "pass", text: `All ${numbersIn(msg)} facts verified` };
}

// The stage's send day: launch plus its offset ("D1+5" is six days after launch). Null when the brief has no launch date.
function sendDateFor(brief, m) {
  const stage = brief.stages.find((s) => s.key === m.stage_key);
  if (!stage || !brief.launch_date) return null;
  const [y, mo, d] = brief.launch_date.split("-").map(Number);
  return new Date(Date.UTC(y, mo - 1, d + offsetDays(stage.send_offset))).toISOString().slice(0, 10);
}

function lengthPart(text, lang) {
  const n = charCount(text, lang);
  const t = smsTargets[lang];
  const off = t && (n < t.min || n > t.max);
  return h("span", { class: off ? "warn" : "", "data-lang": lang, title: t ? `Target ${t.min} to ${t.max} ${lang === "th" ? "Thai characters" : "characters"}` : "" },
    `${lang.toUpperCase()} ${t ? `${n} of ${t.min}-${t.max}${off ? (n > t.max ? `, ${n - t.max} over` : `, ${t.min - n} under`) : ""}` : n}`);
}

// Both languages against their targets; `live` replaces one language's text while it is being typed.
function lengthLine(m, live = {}) {
  return [lengthPart(live.th ?? m.body_th, "th"), " · ", lengthPart(live.en ?? m.body_en, "en"), " chars"];
}

// Phrases that must stay on one line: numbers with their unit, prices, USSD codes and the package name.
function keepTogether(brief, lang) {
  const name = lang === "th" ? brief.offer.plan_name_th : brief.offer.plan_name_en;
  const unit = "GB|MB|Mbps|THB|Baht|บ\\.|บาท|นาที|mins?|minutes|วัน|days?|ชม\\.|ชั่วโมง|hours?|เดือน|months?";
  const parts = [`\\*[\\d*]+#`, `\\d[\\d,.]*\\s?(?:${unit})`];
  if (name && /\s/.test(name)) parts.unshift(name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  return new RegExp(parts.join("|"), "g");
}

// The SMS bubble at two representative screen widths, with any protected phrase that wraps across lines flagged.
const WIDTHS = [320, 375];
function smsPreview(brief, text, lang) {
  const flags = h("ul.lb-flags");
  const frames = WIDTHS.map((w) => {
    const bubble = h("div.lb-bubble", { lang });
    const re = keepTogether(brief, lang);
    let last = 0;
    for (const m of String(text ?? "").matchAll(re)) {
      bubble.append(text.slice(last, m.index), h("span.lb-keep", m[0]));
      last = m.index + m[0].length;
    }
    bubble.append(String(text ?? "").slice(last));
    // An iMessage-style bubble takes about 75% of the screen, less the screen's 16 px margins.
    return { w, bubble, el: h("figure.lb-frame", h("figcaption.muted.small", `${w} px`), h("div.lb-screen", { style: { width: `${Math.round(w * 0.75)}px` } }, bubble)) };
  });
  const check = () => {
    if (!flags.isConnected) return;
    const found = frames.flatMap(({ w, bubble }) => [...bubble.querySelectorAll(".lb-keep")].filter((s) => {
      const rects = [...s.getClientRects()].filter((r) => r.width > 0);
      const split = new Set(rects.map((r) => Math.round(r.top))).size > 1;
      s.classList.toggle("split", split);
      return split;
    }).map((s) => ({ w, text: s.textContent })));
    clear(flags, found.map((f) => h("li.warn", `"${f.text}" breaks across two lines at ${f.w} px`)));
    summary.textContent = found.length ? `Line breaks: ${found.length === 1 ? "1 phrase splits" : `${found.length} phrases split`}` : "Preview at 320 and 375 px";
    summary.classList.toggle("warn", found.length > 0);
  };
  // Content inside a closed <details> has no layout to measure, so the frames start open and fold unless a phrase splits.
  const summary = h("summary", "Preview at 320 and 375 px");
  const box = h("details.lb-preview", { open: true }, summary, h("div.lb-frames", frames.map((f) => f.el)), flags);
  requestAnimationFrame(() => requestAnimationFrame(() => {
    check();
    if (!flags.childElementCount) box.open = false;
  }));
  return { el: box, check };
}

export function renderJourney(root, ctx) {
  const brief = ctx.brief;
  const plan = ctx.plan;
  const byStage = (key) => plan.messages.filter((m) => m.stage_key === key);
  const stages = brief.stages.filter((s) => byStage(s.key).length);
  if (!selectedStage.has(brief.brief_id)) selectedStage.set(brief.brief_id, stages[0]?.key);
  const strip = h("div.stage-strip", { role: "tablist", "aria-label": "Journey stages" });
  const detail = h("section.stage-detail", { role: "tabpanel", id: "stage-panel" });
  // Plan-level checks (report key "PLAN") once per step, as a pill beside the language toggle; the detail opens on demand.
  const planEl = h("details.plan-checks");
  const offerEnd = brief.offer.offer_end_date;
  const ended = offerEnd && offerEnd < todayIso()
    ? h("p.flow-notice", { role: "status" }, `The offer ended on ${bothDates(offerEnd)}. These messages still quote it. Set a new end date on Facts and compose again.`)
    : null;

  root.append(
    pageHead("Journey", "Pick a stage to see its messages on a phone. Click any text to edit it; it is re-checked when you click away.",
      h("div.head-tools", planEl, segmented("Preview language", [["th", "ไทย TH"], ["en", "English EN"]], store.journeyLang, (v) => {
        store.journeyLang = v;
        renderDetail();
      }))),
    ...(ended ? [ended] : []),
    strip, detail);

  const PLAN_SCOPE = "Price-delta framing in at least one stage, end-date coverage, call-to-action escalation and repeated openers across the journey.";
  function renderPlanChecks() {
    const r = plan.reports.PLAN;
    const errs = r ? errorsIn(r.issues).length : 0, warns = r ? warningsIn(r.issues).length : 0;
    const kind = !r ? "unknown" : errs ? "error" : warns ? "warning" : "pass";
    const wasOpen = planEl.open;
    planEl.className = `plan-checks ${kind}`;
    planEl.open = wasOpen || errs > 0 && !planEl.dataset.seen;
    planEl.dataset.seen = "1";
    clear(planEl,
      h("summary", { title: PLAN_SCOPE },
        h(`span.trust-badge.${kind}`, !r ? "Plan-wide checks not run"
          : errs ? `Plan-wide: ${plural(errs, "issue")}`
            : warns ? `Plan-wide checks passed · ${plural(warns, "note")}` : "Plan-wide checks passed")),
      h("div.plan-pop", h("p.muted.small", PLAN_SCOPE), r ? issueList(r.issues) ?? h("p.small", "No issues across the journey.") : h("p.small", "Compose the plan again to run them.")));
  }
  renderPlanChecks();
  ctx.on("plan", (id) => id === brief.brief_id && renderPlanChecks());

  function pickStage(key, focus = false) {
    selectedStage.set(brief.brief_id, key);
    renderStrip();
    renderDetail();
    if (focus) strip.querySelector(`[data-key="${key}"]`)?.focus();
  }

  // Each cell says in words what its colour means: "1 note" or "2 errors". A passing stage shows nothing extra.
  function renderStrip() {
    const sel = selectedStage.get(brief.brief_id);
    clear(strip, stages.map((s, i) => {
      const msgs = byStage(s.key);
      const reports = msgs.map((m) => plan.reports[m.message_id]?.issues ?? []);
      const errs = reports.reduce((n, is) => n + errorsIn(is).length, 0);
      const notes = reports.reduce((n, is) => n + warningsIn(is).length, 0);
      const on = s.key === sel;
      return h("button.strip-stop", {
        type: "button", role: "tab", "aria-selected": String(on), "aria-controls": "stage-panel", class: on ? "on" : "", tabindex: on ? "0" : "-1",
        "data-key": s.key, title: `${s.objective} ${CTA_LONG[s.cta_strength] ?? ""}`.trim(),
        onclick: () => pickStage(s.key),
        onkeydown: (e) => {
          const j = rovingIndex(e, i, stages.length);
          if (j !== null) pickStage(stages[j].key, true);
        },
      },
      h("span.strip-row", h("b.strip-day", s.send_offset),
        errs ? h("span.strip-state.error", plural(errs, "error")) : notes ? h("span.strip-state.warning", plural(notes, "note")) : null),
      h("span.strip-row", h("span.strip-tone", s.tone), h("span.strip-chans", msgs.map((m) => m.channel).join(" · "))));
    }));
  }

  function creativeFor(m) {
    return plan.creatives.filter((c) => c.message_id === m.message_id).sort((a, b) => a.variant - b.variant)[0] ?? null;
  }

  function renderDetail() {
    const key = selectedStage.get(brief.brief_id);
    const stage = brief.stages.find((s) => s.key === key);
    const lang = store.journeyLang;
    detail.setAttribute("aria-label", `${stage.send_offset} ${stage.tone}. ${stage.objective}`);
    clear(detail, h("div.device-row", byStage(key).map((m) => column(m, lang))));
  }

  function column(m, lang) {
    const card = h("div.trust-card");
    const onEdit = async (field, text) => {
      const before = m[field];
      m[field] = text;
      renderCard(card, m, lang, "Saving and re-checking against the offer");
      try {
        const { persisted } = await saveMessage(plan, m);
        if (!persisted) toast(`${messageTag(brief, m.message_id, " ")} re-checked. Saving is not available, so the edit lasts for this session only.`, "info");
      } catch (e) {
        m[field] = before;
        toast(`Could not save ${messageTag(brief, m.message_id, " ")}: ${e.message}. The text was put back.`, "error");
        if (!ctx.stale()) renderDetail();
      }
      if (ctx.stale()) return;
      renderCard(card, m, lang);
      renderStrip();
      updateAction();
    };
    const device = m.channel === "SMS" ? smsPhone(m, lang, onEdit) : m.channel === "MMS" ? mmsPhone(m, lang, creativeFor(m), onEdit) : pnsPhone(m, lang, creativeFor(m), onEdit, sendDateFor(brief, m));
    renderCard(card, m, lang);
    // The length line follows the text as it is typed, before the edit is saved and re-checked.
    if (m.channel === "SMS") {
      device.addEventListener("input", (e) => {
        if (!e.target.classList?.contains("bubble-text")) return;
        card.querySelector(".sms-len")?.replaceChildren(...lengthLine(m, { [lang]: e.target.textContent }));
      });
    }
    return h("article.device-col", h("p.device-label", { title: `Message id ${m.message_id}` }, h("b", m.channel)), device, card);
  }

  function renderCard(card, m, lang, busy = null) {
    const report = plan.reports[m.message_id];
    const trust = trustOf(m, report);
    const seg = m.channel === "SMS" ? smsSegments(m[`body_${lang}`]) : null;
    const tag = messageTag(brief, m.message_id, " ");
    const noteErr = h("p.field-error", { id: `note-err-${m.message_id}` });
    const note = h("input.note", {
      type: "text", name: `note-${m.message_id}`, placeholder: "e.g. warmer opener", "aria-label": `Note for the rewrite of ${tag}`,
      "aria-describedby": noteErr.id,
      oninput: () => {
        noteErr.textContent = "";
        note.removeAttribute("aria-invalid");
        note.classList.remove("nudge");
      },
    });
    const rewrite = h("button.btn.secondary.small", {
      type: "button",
      onclick: async () => {
        if (!note.value.trim()) {
          noteErr.textContent = "Add a note first, for example: warmer opener.";
          note.setAttribute("aria-invalid", "true");
          note.classList.add("nudge");
          note.focus();
          return;
        }
        rewrite.disabled = true;
        renderBusy("Rewriting with your note");
        try {
          const out = await tracked({ kind: "regenerate_message", briefId: brief.brief_id, model: plan.model, label: m.message_id }, "POST", "/api/messages/regenerate", { brief_id: brief.brief_id, message_id: m.message_id, feedback: note.value.trim() },
            (p) => renderBusy(p));
          Object.assign(m, out.message);
          plan.reports[m.message_id] = out.report;
          if (!ctx.stale()) {
            renderDetail();
            renderStrip();
            updateAction();
          }
        } catch (e) {
          toast(`Rewrite of ${tag} failed: ${e.message}`, "error", { href: "#/runs", label: "View run" });
          if (!ctx.stale()) renderCard(card, m, lang);
        }
      },
    }, "Rewrite with note");
    function renderBusy(text) {
      card.querySelector(".trust-badge")?.replaceWith(h("p.trust-badge.busy", spin(), text));
    }
    // Length, encoding and the judge share one quiet line under the badge. Over 3 parts the SMS bill is worth a warning.
    const judge = report?.judge_stale
      ? h("span", { title: `Edited text is re-scored on the next compose or rewrite.${report.judge_before !== null ? ` Score before the edit: ${report.judge_before}/10.` : ""}` }, "judge pending")
      : report?.judge_score !== null && report?.judge_score !== undefined ? h("span", { title: "Independent judge score" }, `judge ${report.judge_score}/10`) : null;
    const long = seg && seg.parts > 3;
    const metaLine = seg || judge ? h("p.sms-count",
      seg ? h("span.sms-len", lengthLine(m)) : null, seg ? " · " : null,
      seg ? h("span", { class: long ? "warn" : "" }, `${seg.encoding} · ${long ? `billed as ${seg.parts} SMS` : `${seg.parts} SMS`}`) : null,
      seg && judge ? " · " : null, judge) : null;
    clear(card,
      busy ? h("p.trust-badge.busy", spin(), busy) : h(`p.trust-badge.${trust.kind}`, trust.text),
      metaLine,
      report ? issueList(report.issues) : null,
      seg ? smsPreview(brief, m[`body_${lang}`], lang).el : null,
      report?.judge_notes ? h("details.judge-notes", h("summary", "Reviewer note"), h("p", report.judge_notes)) : null,
      h("div.rewrite", note, rewrite),
      noteErr);
  }

  renderStrip();
  renderDetail();
  loadTargets().then(() => !ctx.stale() && renderDetail());

  function updateAction() {
    const total = plan.messages.length;
    const kinds = plan.messages.map((m) => trustOf(m, plan.reports[m.message_id]).kind);
    const failing = kinds.filter((k) => k === "error").length;
    const noted = kinds.filter((k) => k === "warning").length;
    const painted = plan.creatives.filter((c) => visualOf(c).status === "done").length;
    const n = plan.creatives.length;
    ctx.action({
      hint: `${total - failing} of ${total} messages pass.${noted ? ` ${noted} ${noted === 1 ? "has notes" : "have notes"}.` : ""}${failing ? ` ${failing} ${failing === 1 ? "needs" : "need"} a fix before export.` : ""} Next: paint a scene for each of the ${n} creatives and typeset the checked copy on it.`,
      label: painted === n && painted ? "Open the creatives" : `Generate ${n} creatives`,
      onClick: () => {
        queuePaint(plan, plan.creatives.filter((c) => visualOf(c).status !== "done"));
        ctx.go("creatives");
      },
    });
  }
  updateAction();
}
