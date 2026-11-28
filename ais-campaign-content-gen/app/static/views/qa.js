// Brand QA: reads the text printed on a creative and checks every number and date against one campaign's offer.
// Left pane picks the campaign and the file; the right pane is the results table.
import { clear, h } from "../dom.js";
import { store, tracked, MODELS } from "../store.js";
import { campaignName, segmentShort, lifecycleOf, count as plural } from "../format.js";
import { pageHead, issueList, errorsIn, warningsIn, spin, empty, errorState } from "./common.js";

export function renderQa(root) {
  const briefs = [...store.briefs.values()];
  if (!briefs.length) {
    root.append(pageHead("Brand QA", "Checks on-image text against a campaign's offer."),
      empty("No campaign to check against", "Create a campaign first.", h("a.btn.primary", { href: "#/new" }, "New campaign")));
    return;
  }
  let chosen = briefs.find((b) => lifecycleOf(b) === "in_review")?.brief_id ?? briefs[0].brief_id;
  let picked = null;
  const results = h("div.qa-results", { "aria-live": "polite" });
  const fileErr = h("p.field-error");
  const checkBtn = h("button.btn.primary", { type: "button", disabled: true, onclick: () => {
    if (!picked) return file.focus();
    const f = new FormData();
    f.append("brief_id", chosen);
    f.append("file", picked);
    run(`Checking ${picked.name}`, "/api/qa/creative", f);
  } }, "Check file");
  const sampleBtn = h("button.btn.secondary", { type: "button", onclick: () => run("Checking the sample creatives", "/api/qa/samples", { brief_id: chosen }) }, "Check sample creatives");
  const select = h("select", { id: "qa-brief", onchange: (e) => (chosen = e.target.value) },
    briefs.map((b) => h("option", { value: b.brief_id, selected: b.brief_id === chosen }, `${campaignName(b)} · ${segmentShort(b)}`)));

  // A drop zone instead of the browser's file button; the real input stays inside it for keyboard and screen readers.
  const dropText = h("span.drop-text", "Drop a PNG or JPEG, or ", h("u", "browse"));
  const file = h("input.sr-only", { type: "file", accept: "image/png,image/jpeg", id: "qa-file", onchange: () => pick(file.files[0]) });
  const drop = h("label.drop.qa-drop", { for: "qa-file" }, file, dropText);
  function pick(f) {
    if (!f) return;
    if (!/^image\/(png|jpeg)$/.test(f.type)) {
      fileErr.textContent = `${f.name} is not a PNG or JPEG.`;
      return;
    }
    picked = f;
    fileErr.textContent = "";
    clear(dropText, h("b", f.name), h("span.muted", ` · ${Math.round(f.size / 1024)} KB · `), h("u", "choose another"));
    drop.classList.add("has-file");
    checkBtn.disabled = false;
  }
  drop.addEventListener("dragover", (e) => (e.preventDefault(), drop.classList.add("over")));
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    pick(e.dataTransfer.files[0]);
  });

  const busy = (on) => [checkBtn, sampleBtn, select].forEach((b) => (b.disabled = on || (b === checkBtn && !picked)));

  async function run(label, path, body) {
    busy(true);
    clear(results, resultsHead(h("span.busy-line", spin(), label)), h("div.table-wrap.qa-wait", h("div.qa-wait-rows", [0, 1, 2].map(() => h("span.skeleton-line.wide")))));
    try {
      const out = await tracked({ kind: path.endsWith("samples") ? "qa_samples" : "qa_creative", briefId: chosen, model: MODELS.vision, label }, "POST", path, body,
        (p) => results.querySelector(".busy-line") && clear(results.querySelector(".busy-line"), spin(), p));
      const findings = Array.isArray(out) ? out : [out];
      const bad = findings.filter((f) => errorsIn(f.report.issues).length).length;
      const notes = findings.reduce((n, f) => n + warningsIn(f.report.issues).length, 0);
      clear(results,
        resultsHead(h("p.qa-total", h("b.mono", String(findings.length)), Array.isArray(out) ? ` ${store.briefs.get(chosen)?.offer.product_line ?? ""} ${findings.length === 1 ? "sample" : "samples"} checked · ` : " checked · ", h("b.mono", { class: bad ? "bad" : "" }, String(bad)), " with errors · ",
          h("b.mono", String(notes)), notes === 1 ? " note" : " notes")),
        h("div.table-wrap", h("table.table.qa-table",
          h("colgroup", h("col", { style: { width: "168px" } }), h("col", { style: { width: "34%" } }), h("col")),
          h("thead", h("tr", ["Result", "File", "Issues"].map((t) => h("th", { scope: "col" }, t)))),
          h("tbody", findings.map((f) => {
            const errs = errorsIn(f.report.issues).length, warns = warningsIn(f.report.issues).length;
            const text = [errs ? plural(errs, "error") : "Matches offer", warns ? plural(warns, "note") : null].filter(Boolean).join(" · ");
            return h("tr",
              h("td", h("span.status", { class: errs ? "error" : warns ? "draft" : "generated" }, h("span.status-dot", { "aria-hidden": "true" }), text)),
              h("td.small", h("span.mono.qa-file", { title: f.file_name }, f.file_name), f.language ? h("span.tag.qa-lang", f.language) : null,
                h("details.qa-read", h("summary", "Text read"), h("pre", { lang: f.language === "th" ? "th" : undefined }, f.extracted_text))),
              h("td", issueList(f.report.issues) ?? h("span.muted", "None")));
          })))));
    } catch (e) {
      clear(results, errorState("Brand QA stopped", e, "The check", { unaffected: "No creative or plan was changed." }));
    }
    busy(false);
  }

  const resultsHead = (left) => h("div.qa-results-head", left);
  clear(results, h("div.qa-idle",
    h("h2", "No results yet"),
    h("p.muted", "Check a file or the sample creatives."),
    h("div.qa-idle-rows", { "aria-hidden": "true" }, [0, 1, 2, 3].map(() => h("span")))));

  root.append(
    pageHead("Brand QA", "Checks every number and date printed on a creative against the campaign's offer."),
    h("div.qa-layout",
      h("aside.qa-side",
        h("section.set-card.qa-form", { "aria-label": "Creative to check" },
          h("label.pfield", { for: "qa-brief" }, h("span", "Check against"), select),
          h("div.pfield", h("span", "Creative"), drop, fileErr),
          checkBtn),
        h("section.set-card.qa-sample", { "aria-label": "Sample creatives" },
          h("div", h("h2", "Sample creatives"), h("p.muted.small", "Recorded agency creatives.")),
          sampleBtn)),
      results));
}
