import { clear, h } from "../dom.js";
import { bothDates, enDate, thb, todayIso, lifecycleOf, STATUS_LABEL } from "../format.js";
import { store, optionsFor, confirmedFor, startCompose } from "../store.js";
import { pageHead, segmented, chips } from "./common.js";

const working = new Map(); // brief_id -> edited copy, kept while the user moves between steps

// Facts that block composing, each with the one-line reason shown beside the field.
const UNLOCKED = new Set(["imported", "needs_facts"]);
const HAS_PLAN = new Set(["in_review", "approved", "exported"]);

// An NBO or free-text draft (needs_facts, no catalog row) guesses its end date; a catalog row says which facts it lacked.
const guessed = (brief, key) => (brief.catalog ? (brief.catalog.missing_facts ?? []).includes(key) : lifecycleOf(brief) === "needs_facts" && key === "offer_end_date");

export function missingFacts(brief) {
  const o = brief.offer;
  const draft = lifecycleOf(brief) === "needs_facts" && !brief.catalog;
  const out = [];
  if (!(Number(o.target_price_thb) > 0)) out.push({ key: "target_price_thb", reason: "Enter the plan price customers will pay." });
  if (!o.ussd && brief.stages.some((s) => s.channels.some((c) => c === "SMS" || c === "MMS"))) {
    out.push({ key: "ussd", reason: draft ? "NBO drafts leave the USSD code blank. SMS and MMS need one to dial." : "SMS and MMS need a USSD code to dial." });
  }
  if (!o.offer_end_date) out.push({ key: "offer_end_date", reason: "Set the date the offer ends." });
  else if (o.offer_end_date < todayIso()) out.push({ key: "offer_end_date", reason: `Offer ended on ${bothDates(o.offer_end_date)}. Set a new end date to compose.` });
  else if (brief.launch_date && o.offer_end_date < brief.launch_date) {
    out.push({ key: "offer_end_date", reason: `The offer ends before the launch on ${enDate(brief.launch_date)}. Set an end date on or after launch.` });
  } else if (UNLOCKED.has(lifecycleOf(brief)) && guessed(brief, "offer_end_date") && !confirmedFor(brief.brief_id).has("offer_end_date")) {
    out.push({ key: "offer_end_date", reason: brief.catalog ? "The catalog row has no end date; this is a placeholder. Confirm or change it." : "NBO drafts guess 28 days after launch. Confirm or change it.", confirm: true });
  }
  if (!brief.stages.length) out.push({ key: "stages", reason: "Add at least one journey stage." });
  if (!brief.stages.every((s) => s.channels.length)) out.push({ key: "stages", reason: "Every stage needs at least one channel." });
  return out;
}

