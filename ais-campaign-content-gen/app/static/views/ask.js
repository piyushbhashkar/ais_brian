// Ask (Genie): questions in plain language over the campaign tables, answered by the Genie space with its SQL and rows.
import { api } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { tracked } from "../store.js";
import { pageHead, spin } from "./common.js";

const SUGGESTED = [
  "Which channel had the highest click-through rate last month?",
  "Compare conversions by variant for each campaign",
  "How many customers are in each segment for the current offers?",
  "Which offers end in the next 14 days?",
];
const MAX_ROWS = 200;

// One conversation per browser session, so follow-up questions keep their context.
const chat = { conversationId: null, turns: [] };

export async function renderAsk(root, ctx) {
  const prefill = new URLSearchParams(location.hash.split("?")[1] ?? "").get("q") ?? "";
  let spaceUrl = null;
  const thread = h("ol.ask-thread", { "aria-live": "polite" });
  const input = h("textarea.ask-input", { name: "question", rows: 1, placeholder: "Ask about offers, campaigns or results", "aria-label": "Question for Genie" }, prefill);
  const send = h("button.btn.primary.small.ask-send", { type: "submit" }, "Ask");
  const genieLink = h("a.btn.secondary", { target: "_blank", rel: "noopener", hidden: true }, "Open in Genie");
  const newChat = h("button.btn.ghost", { type: "button", hidden: true, onclick: () => {
    chat.conversationId = null;
    chat.turns = [];
    paint();
    input.focus();
  } }, "New chat");
  const form = h("form.ask-form", { onsubmit: (e) => (e.preventDefault(), ask(input.value)) },
    input, h("div.ask-form-foot", h("span.muted.small", "Enter sends · Shift Enter for a new line"), send));
  const grow = () => {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 160)}px`;
  };
  input.addEventListener("input", grow);
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.isComposing) {
      e.preventDefault();
      ask(input.value);
    }
  });

  root.append(pageHead("Ask (Genie)", "Plain-language questions over the offer, campaign and results tables.", [newChat, genieLink]),
    h("div.ask-layout", thread, form));

  api("GET", "/api/genie/space").then((s) => {
    if (!s?.url || ctx.stale()) return;
    spaceUrl = s.url;
    genieLink.href = s.url;
    genieLink.hidden = false;
    paint();
  }).catch(() => {});

  function paint() {
    newChat.hidden = !chat.turns.length;
    clear(thread, chat.turns.length ? chat.turns.map((t) => turnEl(t, spaceUrl))
      : h("li.ask-empty",
        h("h2", "What do you want to know?"),
        h("div.ask-suggest", { role: "group", "aria-label": "Suggested questions" },
          SUGGESTED.map((q) => h("button.ask-chip", { type: "button", onclick: () => ask(q) }, q)))));
  }

  async function ask(text) {
    const question = String(text ?? "").trim();
    if (!question || send.disabled) return;
    const turn = { question, status: "running", progress: "Sending to Genie", answer: null, error: null };
    chat.turns.push(turn);
    input.value = "";
    grow();
    send.disabled = true;
    paint();
    thread.lastElementChild?.scrollIntoView({ block: "nearest" });
    try {
      const body = chat.conversationId ? { question, conversation_id: chat.conversationId } : { question };
      turn.answer = await tracked({ kind: "genie_ask", briefId: null, label: question.slice(0, 40) }, "POST", "/api/genie/ask", body, (p) => {
        turn.progress = p;
        if (!ctx.stale()) paint();
      });
      chat.conversationId = turn.answer?.conversation_id ?? chat.conversationId;
      turn.status = "done";
    } catch (e) {
      turn.status = "error";
      turn.error = String(e.message || e);
    }
    send.disabled = false;
    if (ctx.stale()) return;
    paint();
    thread.lastElementChild?.scrollIntoView({ block: "nearest" });
    input.focus();
  }

  paint();
  grow();
  if (prefill) input.focus();
}

function turnEl(t, spaceUrl) {
  return h("li.ask-turn",
    h("p.ask-q", t.question),
    h("div.ask-a",
      h("span.ask-who", { "aria-hidden": "true" }, "G"),
      h("div.ask-a-body",
        t.status === "running" ? h("p.busy-line", spin(), t.progress || "Thinking")
          : t.status === "error" ? h("p.field-error", `Genie could not answer: ${t.error}`)
            : answerEl(t.answer, spaceUrl))));
}

function answerEl(a, spaceUrl) {
  const cols = (a?.columns ?? []).map((c) => (typeof c === "string" ? c : c.name));
  const rows = (a?.rows ?? []).map((r) => (Array.isArray(r) ? r : cols.map((c) => r[c])));
  // A column is right-aligned when every value in it is a number or a percentage.
  const numeric = cols.map((_, i) => rows.length > 0 && rows.every((r) => r[i] === null || r[i] === undefined || /^-?[\d,.]+%?$/.test(String(r[i]))));
  const copy = (e) => {
    e.preventDefault();
    navigator.clipboard?.writeText(a.sql).then(() => toast("SQL copied"), () => toast("Could not copy the SQL", "error"));
  };
  return [
    a?.answer_text ? h("p.ask-text", a.answer_text) : null,
    cols.length ? h("details.ask-block", { open: true },
      h("summary", h("span", "Result"), h("span.muted.mono", `${rows.length} ${rows.length === 1 ? "row" : "rows"}`)),
      h("div.ask-table", h("table.table",
        h("thead", h("tr", cols.map((c, i) => h("th", { class: numeric[i] ? "num" : "" }, c)))),
        h("tbody", rows.slice(0, MAX_ROWS).map((r) => h("tr", r.map((v, i) => h("td", { class: numeric[i] ? "num" : "" }, v === null || v === undefined ? "" : String(v)))))))),
      rows.length > MAX_ROWS ? h("p.muted.small.ask-more", `Showing ${MAX_ROWS} of ${rows.length} rows.`) : null) : null,
    a?.sql ? h("details.ask-block",
      h("summary", h("span", "SQL"), h("button.btn.ghost.small", { type: "button", onclick: copy }, "Copy")),
      h("pre.mono", a.sql)) : null,
    spaceUrl ? h("a.ask-open.small", { href: spaceUrl, target: "_blank", rel: "noopener" }, "Open in Genie ↗") : null,
  ];
}
