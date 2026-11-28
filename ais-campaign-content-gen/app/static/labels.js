// Human names for the ids the backend uses (concepts, templates, themes, audiences, run kinds).
// Unknown ids fall back to "snake_case" -> "Snake case" so a new backend value never shows raw.

export const CONCEPTS = {
  neon_gift_box: "Neon gift box",
  cloud_lounger: "Girl on clouds",
  studio_reach: "Reach to camera",
  urban_fisheye_dancer: "Urban fisheye dancer",
  bts_commuter_series: "BTS commuter",
  pastel_glam_rollers: "Pastel glam with rollers",
  lush_set_selfie: "Lush set selfie",
  bluesky_bubbles_selfie: "Blue-sky bubbles selfie",
  final_day_magnifier: "Final-day magnifier",
  balloon_release: "Balloon release",
  scooter_rider_giant_phone: "Scooter rider with giant phone",
  cyber_cubes: "Cyber cubes",
};

export const TEMPLATES = { hero_stat: "Hero stat", lifestyle: "Lifestyle", gift_card: "Gift card", phone_hero: "Phone hero" };

export const THEMES = { sky: "Sky", urban: "Urban", lush: "Lush", neon: "Neon", cyber: "Cyber", pastel: "Pastel", studio: "Studio" };

export const AUDIENCES = { core: "Core", gamer: "Gamer", streamer: "Streamer", new_joiner: "New joiner" };

export const RUN_KINDS = {
  draft_brief: "Draft brief",
  generate_plan: "Comm plan",
  regenerate_message: "Rewrite",
  background: "Scene",
  qa_creative: "Brand QA",
  qa_samples: "Brand QA",
  genie_ask: "Ask Genie",
};

export function humanize(id) {
  const s = String(id ?? "").replace(/[_-]+/g, " ").trim();
  return s ? s[0].toUpperCase() + s.slice(1) : "";
}

const lookup = (table) => (id) => table[id] ?? humanize(id);
export const conceptLabel = lookup(CONCEPTS);
export const templateLabel = lookup(TEMPLATES);
export const themeLabel = lookup(THEMES);
export const audienceLabel = lookup(AUDIENCES);
export const runKindLabel = lookup(RUN_KINDS);

// "databricks-claude-opus-5-5" -> "claude-opus-5-5"; the full endpoint name goes in a title attribute.
export const shortModel = (m) => (m ? String(m).replace(/^databricks-/, "") : "");

// Campaign lifecycle (docs/CONTRACT_V2.md). Legacy rows still say draft, ready or generated until they are saved again.
export const STATUSES = {
  imported: "Imported",
  needs_facts: "Needs facts",
  ready: "Ready to compose",
  in_review: "In review",
  approved: "Approved",
  exported: "Exported",
};
const LEGACY_STATUS = { draft: "needs_facts", generated: "in_review" };
export const lifecycle = (status) => LEGACY_STATUS[status] ?? (status in STATUSES ? status : "needs_facts");
export const statusLabel = (status) => STATUSES[lifecycle(status)];
// Facts are locked from "ready" on; approval and export both need a reviewer's decision first.
export const factsLocked = (status) => !["imported", "needs_facts"].includes(lifecycle(status));
export const isApproved = (status) => ["approved", "exported"].includes(lifecycle(status));

// Fact ids a channel can require (guardrails channel_mandatory_facts) and the aliases the backend accepts.
export const FACT_LABELS = {
  price: "Price", price_vat: "Price", target_price: "Price",
  data: "Data", data_tiers: "Data",
  ussd: "USSD", action_link: "USSD", cta: "Call to action",
  offer_end_date: "Offer ends", end_date: "Offer ends",
  freebie: "Freebie", key_benefit: "Key benefit", benefit: "Benefit",
  voice: "Voice", activation: "Activation",
};
export const factLabel = (id) => FACT_LABELS[id] ?? humanize(id);

export const GRANULARITY_LABEL = { micro: "Micro", broad: "Broad" };
export const granularityLabel = (g) => GRANULARITY_LABEL[g] ?? humanize(g);