export async function renderFacts(root, ctx) {
  const original = ctx.brief;
  if (!working.has(original.brief_id) || working.get(original.brief_id).status !== original.status) working.set(original.brief_id, structuredClone(original));
  const brief = working.get(original.brief_id);
  const o = brief.offer;
  const opts = optionsFor(brief.brief_id);
  const confirmed = confirmedFor(brief.brief_id);
  const fieldEls = new Map(); // fact key -> wrapper, to mark missing ones

  // The label holds only the label, input and hint. The reason and any action sit beside it, not inside it, and the input points at the reason.
  function field(label, key, get, set, { type = "text", suffix = "", hint = "", width = "", lang } = {}) {
    const reasonId = `r-${key}`;
    const input = h("input", {
      type, value: get() ?? "", lang, id: `f-${key}`, "aria-describedby": reasonId, inputmode: type === "number" ? "decimal" : undefined, step: type === "number" ? "any" : undefined,
      oninput: (e) => {
        const v = e.target.value;
        set(type === "number" ? (v === "" ? null : Number(v)) : v === "" ? null : v);
        if (key === "offer_end_date") confirmed.add(key);
        refresh();
      },
    });
    const wrap = h("div.fact", { class: width },
      h("label.fact-lbl", { for: `f-${key}` },
        h("span.fact-label", label),
        h("span.fact-input", input, suffix ? h("span.fact-suffix", suffix) : null),
        hint ? h("span.fact-hint", typeof hint === "function" ? hint() : hint) : null),
      h("span.fact-reason", { id: reasonId, "aria-live": "polite" }));
    fieldEls.set(key, wrap);
    return wrap;
  }

  function toggle(label, get, set) {
    return h("label.fact-check", h("input", { type: "checkbox", name: label, checked: !!get(), onchange: (e) => (set(e.target.checked), refresh()) }), h("span", label));
  }

  const deltaEl = h("span.delta");
  const endEl = h("span.dual-date");
  const endField = field("Offer ends", "offer_end_date", () => o.offer_end_date, (v) => (o.offer_end_date = v), { type: "date", width: "wide" });
  endField.querySelector(".fact-lbl > .fact-input").after(endEl);
  const confirmBtn = h("button.btn.secondary.small", { type: "button", onclick: () => (confirmed.add("offer_end_date"), refresh()) }, "Date is correct");

  const card = h("section.offer-card", { "aria-label": "Offer facts" },
    h("div.offer-card-head",
      h("div", h("h2.card-title", "Offer card"), h("p.card-sub.mono", { title: `Plan code ${o.plan_code}` }, `${o.product_line} · ${o.offer_id}`)),
      h("div.price-jump", deltaEl)),
    group("Price", [
      field("Current price", "current_price_thb", () => o.current_price_thb, (v) => (o.current_price_thb = v), { type: "number", suffix: "THB" }),
      field("New plan price", "target_price_thb", () => o.target_price_thb, (v) => (o.target_price_thb = v), { type: "number", suffix: "THB" }),
      h("label.fact.wide", h("span.fact-label", "VAT"), h("span.fact-input", h("select", { name: "vat_mode", onchange: (e) => (o.vat_mode = e.target.value, refresh()) },
        h("option", { value: "excl", selected: o.vat_mode === "excl" }, "Excluding VAT (postpaid)"),
        h("option", { value: "incl", selected: o.vat_mode === "incl" }, "Including VAT (prepaid)")))),
    ]),
    group("Data", o.data_tiers.map((t, i) => [
      field(i === 0 ? "Allowance" : `Tier ${i + 1}`, `tier${i}_gb`, () => t.amount_gb, (v) => (t.amount_gb = v), { type: "number", suffix: "GB", hint: t.amount_gb === null ? "Blank means unlimited" : "" }),
      field("Speed", `tier${i}_speed`, () => t.speed, (v) => (t.speed = v ?? "")),
    ]).flat()),
    group("Voice", [
      field("All networks", "voice_all", () => o.voice.all_networks_min, (v) => (o.voice.all_networks_min = v), { type: "number", suffix: "min" }),
      field("Cap per call", "voice_cap", () => o.voice.per_call_cap_min, (v) => (o.voice.per_call_cap_min = v), { type: "number", suffix: "min" }),
      field("Excess rate", "voice_rate", () => o.voice.excess_rate_thb_per_min, (v) => (o.voice.excess_rate_thb_per_min = v), { type: "number", suffix: "THB/min" }),
      toggle("Free AIS-to-AIS calls 24 hrs", () => o.voice.onnet_free_24h, (v) => (o.voice.onnet_free_24h = v)),
    ]),
    ...o.freebies.map((f, i) => group(o.freebies.length > 1 ? `Freebie ${i + 1}` : "Freebie", [
      field("Name (EN)", `fb${i}_en`, () => f.name_en, (v) => (f.name_en = v ?? ""), { width: "wide" }),
      field("Name (TH)", `fb${i}_th`, () => f.name_th, (v) => (f.name_th = v ?? ""), { width: "wide", lang: "th" }),
      f.kind === "data" ? field("Data", `fb${i}_gb`, () => f.data_gb, (v) => (f.data_gb = v), { type: "number", suffix: "GB" }) : null,
      field("Valid for", `fb${i}_days`, () => f.validity_days, (v) => (f.validity_days = v), { type: "number", suffix: "days" }),
      field("or hours", `fb${i}_hours`, () => f.validity_hours, (v) => (f.validity_hours = v), { type: "number", suffix: "hrs" }),
      f.kind === "content" ? field("Free months", `fb${i}_months`, () => f.free_months, (v) => (f.free_months = v), { type: "number" }) : null,
      f.kind === "content" ? field("Then", `fb${i}_after`, () => f.price_after_thb, (v) => (f.price_after_thb = v), { type: "number", suffix: "THB/mo" }) : null,
    ])),
    group("How to claim", [
      field("USSD code", "ussd", () => o.ussd, (v) => (o.ussd = v), { hint: "For example *788*1061#", width: "wide" }),
      field("Action link", "action_link", () => o.action_link, (v) => (o.action_link = v), { width: "wide", hint: "Optional, used by PNS" }),
      toggle("Freebie and plan start next billing cycle", () => o.activation_next_billing_cycle, (v) => (o.activation_next_billing_cycle = v)),
      toggle("No SIM change needed", () => o.no_sim_change, (v) => (o.no_sim_change = v)),
    ]),
    group("Dates", [
      field("Launch", "launch_date", () => brief.launch_date, (v) => (brief.launch_date = v), { type: "date" }),
      endField,
    ]));
  endField.append(confirmBtn);

  const stagesEl = h("ol.stage-list");
  const stageReason = h("p.fact-reason.block", { "aria-live": "polite" });
  fieldEls.set("stages", stageReason);
  function renderStages() {
    clear(stagesEl, brief.stages.map((s, i) => h("li.stage-row",
      h("input.stage-offset", { name: `${s.key}-offset`, value: s.send_offset, "aria-label": `Stage ${i + 1} send day`, oninput: (e) => (s.send_offset = e.target.value) }),
      h("input.stage-tone", { name: `${s.key}-tone`, value: s.tone, "aria-label": `Stage ${i + 1} tone`, oninput: (e) => (s.tone = e.target.value) }),
      h("span.stage-channels", ["SMS", "MMS", "PNS"].map((c) => h("button.chip-toggle.tiny", {
        type: "button", "aria-pressed": String(s.channels.includes(c)), "aria-label": `Stage ${i + 1} ${c}`,
        onclick: (e) => {
          s.channels = s.channels.includes(c) ? s.channels.filter((x) => x !== c) : ["SMS", "MMS", "PNS"].filter((x) => x === c || s.channels.includes(x));
          e.currentTarget.setAttribute("aria-pressed", String(s.channels.includes(c)));
          refresh();
        },
      }, c))))));
  }
  renderStages();

  const langs = new Set(brief.creative_languages);
  const LANG_CODE = { th: "TH", en: "EN", bilingual: "Bilingual" };
  const langHint = h("span.opt-hint", { "aria-live": "polite" });
  const paintLangHint = () => {
    const picked = ["th", "en", "bilingual"].filter((x) => langs.has(x));
    langHint.textContent = `Makes ${picked.length} ${picked.length === 1 ? "file" : "files"} per creative (${picked.map((x) => LANG_CODE[x]).join(", ")})`;
  };
  paintLangHint();
  const audiences = new Set(opts.audiences);
  const side = h("aside.facts-side",
    h("section.panel",
      h("div.section-title", h("h2", "Journey"), h("p", `${brief.stages.length} stages from launch day`)),
      h("div.stage-head", h("span", "Send"), h("span", "Tone"), h("span", "Channels")),
      stagesEl, stageReason),
    h("section.panel",
      h("div.section-title", h("h2", "Options")),
      h("div.opt", h("span.opt-label", "Creative languages"), chips("Creative languages", [["th", "Thai"], ["en", "English"], ["bilingual", "Bilingual"]], langs,
        (v) => ((brief.creative_languages = ["th", "en", "bilingual"].filter((x) => v.has(x))), paintLangHint())), langHint),
      h("div.opt", h("span.opt-label", "Creatives per message"), segmented("Creatives per message", [[1, "1"], [2, "2"], [3, "3"]], opts.variants, (v) => (opts.variants = v), { small: true })),
      h("div.opt", h("span.opt-label", "Audience variants"), chips("Audience variants", [["core", "Core"], ["gamer", "Gamer"], ["streamer", "Streamer"], ["new_joiner", "New joiner"]], audiences,
        (v) => (opts.audiences = [...v]))),
      h("div.opt", h("span.opt-label", "Copy model"), segmented("Copy model", [["quality", "Quality"], ["fast", "Fast"]], opts.model, (v) => (opts.model = v), { small: true }),
        h("span.opt-hint", "Quality uses Claude Opus. Fast uses Claude Sonnet, about twice as quick.")),
      HAS_PLAN.has(lifecycleOf(original)) ? h("label.fact-check", h("input", { type: "checkbox", name: "rerun", checked: opts.rerun, onchange: (e) => (opts.rerun = e.target.checked) }),
        h("span", "Weekly re-run: write fresh openers and concepts, no repeats of the last run")) : null));

  const needs = h("section.needs", { "aria-live": "polite" });
  const status = lifecycleOf(original);
  const statusLine = h("p.small", { style: { marginBottom: "12px" } },
    h("span.status", { class: status }, h("span.status-dot", { "aria-hidden": "true" }), h("b", STATUS_LABEL[status] ?? status)), " ",
    original.catalog ? h("span.muted", ` From catalog row ${original.catalog.offer_code} x ${original.catalog.segment_code}${original.catalog.granularity ? ` (${original.catalog.granularity})` : ""}.`) : null);
  root.append(
    pageHead("Check the offer facts", "The copy may only use these numbers. The validator checks every message against them."),
    statusLine, needs,
    h("div.facts-layout", card, side));
  const LABEL = { ussd: "USSD code", offer_end_date: "End date", target_price_thb: "New plan price", stages: "Journey" };
  // A campaign with a plan can still be re-composed, so its missing facts are advice, not a blocker.
  const advisory = HAS_PLAN.has(status);
  function renderNeeds(missing) {
    const count = missing.length === 1 ? "1 fact" : `${missing.length} facts`;
    needs.classList.toggle("advisory", advisory);
    clear(needs, missing.length ? [h("h2", advisory ? `Re-running needs ${count}` : `${count} block${missing.length === 1 ? "s" : ""} composing`),
      h("ul", missing.map((m) => h("li", h("button.need", {
        type: "button",
        onclick: () => {
          const el = document.getElementById(`f-${m.key}`) ?? fieldEls.get(m.key);
          el?.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" });
          el?.focus?.({ preventScroll: true });
        },
      }, h("b", LABEL[m.key] ?? m.key), " ", m.reason, h("span.need-go", "Fix →"))))),
    ] : h("p.needs-ok", "All required facts are filled in. Check the numbers once more, then lock them."));
    needs.classList.toggle("ok", !missing.length);
  }

  function refresh() {
    const p = o.current_price_thb, t = o.target_price_thb;
    // An upsell, not a discount: the old price stays plain (no strike-through) and the delta stays neutral.
    clear(deltaEl, p !== null && t ? [h("span.from", Number(p).toLocaleString("en-US")), h("span.arrow", "→"), h("b", `${thb(t)}/month`), h("small", `${t - p >= 0 ? "+" : "−"}${thb(Math.abs(t - p))}/month`)]
      : h("b", t ? `${thb(t)}/month` : "No price"));
    clear(endEl, bothDates(o.offer_end_date));
    const missing = missingFacts(brief);
    renderNeeds(missing);
    for (const [key, el] of fieldEls) {
      const m = missing.find((x) => x.key === key);
      el.classList.toggle("missing", !!m);
      el.querySelector?.(".fact-reason") ? (el.querySelector(".fact-reason").textContent = m?.reason ?? "") : (el.textContent = m?.reason ?? "");
    }
    confirmBtn.hidden = !missing.some((x) => x.confirm);
    const job = store.compose.get(brief.brief_id);
    const running = job && !["done", "error", "confirm"].includes(job.status);
    // The missing-fact box above already names what is missing, so the bar says nothing while facts are missing.
    ctx.action({
      hint: running ? "A compose run is already going for this campaign."
        : missing.length ? ""
          : UNLOCKED.has(status) ? `Locking moves this campaign from ${STATUS_LABEL[status]} to Ready to compose, then writes ${brief.stages.reduce((n, s) => n + s.channels.length, 0)} messages in Thai and English and checks each one.`
          : `Saves the brief, then writes ${brief.stages.reduce((n, s) => n + s.channels.length, 0)} messages in Thai and English and checks each one.`,
      label: running ? "Watch the run"
        : missing.length ? `Fix ${missing.length === 1 ? "1 fact" : `${missing.length} facts`} first`
          : opts.rerun ? "Lock facts and re-run" : "Lock facts and compose",
      disabled: !running && missing.length > 0,
      onClick: () => {
        if (!running) {
          working.delete(brief.brief_id);
          startCompose({ ...brief, status: UNLOCKED.has(lifecycleOf(brief)) ? "ready" : lifecycleOf(brief) });
        }
        ctx.go("compose");
      },
    });
  }
  refresh();
}

function group(title, fields) {
  return h("fieldset.fact-group", h("legend", title), h("div.fact-grid", fields.filter(Boolean)));
}
