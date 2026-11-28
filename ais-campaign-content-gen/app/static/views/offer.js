import { api } from "../api.js";
import { clear, h, toast } from "../dom.js";
import { store, putBrief, tracked } from "../store.js";
import { pageHead, empty, spin, errorState, rovingIndex, segmented } from "./common.js";
import { offerDataFigure, campaignName, segmentText } from "../format.js";

export async function renderOffer(root, ctx) {
  if (ctx.brief) return renderChosen(root, ctx);
  return ctx.source === "nbo" ? renderNbo(root, ctx) : renderDescribe(root, ctx);
}

// The Offers nav page: every ranked NBO offer in one searchable table; each row drafts a campaign.
export function renderOffersPage(root, ctx) {
  const state = { query: "", type: "all", drafting: null, failure: null };
  const search = h("input.offers-search", { type: "search", placeholder: "Search offers, ids or segments", "aria-label": "Search offers", autocomplete: "off",
    oninput: (e) => ((state.query = e.target.value), draw()) });
  const filters = h("div.offers-filters");
  const count = h("span.muted.small.offers-count", { role: "status" });
  const body = h("tbody");
  const table = h("div.table-wrap.offers-wrap", h("table.table.offers-table",
    h("colgroup", h("col"), h("col", { style: { width: "92px" } }), h("col", { style: { width: "104px" } }), h("col", { style: { width: "136px" } }),
      h("col", { style: { width: "22%" } }), h("col", { style: { width: "132px" } }), h("col", { style: { width: "144px" } })),
    h("thead", h("tr", h("th", { scope: "col" }, "Offer"), h("th", { scope: "col" }, "Type"), h("th.num", { scope: "col" }, "Price"), h("th", { scope: "col" }, "Data"),
      h("th", { scope: "col" }, "Top segment"), h("th.num", { scope: "col" }, "Ranked customers"), h("th", { scope: "col" }, h("span.sr-only", "Action")))),
    body));
  root.append(pageHead("Offers", "Ranked by the next-best-offer engine this month.", h("a.btn.primary", { href: "#/new" }, "New campaign")),
    h("div.offers", h("div.offers-bar", search, filters, count), table));

  const matches = (o) => {
    const q = state.query.trim().toLowerCase();
    return (state.type === "all" || o.product_type === state.type)
      && (!q || [o.offering_name, o.offering_id, o.description, ...(o.top_segments ?? [])].some((v) => String(v ?? "").toLowerCase().includes(q)));
  };

  function row(o, max) {
    const data = offerDataFigure(o);
    const busy = state.drafting?.id === o.offering_id;
    const failed = state.failure?.id === o.offering_id;
    return h("tr", { "data-id": o.offering_id, class: busy ? "busy" : "" },
      h("td", h("div.offers-name", { title: o.offering_name }, o.offering_name), h("div.offers-sub", h("span.mono", o.offering_id), failed ? h("span.field-error", state.failure.error) : null)),
      h("td", h("span.tag", o.product_type)),
      h("td.num", h("span.mono", o.list_price), h("span.offers-unit", ` ${o.currency}/mo`)),
      h("td", data ? h("span.mono", { title: data.label }, data.value) : h("span.muted", "None")),
      h("td", h("div.seg-cell", { title: (o.top_segments ?? []).map(segmentText).join("\n") }, segmentText(o.top_segments?.[0]) || "None",
        o.top_segments?.length > 1 ? h("span.muted", ` +${o.top_segments.length - 1}`) : null)),
      h("td.num", h("div.offers-reach", h("span.mono", o.ranked_customers.toLocaleString("en-US")),
        h("span.offers-bar-track", { "aria-hidden": "true" }, h("span.offers-bar-fill", { style: { width: `${Math.max(4, Math.round((o.ranked_customers / max) * 100))}%` } })))),
      h("td.row-actions.offers-action", busy
        ? h("span.offers-progress", { role: "status" }, spin(), state.drafting.progress)
        : h("button.btn.secondary.small", { type: "button", disabled: !!state.drafting, onclick: () => draft(o) }, "Draft campaign")));
  }

  function drawFilters() {
    const all = store.offers ?? [];
    const types = [...new Set(all.map((o) => o.product_type))].sort();
    const label = (t) => `${t[0].toUpperCase()}${t.slice(1)}`;
    clear(filters, segmented("Product type", [["all", ["All", h("span.seg-count", all.length)]], ...types.map((t) => [t, [label(t), h("span.seg-count", all.filter((o) => o.product_type === t).length)]])],
      state.type, (v) => ((state.type = v), draw()), { small: true }));
  }

  function draw() {
    if (store.offersError) {
      clear(count);
      clear(body, h("tr", h("td", { colspan: 7 }, errorState("Couldn't load this month's NBO offers", store.offersError, "The offer table", { retry: load }))));
      return;
    }
    if (!store.offers) {
      clear(body, [0, 1, 2, 3, 4, 5].map(() => h("tr.skeleton-row", { "aria-hidden": "true" }, [0, 1, 2, 3, 4, 5, 6].map((i) => h("td", i < 6 ? h("span.skeleton-line", { class: i === 0 ? "wide" : "" }) : null)))));
      return;
    }
    const shown = store.offers.filter(matches);
    count.textContent = `${shown.length} of ${store.offers.length}`;
    if (!store.offers.length) {
      clear(body, h("tr", h("td.offers-none", { colspan: 7 }, h("b", "No ranked offers this month"), h("span.muted", " The NBO engine has not ranked any offers yet."))));
      return;
    }
    const max = Math.max(...store.offers.map((o) => o.ranked_customers));
    clear(body, shown.length ? shown.map((o) => row(o, max))
      : h("tr", h("td.offers-none", { colspan: 7 }, h("span.muted", "No offers match. "), h("button.btn.ghost.small", { type: "button", onclick: () => {
        state.query = "";
        state.type = "all";
        search.value = "";
        drawFilters();
        draw();
      } }, "Clear filters"))));
  }

  async function draft(o) {
    if (state.drafting) return;
    state.drafting = { id: o.offering_id, progress: "Queued" };
    state.failure = null;
    draw();
    try {
      const brief = await draftFromOffer(o, (p) => {
        state.drafting.progress = p;
        if (!ctx.stale()) draw();
      });
      state.drafting = null;
      if (ctx.stale()) toast("Brief drafted", "info", { href: `#/c/${encodeURIComponent(brief.brief_id)}/facts`, label: "Check facts" });
      else ctx.go("facts", brief.brief_id);
    } catch (e) {
      state.failure = { id: o.offering_id, error: `Could not draft: ${e.message}` };
      state.drafting = null;
      if (!ctx.stale()) draw();
    }
  }

  async function load() {
    store.offersError = null;
    draw();
    try {
      store.offers = await api("GET", "/api/nbo/offers?limit=50");
    } catch (e) {
      store.offersError = e;
    }
    if (ctx.stale()) return;
    drawFilters();
    draw();
  }

  drawFilters();
  if (store.offers) draw();
  else load();
}

