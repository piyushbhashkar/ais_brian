// Platform: every Databricks component the studio runs on, its live state and a link into the workspace (GET /api/platform).
import { api } from "../api.js";
import { clear, h } from "../dom.js";
import { ago, count, fullTime } from "../format.js";
import { pageHead, errorState, spin } from "./common.js";

const STATUS = { ok: "Healthy", running: "Running", warn: "Needs attention", error: "Failing", off: "Not in use" };

const dot = (status) => h(`span.plat-dot.${status}`, { role: "img", "aria-label": STATUS[status] ?? status, title: STATUS[status] ?? status });

const when = (label, at) => (at ? h("span.plat-when", { title: fullTime(at) }, label ? `${label} ${ago(at)}` : ago(at)) : null);

const open = (url, label = "Open in workspace") =>
  url ? h("a.plat-open", { href: url, target: "_blank", rel: "noopener" }, label, h("span", { "aria-hidden": "true" }, " ↗")) : null;

function item(i) {
  return h("li.plat-item",
    i.status ? dot(i.status) : h("span.plat-dot.none", { "aria-hidden": "true" }),
    h("span.plat-item-name.mono", i.name),
    h("span.plat-item-detail", i.detail),
    i.tags?.length ? h("span.plat-tags", i.tags.map((t) => h("span.plat-tag.mono", t))) : null,
    when("", i.at),
    i.url ? h("a.plat-item-link", { href: i.url, target: "_blank", rel: "noopener", "aria-label": `Open ${i.name} in workspace` }, "↗") : null);
}

function card(c) {
  return h(`section.plat-card.card`, { "data-key": c.key, "data-status": c.status, "aria-label": `${c.kind}: ${STATUS[c.status] ?? c.status}` },
    h("div.plat-head",
      dot(c.status),
      h("div.plat-title",
        h("div.plat-kind", c.kind),
        h("h2.plat-name", c.name),
        h("p.plat-state", c.state)),
      h("div.plat-meta", when(c.at_label, c.at), open(c.url))),
    c.error ? h("p.plat-error.mono", { role: "alert" }, c.error) : null,
    c.items?.length ? h("ul.plat-items", c.items.map(item)) : null);
}

function summary(components) {
  const n = (s) => components.filter((c) => c.status === s).length;
  const parts = [`${n("ok")} of ${count(components.length, "component")} healthy`];
  if (n("running")) parts.push(`${n("running")} running`);
  if (n("warn")) parts.push(`${n("warn")} ${n("warn") === 1 ? "needs" : "need"} attention`);
  if (n("error")) parts.push(`${n("error")} failing`);
  if (n("off")) parts.push(`${n("off")} not in use`);
  return parts.join(", ");
}

export async function renderPlatform(root, ctx, { refresh = false } = {}) {
  const status = h("span.muted.small", { role: "status" });
  const refreshBtn = h("button.btn.secondary.small", { type: "button", onclick: () => (clear(root), renderPlatform(root, ctx, { refresh: true })) }, "Refresh");
  const body = h("div.plat-list", h("p.muted", spin(), " Reading the workspace"));
  root.append(pageHead("Platform", "Each Databricks component the studio runs on, read live from the workspace.", [status, refreshBtn]), body);
  let data;
  try {
    data = await api("GET", `/api/platform${refresh ? "?refresh=true" : ""}`);
  } catch (e) {
    if (!ctx.stale()) clear(body, errorState("Couldn't read the platform", e, "The platform service", { retry: () => (clear(root), renderPlatform(root, ctx, { refresh: true })) }));
    return;
  }
  if (ctx.stale()) return;
  status.textContent = `${summary(data.components)} · checked ${ago(data.checked_at)}`;
  status.title = fullTime(data.checked_at);
  clear(body, data.components.map(card));
}
