import { h } from "../dom.js";
import { humanize } from "../labels.js";

export function pageHead(title, desc, extra = null) {
  return h("header.page-head", h("div", h("h1", title), desc ? h("p.page-desc", desc) : null), extra ? h("div.page-tools", extra) : null);
}

const PILL = { queued: "Queued", starting: "Queued", running: "Running", done: "Ready", error: "Error" };
export function pill(status, text = PILL[status] ?? status) {
  return h(`span.pill.${status}`, h("span.pill-dot", { "aria-hidden": "true" }), text);
}

// Arrow-key movement for a tablist or radiogroup with roving tabindex: returns the index to move to, or null.
export function rovingIndex(e, i, n) {
  const next = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: n - 1 }[e.key];
  if (next === undefined || !n) return null;
  e.preventDefault();
  return (next + n) % n;
}

// Segmented control; options are [value, label] pairs.
export function segmented(label, options, value, onChange, { small = false } = {}) {
  const group = h(`div.seg${small ? ".small" : ""}`, { role: "radiogroup", "aria-label": label });
  const buttons = options.map(([v, text], i) => h("button", {
    type: "button", role: "radio", "aria-checked": String(v === value), tabindex: v === value ? "0" : "-1",
    onclick: () => select(v),
    onkeydown: (e) => {
      const j = rovingIndex(e, i, options.length);
      if (j === null) return;
      select(options[j][0]);
      buttons[j].focus();
    },
  }, text));
  function select(v) {
    buttons.forEach((b, i) => {
      const on = options[i][0] === v;
      b.setAttribute("aria-checked", String(on));
      b.tabIndex = on ? 0 : -1;
    });
    onChange(v);
  }
  group.append(...buttons);
  return group;
}

// Multi-select chips; returns the element. values is a Set the chips mutate.
export function chips(label, options, values, onChange, { min = 1 } = {}) {
  return h("div.chips", { role: "group", "aria-label": label }, options.map(([v, text]) => {
    const b = h("button.chip-toggle", {
      type: "button", "aria-pressed": String(values.has(v)),
      onclick: () => {
        if (values.has(v) && values.size <= min) return;
        values.has(v) ? values.delete(v) : values.add(v);
        b.setAttribute("aria-pressed", String(values.has(v)));
        onChange(values);
      },
    }, text);
    return b;
  }));
}

export const RULES = {
  R1: "Exclusive-for-you opener",
  R2: "Freebie stated before the paid upgrade",
  R3: "Main offer states price, data, speed after allowance and voice",
  R4: "Price shown as the extra amount",
  R5: "VAT phrase beside every price",
  R6: "Freebie and plan start together next billing cycle",
  R7: "End date in the right calendar",
  R8: "Call to action strength and USSD or tap wording",
  R9: "Thai and English say the same thing",
  R10: "A granted freebie is described as already given",
  R11: "Trial charge after the free months is disclosed",
  R12: "English spelling and grammar",
  R13: "On-image numbers match the plan",
  R14: "Each price and phrase appears once on the creative",
  F1: "Every number comes from the offer",
  F2: "Thai and English state the same facts",
  P: "No repeats across the plan",
  J: "Reviewer model note",
  SMS: "SMS length",
  G1: "No prohibited or pressure wording",
  S1: "SMS within the target length",
  L1: "No price, plan name or number split across lines",
  placement_overflow: "Text does not fit its box",
  placement_outside_canvas: "Element outside the visible area",
  placement_safe_area: "Element outside the safe area",
  placement_logo_overlap: "Logo overlaps copy",
  placement_missing: "Required element missing",
  PLAN: "Plan-wide check",
};

export const ruleName = (rule) => RULES[rule] ?? rule;

const FIELD = {
  body_th: "Thai body", body_en: "English body", header_th: "Thai header", header_en: "English header", body: "Body",
  headline: "Headline", subheadline: "Subheadline", hero_value: "Hero value", hero_unit: "Hero unit", badge: "Badge", price_main: "Price",
  price_sub: "Price detail", benefit_main: "Benefit", benefit_sub: "Benefit detail", footer: "Footer", cta: "Call to action",
};

export function issueList(issues) {
  const real = issues.filter((i) => i.severity !== "info");
  if (!real.length) return null;
  return h("ul.issues", real.map((i) => h(`li.issue.${i.severity}`, { title: `Rule ${i.rule}` },
    h("span.issue-text", h("b", ruleName(i.rule)), " ", i.message, i.field ? h("span.issue-field", ` In: ${FIELD[i.field] ?? humanize(i.field)}.`) : null))));
}

export const errorsIn = (issues) => issues.filter((i) => i.severity === "error");
export const warningsIn = (issues) => issues.filter((i) => i.severity === "warning");

export function empty(title, text, action = null) {
  return h("div.empty", h("h2", title), h("p", text), action);
}

// What went wrong in one line: the HTTP status when the server answered, the transport error when it did not.
export function errorDetail(e, what) {
  if (e?.status) return `${what} returned HTTP ${e.status}.`;
  return `${what} could not be reached (${String(e?.message ?? e)}).`;
}

// Every failed load reads the same way: what failed, the status code, what was not affected, and a way out.
export function errorState(title, e, what, { retry, unaffected = "Nothing was changed." } = {}) {
  return h("div.empty.error-state", { role: "alert" }, h("h2", title), h("p", `${errorDetail(e, what)} ${unaffected}`),
    h("div.empty-actions",
      retry ? h("button.btn.primary", { type: "button", onclick: retry }, "Try again") : null,
      h("a.btn.secondary", { href: "#/runs" }, "View runs")));
}

export function spin() {
  return h("span.spinner", { "aria-hidden": "true" });
}
