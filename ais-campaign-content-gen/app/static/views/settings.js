// Settings: the copy guardrails and the image prompt template every compose and scene run reads (stored in Lakebase).
// Each section is a card that saves on its own; its save bar shows only while it has unsaved edits.
import { api } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { pageHead, errorState, errorDetail, spin } from "./common.js";
import { factLabel } from "../labels.js";

const SEVERITIES = [["error", "Error"], ["warning", "Warning"]];
const CHANNELS = ["SMS", "MMS", "PNS"];
const LANGS = [["th", "Thai"], ["en", "English"]];
// The facts a channel is usually asked to state. A saved id outside this list still shows, under its human label.
const FACT_OPTIONS = ["price", "data", "ussd", "offer_end_date"];
const LEAVE = "Leave Settings with unsaved changes? Your edits will be lost.";

export async function renderSettings(root, ctx) {
  const body = h("div.set-layout", h("p.busy-line", spin(), "Loading settings"));
  root.append(pageHead("Settings", "Applies to the next compose, rewrite or scene."), body);
  let guard, prompt, promptError = null;
  try {
    [guard, prompt] = await Promise.all([api("GET", "/api/config/guardrails"),
      api("GET", "/api/config/image-prompt").catch((e) => ((promptError = e), null))]);
  } catch (e) {
    if (!ctx.stale()) clear(body, errorState("Couldn't load settings", e, "The settings service", { retry: () => (clear(root), renderSettings(root, ctx)) }));
    return;
  }
  if (ctx.stale()) return;

  // saved: what the server last accepted. live: what the form shows. A section is dirty when its slice differs.
  const saved = {
    prohibited_terms: guard?.prohibited_terms ?? [],
    sms_length: { th: { min: 50, max: 70 }, en: { min: 100, max: 120 }, ...(guard?.sms_length ?? {}) },
    channel_mandatory_facts: Object.fromEntries(CHANNELS.map((c) => [c, guard?.channel_mandatory_facts?.[c] ?? []])),
    template: typeof prompt === "string" ? prompt : prompt?.template ?? prompt?.prompt ?? "",
  };
  for (const [c, ids] of Object.entries(guard?.channel_mandatory_facts ?? {})) saved.channel_mandatory_facts[c] ??= ids;
  const live = structuredClone(saved);

  const SECTIONS = [
    { id: "terms", key: "prohibited_terms", title: "Prohibited terms", sub: "No message may contain these. Errors block approval.", draw: drawTerms },
    { id: "length", key: "sms_length", title: "SMS length", sub: "Characters per SMS body, per language.", draw: drawLength, check: checkLength },
    { id: "facts", key: "channel_mandatory_facts", title: "Mandatory facts", sub: "Facts each channel's copy must state.", draw: drawFacts },
    { id: "prompt", key: "template", title: "Image prompt", sub: "The house prompt every scene starts from.", draw: drawPrompt, unavailable: promptError },
  ];
  const dirty = (s) => !s.unavailable && JSON.stringify(live[s.key]) !== JSON.stringify(saved[s.key]);
  const anyDirty = () => SECTIONS.some(dirty);

  function drawTerms(s, redraw) {
    const rows = live.prohibited_terms.map((t, i) => h("tr",
      h("td", h("input.set-input", { type: "text", name: `term-${i}`, value: t.term ?? "", placeholder: "Word or phrase", "aria-label": "Term", oninput: (e) => (t.term = e.target.value) })),
      h("td", h("select.set-input", { name: `severity-${i}`, "aria-label": "Severity", onchange: (e) => (t.severity = e.target.value) },
        SEVERITIES.map(([v, l]) => h("option", { value: v, selected: (t.severity ?? "error") === v }, l)))),
      h("td", h("input.set-input", { type: "text", name: `reason-${i}`, value: t.reason ?? "", placeholder: "Why it is not allowed", "aria-label": "Reason", oninput: (e) => (t.reason = e.target.value) })),
      h("td.set-x", h("button.icon-btn.small", { type: "button", "aria-label": `Remove ${t.term || "term"}`, onclick: () => (live.prohibited_terms.splice(i, 1), redraw()) }, "×"))));
    return [
      h("table.set-table",
        h("colgroup", h("col", { style: { width: "34%" } }), h("col", { style: { width: "120px" } }), h("col"), h("col", { style: { width: "44px" } })),
        h("thead", h("tr", h("th", "Term"), h("th", "Severity"), h("th", "Reason"), h("th", h("span.sr-only", "Remove")))),
        h("tbody", rows.length ? rows : h("tr", h("td.muted", { colspan: 4 }, "No prohibited terms.")))),
      h("button.btn.ghost.small.set-add", { type: "button", onclick: () => {
        live.prohibited_terms.push({ term: "", reason: "", severity: "error" });
        redraw();
        s.el.querySelector("tbody tr:last-child input")?.focus();
      } }, "+ Add term"),
    ];
  }

  function drawLength() {
    const num = (lang, bound) => h("input.set-input.set-num", {
      type: "number", min: "1", max: "1000", name: `sms-${lang}-${bound}`, value: String(live.sms_length[lang]?.[bound] ?? ""), "aria-label": `${lang.toUpperCase()} ${bound}`,
      oninput: (e) => (live.sms_length[lang] = { ...live.sms_length[lang], [bound]: Number(e.target.value) }),
    });
    return h("div.set-rows", LANGS.map(([l, name]) => h("div.set-row", h("span.set-row-label", name),
      h("div.set-range", num(l, "min"), h("span.muted", "to"), num(l, "max"), h("span.muted.small", "characters")))));
  }
  function checkLength() {
    const bad = LANGS.find(([l]) => !(live.sms_length[l].min > 0 && live.sms_length[l].max >= live.sms_length[l].min));
    return bad && `${bad[1]} needs a minimum above 0 and a maximum at or above it.`;
  }

  // One checkbox per fact. Unknown ids already saved for the channel stay on the list, so nothing is dropped on save.
  function drawFacts() {
    const ids = [...new Set([...FACT_OPTIONS, ...Object.values(live.channel_mandatory_facts).flat()])];
    return h("table.set-table.set-matrix",
      h("thead", h("tr", h("th", "Channel"), ids.map((id) => h("th", factLabel(id))))),
      h("tbody", Object.keys(live.channel_mandatory_facts).map((c) => h("tr", h("th", { scope: "row" }, c), ids.map((id) => h("td",
        h("input.set-check", { type: "checkbox", name: `facts-${c}`, value: id, "aria-label": `${c} must state ${factLabel(id)}`, checked: live.channel_mandatory_facts[c].includes(id), onchange: (e) => {
          const rest = live.channel_mandatory_facts[c].filter((x) => x !== id);
          live.channel_mandatory_facts[c] = e.target.checked ? [...rest, id] : rest;
        } })))))));
  }

  function drawPrompt(s) {
    if (s.unavailable) return h("p.field-error", errorDetail(s.unavailable, "The image prompt service"));
    return h("textarea.set-input.set-prompt", { name: "image-prompt", rows: 9, "aria-label": "Image prompt template", oninput: (e) => (live.template = e.target.value) }, live.template);
  }

  async function save(s) {
    const problem = s.check?.();
    if (problem) return toast(problem, "error");
    s.saveBtn.disabled = true;
    clear(s.note, spin(), "Saving");
    try {
      if (s.key === "template") {
        await api("PUT", "/api/config/image-prompt", { template: live.template });
      } else {
        // Only this section's edits go out; the other guardrail sections keep what the server last accepted.
        const next = { prohibited_terms: saved.prohibited_terms, sms_length: saved.sms_length, channel_mandatory_facts: saved.channel_mandatory_facts, [s.key]: live[s.key] };
        if (s.key === "prohibited_terms") {
          next.prohibited_terms = live.prohibited_terms.filter((t) => t.term?.trim())
            .map((t) => ({ ...t, term: t.term.trim(), reason: t.reason?.trim() ?? "", severity: t.severity ?? "error" }));
        }
        await api("PUT", "/api/config/guardrails", next);
        live[s.key] = structuredClone(next[s.key]);
      }
      saved[s.key] = structuredClone(live[s.key]);
      toast(`${s.title} saved`);
      s.redraw();
    } catch (e) {
      toast(`${s.title} not saved: ${e.message}`, "error");
    }
    s.saveBtn.disabled = false;
    paint();
  }

  function paint() {
    for (const s of SECTIONS) {
      const d = dirty(s);
      s.bar.hidden = !d;
      s.el.classList.toggle("dirty", d);
      s.link.classList.toggle("dirty", d);
      if (d && !s.saveBtn.disabled) clear(s.note, "Unsaved changes");
    }
  }

  const nav = h("nav.set-nav", { "aria-label": "Settings sections" });
  let pinnedUntil = 0;
  const mark = (cur) => SECTIONS.forEach((s) => (s === cur ? s.link.setAttribute("aria-current", "location") : s.link.removeAttribute("aria-current")));
  const cards = h("div.set-cards");
  for (const s of SECTIONS) {
    s.content = h("div.set-card-body");
    s.note = h("span.set-note", { role: "status" });
    s.saveBtn = h("button.btn.primary.small", { type: "button", onclick: () => save(s) }, "Save");
    s.bar = h("footer.set-card-foot", { hidden: true }, s.note, h("div.set-card-actions",
      h("button.btn.secondary.small", { type: "button", onclick: () => ((live[s.key] = structuredClone(saved[s.key])), s.redraw(), paint()) }, "Discard"), s.saveBtn));
    s.el = h("section.set-card", { id: `set-${s.id}`, "aria-labelledby": `set-${s.id}-title` },
      h("header.set-card-head", h("h2", { id: `set-${s.id}-title` }, s.title), h("p", s.sub)), s.content, s.bar);
    s.redraw = () => clear(s.content, s.draw(s, s.redraw));
    s.redraw();
    s.link = h("button.set-link", { type: "button", onclick: () => {
      pinnedUntil = Date.now() + 800;
      mark(s);
      s.el.scrollIntoView({ behavior: "smooth", block: "start" });
      s.el.querySelector("input, select, textarea")?.focus({ preventScroll: true });
    } }, s.title);
    nav.append(s.link);
    cards.append(s.el);
  }
  clear(body, nav, cards);
  body.addEventListener("input", paint);
  body.addEventListener("change", paint);
  body.addEventListener("click", () => queueMicrotask(paint));
  paint();

  // The nav link for the section in view is marked current. A clicked link stays current while the page scrolls to it,
  // since the last card can never reach the top of the viewport.
  const spy = new IntersectionObserver((entries) => {
    const top = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
    if (top && Date.now() > pinnedUntil) mark(SECTIONS.find((s) => s.el === top.target));
  }, { rootMargin: "-120px 0px -55% 0px" });
  SECTIONS.forEach((s) => spy.observe(s.el));

  // Unsaved edits. In-app links are caught on click, before the hash changes, and confirmed in a dialog.
  // Keyboard shortcuts and the command palette set location.hash; the Navigation API's navigate event can cancel those.
  // A hashchange listener cannot: the app's render listener runs first and its cleanup removes ours.
  // beforeunload covers a reload or closing the tab.
  let leaving = false;
  const onClick = (e) => {
    const a = e.target.closest?.('a[href^="#/"]');
    if (!a || leaving || !anyDirty() || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    if (a.getAttribute("href") === location.hash) return;
    e.preventDefault();
    e.stopPropagation();
    confirmLeave(a.getAttribute("href"));
  };
  function confirmLeave(href) {
    const opener = document.activeElement;
    const stay = h("button.btn.secondary", { type: "button", onclick: () => close() }, "Keep editing");
    const go = h("button.btn.primary", { type: "button", onclick: () => {
      leaving = true;
      close(false);
      location.hash = href;
    } }, "Discard changes");
    const dialog = h("div.palette.sheet.set-leave", { role: "alertdialog", "aria-modal": "true", "aria-labelledby": "set-leave-title" },
      h("div.set-leave-body", h("h2", { id: "set-leave-title" }, "Discard unsaved changes?"),
        h("p.muted", `${SECTIONS.filter(dirty).map((s) => s.title).join(", ")} ${SECTIONS.filter(dirty).length === 1 ? "has" : "have"} edits that are not saved.`)),
      h("footer.set-leave-foot", stay, go));
    const back = h("div.palette-back.sheet-back", { onmousedown: (e) => e.target === back && close() }, dialog);
    const onKey = (e) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      close();
    };
    function close(refocus = true) {
      back.remove();
      document.removeEventListener("keydown", onKey, true);
      if (refocus) opener?.focus?.();
    }
    document.body.append(back);
    document.addEventListener("keydown", onKey, true);
    ctx.onCleanup(() => close(false));
    stay.focus();
  }
  const onNavigate = (e) => {
    if (leaving || !anyDirty() || !e.cancelable || !e.hashChange) return;
    if (confirm(LEAVE)) leaving = true;
    else e.preventDefault();
  };
  const onUnload = (e) => {
    if (!anyDirty()) return;
    e.preventDefault();
    e.returnValue = "";
  };
  document.addEventListener("click", onClick, true);
  window.navigation?.addEventListener("navigate", onNavigate);
  window.addEventListener("beforeunload", onUnload);
  ctx.onCleanup(() => {
    spy.disconnect();
    document.removeEventListener("click", onClick, true);
    window.navigation?.removeEventListener("navigate", onNavigate);
    window.removeEventListener("beforeunload", onUnload);
  });
}
