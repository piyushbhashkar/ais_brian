const TH_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."];
const EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function parts(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  return m ? m.slice(1).map(Number) : null;
}

export const enDate = (iso) => {
  const p = parts(iso);
  return p ? `${p[2]} ${EN_MONTHS[p[1] - 1]} ${p[0]}` : "";
};

export const thDate = (iso) => {
  const p = parts(iso);
  return p ? `${p[2]} ${TH_MONTHS[p[1] - 1]} ${p[0] + 543}` : "";
};

// Today in the user's time zone as YYYY-MM-DD, comparable with the brief's ISO dates.
export function todayIso(now = new Date()) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

export const bothDates = (iso) => (parts(iso) ? `${enDate(iso)} / ${thDate(iso)}` : "No date set");

// "D0" -> 0, "D1" -> 1, "D1+5" -> 6: days after launch, used to space stages on the journey path.
export function offsetDays(offset) {
  const m = /^D(\d+)(?:\+(\d+))?$/.exec(offset || "");
  return m ? Number(m[1]) + Number(m[2] || 0) : 0;
}

export const thb = (n) => (n === null || n === undefined || n === "" ? "" : `${Number(n).toLocaleString("en-US")} THB`);

export const count = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export function ago(iso) {
  if (!iso) return "never";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  const d = Math.round(s / 86400);
  return d < 30 ? `${d}d ago` : new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

export const fullTime = (iso) => (iso ? new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" }) : "");

export const clock = (ms) => {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
};

export const messageIds = (brief) => brief.stages.flatMap((s) => s.channels.map((c) => `${c}-${s.key}`));

const CHANNEL_ORDER = ["SMS", "MMS", "PNS"];
export const sortChannels = (chans) => CHANNEL_ORDER.filter((c) => chans.includes(c));

// One display name per campaign: the plan customers buy and its price. The segment is secondary text.
export const campaignName = (brief) => `${brief.offer.plan_name_en} · ${Number(brief.offer.target_price_thb).toLocaleString("en-US")} THB`;
// NBO segment names mix ids and words ("casual_mobile | grow | THB 499"); show each id part as words.
export const segmentText = (name) => String(name ?? "").split("|").map((p) => p.trim()).filter(Boolean).map((p) => (/^[a-z0-9]+(_[a-z0-9]+)+$/.test(p) ? `${p[0].toUpperCase()}${p.slice(1).replaceAll("_", " ")}` : p)).join(" | ");
export const segmentShort = (brief) => segmentText(brief.segment_name).split("|")[0].trim();

// "MMS-S2" -> "MMS · D1+5". D-day is the id people use; the S key stays internal.
export function messageTag(brief, messageId, sep = " · ") {
  const [channel, key] = String(messageId).split("-");
  const stage = brief?.stages.find((s) => s.key === key);
  return stage ? `${channel}${sep}${stage.send_offset}` : String(messageId);
}
export const creativeTag = (brief, c, sep = " · ") => `${messageTag(brief, c.message_id, sep)}${sep}V${c.variant}`;

// NBO offer rows carry data_gb as the sum of every tier; only the description lists the tiers themselves.
// "15GB 5G max, 70GB at 20Mbps, unlimited 2Mbps" -> [{gb: 15, fiveG: true}, {gb: 70, fiveG: false}].
export function offerTiers(description) {
  return String(description ?? "").split(/,|\bthen\b/i).flatMap((part) => {
    const m = /(\d+(?:\.\d+)?)\s*GB\b/i.exec(part);
    return m ? [{ gb: Number(m[1]), fiveG: /\b5G\b/i.test(part) }] : [];
  });
}

export function offerDataFigure(offer) {
  const tiers = offerTiers(offer.description);
  if (!tiers.length) return null;
  if (tiers.length === 1) return { value: `${tiers[0].gb}GB`, label: tiers[0].fiveG ? "5G max speed data" : "data" };
  return { value: tiers.map((t) => `${t.gb}GB${t.fiveG ? " 5G" : ""}`).join(" + "), label: `data, ${tiers.length} tiers` };
}

export function middleTruncate(s, max = 32) {
  const t = String(s ?? "");
  if (t.length <= max) return t;
  const keep = max - 1;
  return `${t.slice(0, Math.ceil(keep / 2))}…${t.slice(t.length - Math.floor(keep / 2))}`;
}

// What a confirmed replace throws away, as one phrase: "12 messages and 16 creatives (4 Brand QA checked)".
export function replacesText({ messages, creatives, checked = 0 }) {
  return `${count(messages, "message")} and ${count(creatives, "creative")}${checked ? ` (${checked} Brand QA checked)` : ""}`;
}

// Trace export failures are only logged by mlflow, so /api/health counts them and the nav says so.
export function traceChip(tracing) {
  const n = tracing?.error_count ?? 0;
  if (!n) return null;
  const when = (t) => (t ? new Date(t).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "medium" }) : "never");
  return {
    text: tracing.ok ? count(n, "trace export error") : "Trace export failing",
    title: `${count(n, "failed trace export")} to ${tracing.destination ?? "MLflow"}. Last error ${when(tracing.last_export_error_at)}: ${tracing.last_export_error}. Last good export ${when(tracing.last_export_ok_at)}.`,
  };
}

// Campaign lifecycle (docs/LIFECYCLE.md). Briefs saved before v2 carry draft/ready/generated.
const LEGACY_STATUS = { draft: "needs_facts", generated: "in_review" };
export const STATUS_LABEL = { imported: "Imported", needs_facts: "Needs facts", ready: "Ready to compose", in_review: "In review", approved: "Approved", exported: "Exported" };
export const STATUS_ORDER = Object.keys(STATUS_LABEL);
export const lifecycleOf = (brief) => LEGACY_STATUS[brief?.status] ?? brief?.status ?? "ready";
export const STATUS_NEXT = {
  imported: "Check the catalog facts, then lock them to compose.",
  needs_facts: "Fill in the missing facts, then lock them to compose.",
  ready: "Facts are locked. Compose writes the messages and checks each one.",
  in_review: "A plan exists. Fix or override every failing check, then approve.",
  approved: "Download or save the launch pack to export it.",
  exported: "The launch pack was exported. Editing copy sends it back to review.",
};
export const LIFECYCLE_LEGEND = "Imported or Needs facts, then Ready to compose (facts locked), then In review (plan written), then Approved, then Exported.";