// Drafts a brief from one ranked offer; onProgress receives the run's progress, capitalised.
async function draftFromOffer(o, onProgress) {
  const brief = await tracked({ kind: "draft_brief", briefId: null, model: "databricks-claude-opus-5-5", label: o.offering_name },
    "POST", "/api/nbo/draft-brief", { offering_id: o.offering_id },
    (p) => onProgress(p ? p[0].toUpperCase() + p.slice(1) : ""));
  putBrief(brief);
  return brief;
}

function renderDescribe(root, ctx) {
  root.append(pageHead("Describe a campaign", "Describe one offer in your own words, in Thai or English. To create many campaigns at once, import the offer catalog on Campaigns.",
    h("a.btn.secondary", { href: "#/new/nbo" }, "Use a ranked NBO offer instead")),
  describeCard(ctx));
  ctx.action({ hint: `Press ${/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl "}↵ in the box to draft. About 20 seconds.` });
  root.querySelector(".describe-input")?.focus();
}

function renderNbo(root, ctx) {
  const page = {
    title: "Use a ranked NBO offer",
    desc: "Pick an offer the next-best-offer engine ranked in the workspace tables this month. Drafting proposes facts with a model; check every one on the Facts step.",
    extra: h("a.btn.secondary", { href: "#/new" }, "Describe a campaign instead"),
  };
  let selected = null;
  let drafting = null;
  let failure = null;
  const grid = h("div.offer-grid", { role: "radiogroup", "aria-label": "NBO offers" });
  root.append(pageHead(page.title, page.desc, page.extra), grid);

  function choose(o, focus = false) {
    if (drafting) return;
    selected = o;
    failure = null;
    draw();
    updateAction();
    if (focus) grid.querySelector(`[data-id="${CSS.escape(o.offering_id)}"]`)?.focus();
  }

  function tile(o, i) {
    const isSel = selected?.offering_id === o.offering_id;
    const busy = drafting?.id === o.offering_id;
    const data = offerDataFigure(o);
    // Roving tabindex: the selected tile, or the first one, is the single tab stop; arrows move between tiles.
    const stop = selected ? isSel : i === 0;
    return h("button.card.offer-tile", {
      type: "button", role: "radio", "aria-checked": String(isSel), class: isSel ? "selected" : "", "data-id": o.offering_id,
      tabindex: stop ? "0" : "-1",
      disabled: !!drafting && !busy,
      onclick: () => choose(o, true),
      onkeydown: (e) => {
        const j = rovingIndex(e, i, store.offers.length);
        if (j !== null) choose(store.offers[j], true);
      },
    },
    h("span.offer-top", h("span.tag", o.product_type), h("span.radio", { "aria-hidden": "true" })),
    h("span.offer-name", o.offering_name),
    h("span.offer-figures", data ? h("span", h("b.mono", data.value), h("small", data.label)) : null,
      h("span", h("b.mono", `${o.list_price}`), h("small", `${o.currency}/month`)),
      h("span", h("b.mono", o.ranked_customers.toLocaleString("en-US")), h("small", "ranked customers"))),
    data ? null : h("span.offer-desc", o.description),
    h("span.offer-segs", o.top_segments.slice(0, 2).map((s) => h("span.seg-chip", segmentText(s)))),
    busy ? h("span.offer-progress", { role: "status" }, spin(), drafting.progress) : null,
    failure?.id === o.offering_id ? h("span.field-error", failure.error) : null);
  }

  function draw() {
    if (store.offersError) {
      clear(grid, errorState("Couldn't load this month's NBO offers", store.offersError, "The offer table", { retry: load }));
      return;
    }
    if (!store.offers) {
      clear(grid, [0, 1, 2, 3].map(() => h("div.card.offer-tile.skeleton", { "aria-hidden": "true" })));
      return;
    }
    if (!store.offers.length) {
      clear(grid, empty("No ranked offers this month", "The NBO engine has not ranked any offers yet.", h("a.btn.primary", { href: "#/" }, "Back to campaigns")));
      return;
    }
    clear(grid, store.offers.map((o, i) => tile(o, i)));
  }

  function updateAction() {
    ctx.action({
      hint: drafting ? `Drafting a brief from ${drafting.name}. About 20 seconds.`
        : store.offersError ? "Offers failed to load."
          : selected ? "Creates a campaign and drafts its facts with a model. About 20 seconds." : "Select an offer to continue.",
      label: "Draft campaign from offer",
      disabled: !selected,
      busy: !!drafting,
      onClick: draft,
    });
  }

  async function draft() {
    if (!selected || drafting) return;
    drafting = { id: selected.offering_id, name: selected.offering_name, progress: "Queued" };
    draw();
    updateAction();
    try {
      const brief = await draftFromOffer(selected, (p) => {
        drafting.progress = p;
        if (!ctx.stale()) draw();
      });
      drafting = null;
      if (ctx.stale()) toast("Brief drafted", "info", { href: `#/c/${encodeURIComponent(brief.brief_id)}/facts`, label: "Check facts" });
      else ctx.go("facts", brief.brief_id);
    } catch (e) {
      failure = { id: drafting.id, error: `Could not draft the brief: ${e.message}` };
      drafting = null;
      if (ctx.stale()) return;
      draw();
      updateAction();
    }
  }

  async function load() {
    store.offersError = null;
    draw();
    try {
      store.offers = await api("GET", "/api/nbo/offers?limit=50");
    } catch (e) {
      store.offersError = e;
    }
    if (!ctx.stale()) {
      draw();
      updateAction();
    }
  }

  // The command palette's "Draft from <offer>" lands here and starts the draft on that tile.
  function autoDraft() {
    const id = store.autoDraft;
    store.autoDraft = null;
    const o = id && store.offers?.find((x) => x.offering_id === id);
    if (!o) return;
    selected = o;
    draw();
    draft();
  }

  updateAction();
  if (store.offers) {
    draw();
    autoDraft();
  } else load().then(() => !ctx.stale() && autoDraft());
}

const DESCRIBE_EXAMPLE = "Segment: postpaid customers on THB 299 4G plans\nUpgrade to 5G 399 THB/month (excl. VAT): 20GB at 5G max speed, then unlimited 1Mbps, 100 mins all networks\nFreebie: 3GB high-speed data for 30 days, starts next billing cycle\nUSSD *788*1061#  Offer ends 9 Jan 2027  Channels: SMS, MMS, PNS";

function describeCard(ctx) {
  const area = h("textarea.describe-input", {
    rows: 6, "aria-label": "Campaign description",
    placeholder: `Paste a brief, a comm-plan row or an email, in Thai or English. Free text or key: value lines both work.\n\nExample:\n${DESCRIBE_EXAMPLE}`,
  });
  const status = h("span.describe-status", { role: "status" });
  const btn = h("button.btn.primary", { type: "button" }, "Draft from description");
  area.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      e.stopPropagation();
      btn.click();
    }
  });
  btn.onclick = async () => {
    const text = area.value.trim();
    if (!text) {
      status.textContent = "Describe the campaign first.";
      area.focus();
      return;
    }
    btn.disabled = true;
    area.disabled = true;
    status.textContent = "Queued";
    try {
      const brief = await tracked({ kind: "draft_brief", briefId: null, model: "databricks-claude-opus-5-5", label: "Campaign description" },
        "POST", "/api/briefs/draft-from-text", { text },
        (p) => { status.textContent = p ? p[0].toUpperCase() + p.slice(1) : ""; });
      putBrief(brief);
      if (ctx.stale()) toast("Brief drafted", "info", { href: `#/c/${encodeURIComponent(brief.brief_id)}/facts`, label: "Check facts" });
      else ctx.go("facts", brief.brief_id);
    } catch (e) {
      status.textContent = `Could not draft the brief: ${e.message}`;
      btn.disabled = false;
      area.disabled = false;
    }
  };
  return h("section.card.describe-card",
    h("h2", "Describe the campaign"),
    h("p.muted", "Any offer, any format. The draft keeps only facts you wrote; anything missing is flagged on the Facts step before you can compose."),
    area, h("div.describe-actions", btn, status));
}

function renderChosen(root, ctx) {
  const b = ctx.brief;
  const o = b.offer;
  root.append(pageHead("Offer", "This campaign was created from the offer below. To launch a different offer, start a new campaign."),
    h("section.card.kv",
      kv("Campaign", campaignName(b)),
      kv("Offer id", h("span.mono", { title: `Plan code ${o.plan_code}` }, o.offer_id)),
      kv("Plan", `${o.plan_name_en} · ${o.product_line}`),
      kv("Price", h("span.mono", o.current_price_thb !== null ? `${o.current_price_thb} → ${o.target_price_thb} THB` : `${o.target_price_thb} THB`)),
      kv("Segment", segmentText(b.segment_name)),
      kv("Description", b.segment_description)),
    h("p.muted.small", h("a", { href: "#/" }, "Start a new campaign from another offer")));
  ctx.action({ hint: "Next, check every number the copy may use.", label: "Continue to facts", onClick: () => ctx.go("facts") });
}

const kv = (k, v) => h("div.kv-row", h("span.kv-k", k), h("span.kv-v", v));
