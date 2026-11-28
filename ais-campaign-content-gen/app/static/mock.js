// ?mock=1 serves every API call from app/static/fixtures so the whole flow runs without the backend.
// Plans are real copywriter output from the newest live run; backgrounds are real image-model scenes, one per concept.
import { enDate, thDate } from "./format.js";

const kitImg = (n) => `/Volumes/mock/assets/style_kits/${n}.jpg`;
const MOCK_KITS = [
  { kit_id: "kit-songkran", name: "Songkran daylight", image_paths: ["bluesky_bubbles_selfie", "balloon_release", "lush_set_selfie", "cloud_lounger"].map(kitImg),
    descriptors: { palette: "Sky blue, lime and white, high key", lighting: "Bright midday sun, soft bounce fill", composition: "Hero subject left, open sky right for copy", subject_styling: "Young Thai friends in summer streetwear", mood: "Playful, festive, carefree" } },
  { kit_id: "kit-neon", name: "Night city neon", image_paths: ["cyber_cubes", "neon_gift_box", "urban_fisheye_dancer"].map(kitImg),
    descriptors: { palette: "Deep navy with lime and magenta neon", lighting: "Neon rim light, haze, lens bloom", composition: "Centered hero object, dark negative space", subject_styling: "Glossy tech objects, no people", mood: "Fast, electric, premium" } },
  { kit_id: "kit-commute", name: "Everyday commute", image_paths: ["bts_commuter_series", "scooter_rider_giant_phone"].map(kitImg),
    descriptors: { palette: "Warm daylight greens and greys", lighting: "Natural window light", composition: "Mid shot, subject on the left third", subject_styling: "Commuters with phones and headphones", mood: "Relaxed, connected" } },
];
import { CONCEPTS } from "./labels.js";
// More ranked offers than the three recorded plans cover, so the Offers table has something to search and filter.
// Drafting one of these reuses the nearest recorded plan of the same product line.
const EXTRA_OFFERS = [
  ["P230820311", "5G Max Speed 599 300Min 50GB 2Mbps", "postpaid", 599, "5G max speed 50GB then unlimited 2Mbps, 300 mins all networks", 50, "Segment 4 | THB 499 | 5G Max Speed 30GB", 71480],
  ["P230820145", "4G Max Speed 349 15GB 512kbps", "postpaid", 349, "4G max speed 15GB then unlimited 512kbps, 100 mins all networks", 15, "Segment 5 | THB 249 | 4G Max Speed 6GB", 158920],
  ["P230820402", "5G Max Speed 799 Unlimited 300Min", "postpaid", 799, "5G max speed 100GB, then unlimited 10Mbps, 300 mins all networks, AIS PLAY Premium", 100, "Segment 6 | THB 599 | 5G Max Speed 50GB", 38210],
  ["P230820188", "5G Fixxy 399 15GB UL 1Mbps", "postpaid", 399, "10GB 5G max, 30GB at 10Mbps, unlimited 1Mbps, 150 mins all networks", 40, "Segment 2 | THB 299 | 4G Fixed Speed UL 1-20Mbps", 64130],
  ["5G150B3GB10M20GB", "5G Prepaid 150 3GB + 10Mbps 20GB", "prepaid", 150, "3GB 5G max then 20GB at 10Mbps, 30 days", 23, "Segment 1 | THB 99 | Data Pack 7 days", 264550],
  ["4G99B7D6GB", "Net Prepaid 99 6GB 7 Days", "prepaid", 99, "6GB 4G max speed, 7 days", 6, "Segment 7 | THB 49 | Daily Data Pack", 401270],
  ["5G349B10GBUL", "5G Prepaid 349 10GB + Unlimited 6Mbps", "prepaid", 349, "10GB 5G max then unlimited 6Mbps, 30 days, 100 mins", 10, "Segment 8 | THB 220 | 5G Prepaid 5GB", 87390],
  ["4G199B30D15GB", "Net Prepaid 199 15GB 30 Days", "prepaid", 199, "15GB 4G max speed, 30 days, free YouTube 1Mbps", 15, "Segment 1 | THB 150 | Both Data and Combo Pack", 219640],
].map(([offering_id, offering_name, product_type, list_price, description, data_gb, segment, ranked_customers]) =>
  ({ offering_id, offering_name, product_type, list_price, currency: "THB", description, data_gb, top_segments: [segment], ranked_customers }));

const FIXTURES = "/static/fixtures";
const VOLUME = "/Volumes/ais_nbo_demo_catalog/campaign_studio/assets";
const PLANS = ["postpaid-seg2-fixxy499", "postpaid-seg3-399", "prepaid-seg1-220"];
const MODEL = "databricks-claude-opus-5-5";

let db = null;
const runs = new Map();
// Run ids look like the backend's: 12 hex characters.
const runId = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), (b) => b.toString(16).padStart(2, "0")).join("");
const clone = (x) => structuredClone(x);
const get = (n) => fetch(`${FIXTURES}/${n}`).then((r) => {
  if (!r.ok) throw new Error(`Fixture ${n} is missing`);
  return r.json();
});

function load() {
  db ??= (async () => {
    const [briefs, offers, qa, history, ...plans] = await Promise.all([
      get("briefs.json"), get("nbo_offers.json"), get("qa_samples.json"), get("run_history.json"), ...PLANS.map((id) => get(`plan_${id}.json`)),
    ]);
    const planMap = new Map(plans.map((p) => [p.brief_id, p]));
    // Two seeds arrive approved so the launch pack opens; the third waits on the Review step.
    const SEED_STATUS = { "postpaid-seg3-399": "approved", "prepaid-seg1-220": "approved", "postpaid-seg2-fixxy499": "in_review" };
    for (const b of briefs) b.status = planMap.has(b.brief_id) ? SEED_STATUS[b.brief_id] ?? "in_review" : b.status === "draft" ? "needs_facts" : b.status;
    for (const [i, h] of history.entries()) {
      const finished = new Date(h.finished_at).getTime();
      const id = runId();
      runs.set(id, {
        run_id: id, kind: "generate_plan", brief_id: h.brief_id, status: "done", progress: h.phases.at(-1), result: null, error: null,
        started_at: finished - h.duration_s * 1000, finished_at: finished, model: h.model, usage: h.usage,
      });
    }
    // Server-shaped run log rows (target, error) so the Runs page shows grouping, a failure and a human target.
    for (const r of await get("run_log.json")) {
      const started = Date.now() - r.ago_min * 60000;
      const id = r.run_id;
      runs.set(id, { ...r, started_at: started, finished_at: r.status === "running" ? null : started + r.duration_s * 1000, progress: r.status, result: null, error: r.error ?? null });
    }
    const workflow = new Map(plans.map((p) => [p.brief_id, seedWorkflow(p, briefs.find((b) => b.brief_id === p.brief_id))]));
    return { briefs: new Map(briefs.map((b) => [b.brief_id, b])), plans: planMap, offers: [...offers, ...EXTRA_OFFERS], qa, workflow, guardrails: clone(GUARDRAILS), imagePrompt: IMAGE_PROMPT, styleKits: clone(MOCK_KITS) };
  })();
  return db;
}

// Each step is [delayMs, progressText]; the run finishes after the last one.
function startRun(meta, steps, result) {
  const run_id = runId();
  const run = { run_id, status: "queued", progress: "", result: null, error: null, started_at: Date.now(), finished_at: null, model: null, usage: null, ...meta };
  runs.set(run_id, run);
  let t = 200;
  for (const [delay, progress] of steps) {
    t += delay;
    setTimeout(() => Object.assign(run, { status: "running", progress }), t);
  }
  setTimeout(async () => {
    try {
      const out = await result();
      Object.assign(run, { status: "done", result: out, usage: out?.usage ?? run.usage, finished_at: Date.now() });
    } catch (e) {
      Object.assign(run, { status: "error", error: String(e.message || e), finished_at: Date.now() });
    }
  }, t + 400);
  return { run_id };
}

const iso = (ms) => (ms ? new Date(ms).toISOString() : null);
const historyRow = (r) => ({
  run_id: r.run_id, kind: r.kind, brief_id: r.brief_id, status: r.status, started_at: iso(r.started_at), finished_at: iso(r.finished_at),
  duration_s: r.finished_at ? Math.round((r.finished_at - r.started_at) / 100) / 10 : null, model: r.model, usage: r.usage,
  target: r.target ?? null, error: r.error ?? null,
});

// ?mock=1&trace_errors=3 reports that many failed trace exports, so the nav chip can be seen without a broken workspace.
function mockTracing() {
  const n = Number(new URLSearchParams(location.search).get("trace_errors") || 0);
  const at = new Date(Date.now() - 120000).toISOString();
  return {
    enabled: true, ok: n === 0, experiment_id: "1764", destination: "mlflow_experiment", error_count: n,
    last_export_ok_at: new Date(Date.now() - 600000).toISOString(),
    last_export_error: n ? "ConnectionError: Connection refused: presigned upload to workspace storage" : null,
    last_export_error_at: n ? at : null,
  };
}

// GET /api/platform, shaped like routes_platform.py and seeded with values the live route read on 2026-11-23.
function mockPlatform() {
  const host = "https://fevm-ais-nbo-demo.cloud.databricks.com";
  const at = (min) => new Date(Date.now() - min * 60000).toISOString();
  const t = mockTracing();
  const uc = `${host}/explore/data/ais_nbo_demo_catalog/campaign_studio`;
  const govTags = (layer, consumer) => ["contains_pii=false", `consumer=${consumer}`, "data_quality=gold", "domain=sales", `layer=${layer}`, "sensitivity=internal", "source_system=product"];
  const exp = [
    ["clicks_not_above_sends", 18, 0, "gold_campaign_results"], ["conversions_not_above_clicks", 18, 0, "gold_campaign_results"],
    ["current_price_numeric", 1499, 1, "silver_campaign_offers"], ["end_date_after_ingest", 1499, 1, "silver_campaign_offers"],
    ["offer_code_present", 1500, 0, "silver_campaign_offers"], ["product_line_known", 1500, 0, "silver_campaign_offers"],
    ["ussd_present", 1499, 1, "silver_campaign_offers"], ["vat_mode_known", 1500, 0, "silver_campaign_offers"],
  ];
  const models = [["databricks-claude-opus-5-5", "Copy"], ["databricks-claude-sonnet-5-5", "Fast copy"], ["databricks-gemini-3-8-flash", "Judge"],
    ["databricks-gemini-3-pro-image", "Image"], ["databricks-gemini-3-1-flash-image", "Fast image"]];
  const traceItems = [{ name: "Spans table", detail: "ais_nbo_demo_catalog.campaign_studio.traces_otel_spans", status: "ok", url: `${uc}/traces_otel_spans`, tags: [] },
    { name: "Last good export", detail: "", status: "ok", at: t.last_export_ok_at, tags: [] }];
  if (t.last_export_error) traceItems.push({ name: `Last failed export, ${t.error_count} ${t.error_count === 1 ? "failure" : "failures"}`, detail: t.last_export_error, status: "error", at: t.last_export_error_at, tags: [] });
  return {
    host, checked_at: new Date().toISOString(),
    components: [
      { key: "pipeline", kind: "Lakeflow pipeline", name: "ais_offer_catalog_pipeline", status: "warn", state: `Completed · ${exp.length} expectations, 3 with failures`,
        at: at(225), at_label: "Last update", url: `${host}/pipelines/2fca2191-f643-48b6-a454-3047285fe2f5/updates/f494affc-5743-4f00-8db9-e29c8659d24a`,
        items: exp.map(([name, ok, bad, ds]) => ({ name, detail: `${ok.toLocaleString("en-US")} passed, ${bad} failed · ${ds}`, status: bad ? "warn" : "ok", tags: [] })) },
      { key: "unity_catalog", kind: "Unity Catalog", name: "ais_nbo_demo_catalog.campaign_studio", status: "ok", state: "4 tables written, 2 read · 14 governed tags",
        at: at(30), at_label: "Last write", url: uc,
        items: [["campaign_briefs", 11, 30], ["comm_plans", 320, 740], ["creatives", 210, 800], ["generation_log", 784, 56]]
          .map(([name, n, min]) => ({ name, detail: `Written · ${n.toLocaleString("en-US")} rows`, status: "ok", at: at(min), url: `${uc}/${name}`, tags: [] }))
          .concat([{ name: "gold_campaign_offers", detail: "Read · materialized view", status: "ok", at: at(222), url: `${uc}/gold_campaign_offers`, tags: govTags("gold", "campaign_studio_app") },
            { name: "content_activation", detail: "Published · view", status: "ok", at: at(197), url: `${uc}/content_activation`, tags: govTags("gold", "customerlake_campaign_agents") }]) },
      { key: "models", kind: "Model Serving", name: "Foundation Model APIs", status: "ok", state: "5 of 5 endpoints ready", url: `${host}/ml/endpoints`,
        items: models.map(([name, role]) => ({ name, detail: `${role} · ready`, status: "ok", url: `${host}/ml/endpoints/${name}`, tags: [] })) },
      { key: "lakebase", kind: "Lakebase", name: "ais-campaign-studio-db", status: "ok", state: "Connected in 337 ms · compute active · Postgres 17",
        at: at(4), at_label: "Compute last active", url: `${host}/lakebase/projects/eac33fe5-ffdf-4508-81d6-2483b46be551`,
        items: [["status_events", "Status events · 11 rows"], ["asset_versions", "Versions · 0 rows"], ["comments", "Comments · 1 row"]].map(([name, detail]) => ({ name, detail, status: "ok", tags: [] })) },
      { key: "genie", kind: "Genie space", name: "AIS Campaign Studio", status: "ok", state: "Answers the Ask page · warehouse cd0a61e991771eba",
        url: `${host}/genie/rooms/01f1e6f3f21e142a9ce3860500116e71`, items: [] },
      { key: "tracing", kind: "MLflow tracing", name: "/Shared/ais-campaign-studio-traces", status: t.ok ? "ok" : "error",
        state: t.ok ? "Exporting" : `Export failing · ${t.error_count} ${t.error_count === 1 ? "failure" : "failures"}`,
        at: t.ok ? t.last_export_ok_at : t.last_export_error_at, at_label: t.ok ? "Last export" : "Last failure",
        url: `${host}/ml/experiments/1782834575335231/traces`, items: traceItems },
      { key: "job", kind: "Lakeflow Job", name: "ais_campaign_batch_generation", status: "ok", state: "Succeeded", at: at(3 * 1440 + 960), at_label: "Last run",
        url: `${host}/jobs/255208917086064`, items: [] },
      { key: "app", kind: "Databricks App", name: "ais-campaign-studio", status: "ok", state: "Running · compute active", at: at(10), at_label: "Deployed",
        url: `${host}/apps/ais-campaign-studio`, items: [{ name: "App URL", detail: "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com", url: "https://ais-campaign-studio-7474658898925226.aws.databricksapps.com", tags: [] }] },
    ],
  };
}

const GUARDRAILS = {
  prohibited_terms: [
    { term: "ฟรีทุกคน", reason: "Free for everyone is not true when eligibility applies", severity: "error" },
    { term: "No conditions", reason: "Every offer has terms", severity: "error" },
    { term: "Lifetime", reason: "No AIS package is unlimited in time", severity: "error" },
    { term: "Decide today", reason: "Pressure wording", severity: "warning" },
  ],
  sms_length: { th: { min: 50, max: 70 }, en: { min: 100, max: 120 } },
  channel_mandatory_facts: { SMS: ["price", "ussd", "offer_end_date"], MMS: ["price", "data", "offer_end_date"], PNS: ["price"] },
};
const IMAGE_PROMPT = "Generate an image that supports the campaign objective, audience, offer and channel in the brief. Depict people relatable to the Thai target audience with natural skin tones and realistic expressions. Use balanced exposure, realistic lighting and moderate saturation; avoid neon, heavy grading and a K-pop aesthetic. Leave a clean copy-safe area where the template needs one. Do not draw logos, text, prices or UI.";

const nowIso = () => new Date().toISOString();
const textOf = (m) => ({ message_id: m.message_id, header_th: m.header_th ?? null, body_th: m.body_th, header_en: m.header_en ?? null, body_en: m.body_en });

// Every message gets version 1 from the compose run; the first one has a reviewer's edit as version 2, so compare has a diff.
function seedWorkflow(plan, brief) {
  const at = plan.generated_at ?? nowIso();
  const versions = plan.messages.map((m) => ({ brief_id: plan.brief_id, item_id: m.message_id, version: 1, payload: textOf(m), actor: "compose run", created_at: at }));
  if (versions[0]) versions.push({ ...versions[0], version: 2, payload: { ...versions[0].payload, body_en: `${versions[0].payload.body_en} Reply STOP to opt out.` }, actor: "pim.s@ais.co.th" });
  const approved = brief?.brief_id !== "postpaid-seg2-fixxy499";
  return {
    comments: [{ id: 1, brief_id: plan.brief_id, target: "plan", author: "pim.s@ais.co.th", body: "Check the end date wording on the final-day SMS.", created_at: at }],
    versions,
    status_changes: [{ from_status: "ready", to_status: "in_review", actor: "compose run", created_at: at, reason: null },
      ...(approved ? [{ from_status: "in_review", to_status: "approved", actor: "reviewer@ais.co.th", created_at: at, reason: null }] : [])],
    results: [],
  };
}
const workflowOf = (d, id) => {
  if (!d.workflow.has(id)) d.workflow.set(id, { comments: [], versions: [], status_changes: [], results: [] });
  return d.workflow.get(id);
};

function planErrors(plan) {
  if (!plan) return 0;
  return Object.values(plan.reports).reduce((n, r) => n + (r.issues ?? []).filter((i) => i.severity === "error").length, 0);
}

// Canned Genie answers keyed on the question, so the chat shows text, SQL and a table without a workspace.
function genieAnswer(question) {
  const q = question.toLowerCase();
  if (/variant|channel|click|conversion/.test(q)) {
    return { answer_text: "MMS variant 1 has the highest click-through rate (4.1%). SMS converts best per delivered message.",
      sql: "SELECT channel, variant, SUM(clicks) / SUM(delivered) AS ctr, SUM(conversions) / SUM(delivered) AS cvr\nFROM ais_nbo_demo_catalog.campaign_studio.campaign_results\nGROUP BY channel, variant\nORDER BY ctr DESC",
      columns: ["channel", "variant", "ctr", "cvr"], rows: [["MMS", 1, "4.1%", "1.2%"], ["MMS", 2, "3.4%", "1.0%"], ["PNS", 1, "2.9%", "0.8%"], ["SMS", 1, "2.2%", "1.5%"]] };
  }
  if (/segment|customers/.test(q)) {
    return { answer_text: "Three segments carry offers this month; postpaid segment 3 is the largest.",
      sql: "SELECT segment_code, segment_name, MAX(segment_size) AS customers\nFROM ais_nbo_demo_catalog.campaign_studio.gold_campaign_offers\nGROUP BY segment_code, segment_name\nORDER BY customers DESC",
      columns: ["segment_code", "segment_name", "customers"], rows: [["SEG3", "Postpaid 399 upsell", 182340], ["SEG1", "Prepaid 220 heavy data", 96410], ["SEG2", "Fixxy 499 switchers", 40215]] };
  }
  return { answer_text: "Two offers end in the next 14 days.",
    sql: "SELECT offer_code, package_name_en, offer_end_date\nFROM ais_nbo_demo_catalog.campaign_studio.gold_campaign_offers\nWHERE offer_end_date <= date_add(current_date(), 14)",
    columns: ["offer_code", "package_name_en", "offer_end_date"], rows: [["P399", "5G Max Speed 399", "2026-12-01"], ["PP220", "Prepaid Net 220", "2026-12-05"]] };
}

function workflowRoute(d, method, p, body) {
  let m;
  if ((m = p.match(/^\/api\/campaigns\/([^/]+)\/(comments|status|history|results)$/))) {
    const id = decodeURIComponent(m[1]);
    const brief = d.briefs.get(id);
    if (!brief) throw notFound("Campaign");
    const w = workflowOf(d, id);
    if (m[2] === "comments" && method === "GET") return clone(w.comments);
    if (m[2] === "comments" && method === "POST") {
      const c = { id: w.comments.length + 1, brief_id: id, target: body?.target ?? "plan", author: "you@ais.co.th", body: String(body?.body ?? ""), created_at: nowIso() };
      w.comments.push(c);
      return clone(c);
    }
    if (m[2] === "status" && method === "POST") {
      const errs = planErrors(d.plans.get(id));
      if (body.status === "approved" && errs && !body.reason?.trim()) {
        throw Object.assign(new Error(`${errs} checks fail; approving needs an override reason`), { status: 409 });
      }
      const ev = { id: w.status_changes.length + 1, brief_id: id, from_status: brief.status, to_status: body.status, actor: "you@ais.co.th", created_at: nowIso(), reason: body.reason ?? null };
      w.status_changes.push(ev);
      brief.status = body.status;
      return clone(ev);
    }
    if (m[2] === "history" && method === "GET") return clone({ brief_id: id, versions: w.versions, status_changes: w.status_changes });
    if (m[2] === "results" && method === "POST") {
      const rows = body.results.map((r) => ({ ...r, brief_id: id, recorded_at: r.recorded_at ?? nowIso() }));
      w.results.push(...rows);
      return clone(rows);
    }
    if (m[2] === "results" && method === "GET") return clone(w.results);
  }
  if (p === "/api/config/guardrails") {
    if (method === "GET") return clone(d.guardrails);
    if (method === "PUT") return clone((d.guardrails = clone(body)));
  }
  if (p === "/api/config/image-prompt") {
    if (method === "GET") return { template: d.imagePrompt, updated_at: null };
    if (method === "PUT") return { template: (d.imagePrompt = String(body.template ?? "")), updated_at: nowIso() };
  }
  if (method === "GET" && p === "/api/genie/space") return { space_id: "01f0mockgenie", url: "https://example.invalid/genie/rooms/01f0mockgenie" };
  if (method === "POST" && p === "/api/genie/ask") {
    return startRun({ kind: "genie_ask", brief_id: null, model: null }, [[400, "Genie is reading the question"], [700, "Running SQL"]],
      () => ({ ...genieAnswer(String(body.question ?? "")), conversation_id: body.conversation_id ?? `conv-${runId()}` }));
  }
  if (method === "POST" && p === "/api/style-kits/analyze") {
    const n = body instanceof FormData ? body.getAll("files").length : 1;
    const name = (body instanceof FormData ? body.get("name") : "") || "Untitled kit";
    return { kit_id: `kit-${runId()}`, name, image_paths: MOCK_KITS[0].image_paths.slice(0, Math.max(1, Math.min(4, n))),
      descriptors: { ...MOCK_KITS[0].descriptors } };
  }
  if (p === "/api/style-kits") {
    if (method === "GET") return clone(d.styleKits);
    if (method === "POST") {
      const kit = { kit_id: `kit-${runId()}`, created_at: nowIso(), ...body };
      d.styleKits.push(kit);
      return clone(kit);
    }
  }
  if (method === "GET" && p === "/api/placements") {
    return [{ key: "ais_app", label: "AIS App placement", width: 1080, height: 1080 }, { key: "line_broadcast", label: "LINE OA broadcast", width: 1040, height: 1040 },
      { key: "line_rich_message", label: "LINE OA rich message", width: 1040, height: 1040 }, { key: "line_rich_menu", label: "LINE OA rich menu", width: 2500, height: 1686 },
      { key: "mobile_banner", label: "Mobile banner", width: 1080, height: 540 }, { key: "desktop_banner", label: "Desktop banner", width: 1920, height: 600 }];
  }
  if (method === "GET" && p === "/api/offers") {
    return [...d.briefs.values()].map((b) => ({
      offer_code: b.offer.offer_id ?? b.brief_id, package_name_en: b.offer.plan_name_en, package_name_th: b.offer.plan_name_th, product_line: b.offer.product_line,
      current_price_thb: b.offer.current_price_thb, target_price_thb: b.offer.target_price_thb, vat_mode: b.offer.vat_mode, ussd: b.offer.ussd, segment_code: b.brief_id,
      segment_name: b.segment_name, granularity: "micro", channels: [...new Set(b.stages.flatMap((s) => s.channels))], launch_date: b.launch_date ?? null,
      offer_end_date: b.offer.offer_end_date, quality_issues: [],
    }));
  }
  return null;
}

const notFound = (what) => Object.assign(new Error(`${what} not found`), { status: 404 });

export async function mockFetch(method, path, body) {
  const d = await load();
  const url = new URL(path, location.origin);
  const p = url.pathname;
  let m;
  if (method === "GET" && p === "/api/health") {
    return { ok: true, storage: "fixtures", models: { copy: MODEL, judge: "databricks-gemini-3-8-flash", image: "databricks-gemini-3-pro-image" }, tracing: mockTracing(), creatives_dir: `${VOLUME}/creatives/` };
  }
  if (method === "GET" && p === "/api/platform") return mockPlatform();
  if (method === "GET" && p === "/api/briefs") return clone([...d.briefs.values()]);
  if (method === "GET" && (m = p.match(/^\/api\/briefs\/([^/]+)$/))) {
    const b = d.briefs.get(decodeURIComponent(m[1]));
    if (!b) throw notFound("Brief");
    return clone(b);
  }
  if (method === "POST" && p === "/api/briefs") {
    d.briefs.set(body.brief_id, clone(body));
    return clone(body);
  }
  if (method === "GET" && p === "/api/nbo/offers") return clone(d.offers);
  if (method === "POST" && p === "/api/nbo/draft-brief") {
    const offer = d.offers.find((o) => o.offering_id === body.offering_id);
    if (!offer) throw notFound("Offer");
    return startRun({ kind: "draft_brief", brief_id: null, model: MODEL }, [[500, "reading offer"], [1400, "drafting brief"]], () => {
      const brief = draftBrief(d, offer, body.segment);
      d.briefs.set(brief.brief_id, clone(brief));
      return brief;
    });
  }
  if (method === "POST" && p === "/api/briefs/draft-from-text") {
    const offer = d.offers[0];
    return startRun({ kind: "draft_brief", brief_id: null, model: MODEL }, [[500, "reading description"], [1400, "drafting brief"]], () => {
      const brief = { ...draftBrief(d, offer), brief_id: `brief-mock${Math.random().toString(16).slice(2, 8)}`, status: "needs_facts" };
      brief.offer = { ...brief.offer, ussd: null };
      d.briefs.set(brief.brief_id, clone(brief));
      return brief;
    });
  }
  if (method === "GET" && p === "/api/runs") {
    const brief = url.searchParams.get("brief_id");
    const limit = Number(url.searchParams.get("limit") || 50);
    return [...runs.values()].filter((r) => !brief || r.brief_id === brief).sort((a, b) => b.started_at - a.started_at).slice(0, limit).map(historyRow);
  }
  if (method === "GET" && (m = p.match(/^\/api\/runs\/(.+)$/))) {
    const run = runs.get(m[1]);
    if (!run) throw notFound("Run");
    const { run_id, status, progress, result, error } = run;
    return clone({ run_id, status, progress, result, error });
  }
  if (method === "POST" && p === "/api/plans/generate") return generate(d, body);
  if (method === "GET" && (m = p.match(/^\/api\/plans\/([^/]+)$/))) {
    const plan = d.plans.get(decodeURIComponent(m[1]));
    if (!plan) throw notFound("Plan");
    return clone(plan);
  }
  if (method === "PUT" && (m = p.match(/^\/api\/plans\/([^/]+)\/messages\/([^/]+)$/))) {
    const plan = d.plans.get(decodeURIComponent(m[1]));
    const id = decodeURIComponent(m[2]);
    if (!plan || !plan.messages.some((x) => x.message_id === id)) throw notFound("Message");
    const report = validate(d.briefs.get(plan.brief_id), body);
    // As app.py's _carry_judgement: the last verdict travels with the report and returns when its text does.
    const prev = plan.reports[id];
    const text = (x) => [x.header_th, x.body_th, x.header_en, x.body_en].map((t) => t ?? "").join("\n");
    const judged = prev?.judged ?? (prev?.judge_score != null ? { text: text(plan.messages.find((x) => x.message_id === id)), score: prev.judge_score, notes: prev.judge_notes ?? "" } : null);
    if (judged) Object.assign(report, { judged }, judged.text === text(body) ? { judge_score: judged.score, judge_notes: judged.notes } : {});
    plan.messages = plan.messages.map((x) => (x.message_id === id ? clone(body) : x));
    plan.reports[id] = report;
    return clone({ message: body, report });
  }
  if (method === "POST" && p === "/api/validate") return validate(d.briefs.get(body.brief_id), body.message);
  if (method === "POST" && p === "/api/messages/regenerate") {
    return startRun({ kind: "regenerate_message", brief_id: body.brief_id, model: MODEL }, [[600, "rewriting message"], [900, "validating"]], () => {
      const plan = d.plans.get(body.brief_id);
      const msg = clone(plan.messages.find((x) => x.message_id === body.message_id));
      const report = validate(d.briefs.get(body.brief_id), msg);
      report.judge_score = 9;
      report.judge_notes = `Rewritten with your note: "${body.feedback}". Sample data keeps the recorded wording.`;
      plan.reports[msg.message_id] = report;
      return { message: msg, report };
    });
  }
  if (method === "PUT" && (m = p.match(/^\/api\/creatives\/([^/]+)$/))) {
    const plan = d.plans.get(body.brief_id);
    if (plan) plan.creatives = plan.creatives.map((c) => (c.creative_id === body.creative_id ? keepBrandQa(c, clone(body)) : c));
    return clone(body);
  }
  if (method === "PUT" && (m = p.match(/^\/api\/creatives\/([^/]+)\/qa$/))) {
    const c = findCreative(d, decodeURIComponent(m[1]));
    const diff = ["background_path", "copy_th", "copy_en"].filter((f) => JSON.stringify(c[f] ?? null) !== JSON.stringify(body[f] ?? null));
    if (diff.length) throw Object.assign(new Error(`${c.creative_id} changed while Brand QA read it (${diff.join(", ")}). Run the check again.`), { status: 409 });
    c.qa = mockVerdict(body.findings);
    return clone(c.qa);
  }
  if (method === "POST" && (m = p.match(/^\/api\/creatives\/([^/]+)\/background$/))) return paint(d, decodeURIComponent(m[1]), body ?? {});
  if (method === "POST" && (m = p.match(/^\/api\/creatives\/([^/]+)\/render$/))) {
    return { path: `${VOLUME}/creatives/${decodeURIComponent(m[1])}_${body.language}.png` };
  }
  if (method === "POST" && p === "/api/qa/samples") {
    return startRun({ kind: "qa_samples", brief_id: body.brief_id, model: "databricks-gemini-3-8-flash" }, d.qa.map((_, i) => [120, `checked ${i + 1}/${d.qa.length} samples`]), () => clone(d.qa));
  }
  if (method === "POST" && p === "/api/qa/creative") return qaCreative(d, body);
  const wf = workflowRoute(d, method, p, body);
  if (wf !== null) return wf;
  throw Object.assign(new Error(`Mock has no route for ${method} ${p}`), { status: 404 });
}

// The seed whose offer a brief was drafted from: same product line and target price.
function seedFor(d, brief) {
  if (d.plans.has(brief.brief_id)) return brief.brief_id;
  const o = brief.offer;
  return [...d.plans.keys()].find((id) => {
    const s = d.briefs.get(id)?.offer;
    return s && s.product_line === o.product_line && s.target_price_thb === o.target_price_thb;
  }) ?? null;
}

// Progress strings follow docs/CONTRACT.md exactly; the three channel journeys finish interleaved, as in the backend.
function generate(d, body) {
  const brief = d.briefs.get(body.brief_id);
  if (!brief) throw notFound("Brief");
  const existing = d.plans.get(brief.brief_id);
  if (existing && !body.replace) {
    const replaces = { messages: existing.messages.length, creatives: existing.creatives.length, painted: existing.creatives.filter((c) => c.background_path).length, generated_at: existing.generated_at };
    const message = `brief ${brief.brief_id} already has a plan (${replaces.messages} messages, ${replaces.creatives} creatives, generated ${replaces.generated_at}). Pass replace=true to replace it; the current plan is saved to plan history first.`;
    throw Object.assign(new Error(message), { status: 409, detail: { message, replaces } });
  }
  const seed = seedFor(d, brief);
  const model = body.model || MODEL;
  const ids = brief.stages.flatMap((s) => s.channels.map((c) => `${c}-${s.key}`));
  const channels = [...new Set(brief.stages.flatMap((s) => s.channels))];
  const order = channels.flatMap((c, ci) => ids.filter((id) => id.startsWith(`${c}-`)).map((id, i) => [i * channels.length + ci, id])).sort((a, b) => a[0] - b[0]).map(([, id]) => id);
  const sets = brief.stages.reduce((n, s) => n + s.channels.filter((c) => c !== "SMS").length, 0);
  const steps = [[300, `Writing ${channels.length} channel journeys and ${sets} creative sets with ${model}`]];
  let repaired = 0;
  order.forEach((id, i) => {
    if (i === 3 || i === 8) repaired += 1;
    steps.push([i === 3 || i === 8 ? 1100 : 550, `Wrote ${id} · ${i + 1} of ${order.length} messages written, ${repaired} repaired, 0 failed`]);
  });
  steps.push([900, "Writing creative copy"], [1100, "Judging the plan"], [900, "Polishing 2 messages"], [700, "Saving plan"]);
  return startRun({ kind: "generate_plan", brief_id: brief.brief_id, model }, steps, () => {
    if (!seed) throw new Error(`There is no recorded plan for ${brief.offer.plan_name_en} ${brief.offer.target_price_thb} THB in the sample data. Pick one of the three listed offers.`);
    const plan = redate(retarget(d.plans.get(seed), brief), d.briefs.get(seed).offer.offer_end_date, brief.offer.offer_end_date);
    Object.assign(plan, { model, generated_at: new Date().toISOString() });
    plan.creatives = plan.creatives.map((c) => ({ ...c, background_path: null }));
    d.plans.set(brief.brief_id, plan);
    d.briefs.set(brief.brief_id, { ...brief, status: "in_review" });
    const w = workflowOf(d, brief.brief_id);
    for (const msg of plan.messages) {
      const n = w.versions.filter((v) => v.item_id === msg.message_id).length + 1;
      w.versions.push({ brief_id: brief.brief_id, item_id: msg.message_id, version: n, payload: textOf(msg), actor: "compose run", created_at: plan.generated_at });
    }
    w.status_changes.push({ from_status: brief.status, to_status: "in_review", actor: "compose run", created_at: plan.generated_at, reason: null });
    return clone(plan);
  });
}

// A drafted brief reuses its seed's recorded copy (same offer facts), keyed to the new brief id.
function retarget(plan, brief) {
  const c = clone(plan);
  if (plan.brief_id === brief.brief_id) return c;
  const rekey = (id) => id.replace(plan.brief_id, brief.brief_id);
  c.brief_id = brief.brief_id;
  c.creatives = c.creatives.map((x) => ({ ...x, brief_id: brief.brief_id, creative_id: rekey(x.creative_id) }));
  c.reports = Object.fromEntries(Object.entries(c.reports).map(([k, v]) => [rekey(k), v]));
  return c;
}

// The recorded copy prints its seed's end date; a brief with another end date gets that date written in instead,
// as a fresh compose would. Full dates first, then the day-and-month forms creatives use ("9 Oct", "9 ต.ค.").
function redate(plan, from, to) {
  if (!from || !to || from === to) return plan;
  const pairs = [[enDate(from), enDate(to)], [thDate(from), thDate(to)]].flatMap(([a, b]) => [[a, b], [a.replace(/ \d{4}$/, ""), b.replace(/ \d{4}$/, "")]]);
  const swap = (text) => pairs.reduce((t, [a, b]) => t.split(a).join(b), text);
  plan.messages = JSON.parse(swap(JSON.stringify(plan.messages)));
  plan.creatives = JSON.parse(swap(JSON.stringify(plan.creatives)));
  return plan;
}

// Same rules as the server (app.py _carry_qa and put_creative_qa): a saved Brand QA verdict survives a save only while
// the copy and the scene it read are unchanged.
const QA_INPUTS = ["background_path", "copy_th", "copy_en", "template", "theme"];
const sameQaInputs = (stored, incoming) => QA_INPUTS.every((f) => JSON.stringify(stored[f] ?? null) === JSON.stringify(incoming[f] ?? null));
const keepBrandQa = (stored, incoming) => ({ ...incoming, qa: stored.qa && sameQaInputs(stored, incoming) ? stored.qa : null });

// Mirrors models.CreativeQA.from_findings: checked when every language passed with no error, issues otherwise.
function mockVerdict(findings) {
  const languages = {};
  for (const f of findings) {
    const issues = f.report.issues ?? [];
    const errors = issues.filter((i) => i.severity === "error").length;
    const warnings = issues.filter((i) => i.severity === "warning").length;
    const key = f.language ?? "unknown";
    const prev = languages[key] ?? { verdict: "checked", errors: 0, warnings: 0 };
    const failed = errors > 0 || !f.report.passed || prev.verdict === "issues";
    languages[key] = { verdict: failed ? "issues" : "checked", errors: prev.errors + errors, warnings: prev.warnings + warnings };
  }
  const all = Object.values(languages);
  return { verdict: all.some((v) => v.verdict === "issues") ? "issues" : "checked", checked_at: new Date().toISOString(),
    errors: all.reduce((n, v) => n + v.errors, 0), warnings: all.reduce((n, v) => n + v.warnings, 0), languages, findings: clone(findings) };
}

function findCreative(d, id) {
  for (const plan of d.plans.values()) {
    const c = plan.creatives.find((x) => x.creative_id === id);
    if (c) return c;
  }
  throw notFound("Creative");
}

function paint(d, id, body) {
  const c = findCreative(d, id);
  const jitter = 700 + Math.round(Math.random() * 1600);
  return startRun({ kind: "background", brief_id: c.brief_id, model: body.fast ? "databricks-gemini-3-1-flash-image" : "databricks-gemini-3-pro-image" },
    [[300, "writing scene prompt"], [jitter, body.fast ? "painting background (fast model)" : "painting background"], [500, "saving background"]], () => {
      if (!(c.concept in CONCEPTS)) throw new Error(`No recorded scene for concept "${c.concept}"`);
      c.background_path = `${VOLUME}/backgrounds/${c.concept}.jpg`;
      c.qa = null;
      if (body.art_direction) c.scene_prompt = `${c.concept}. Art direction: ${body.art_direction}`;
      return clone(c);
    });
}

// Mock "vision" reads the on-image copy straight from the creative the PNG was rendered from.
function qaCreative(d, form) {
  const file = form.get("file");
  const name = file?.name ?? "upload.png";
  const brief = d.briefs.get(form.get("brief_id"));
  const match = /^(.*)_(TH|EN|BI)\.png$/.exec(name);
  const plan = d.plans.get(brief?.brief_id);
  const creative = match && plan?.creatives.find((c) => c.file_stem === match[1]);
  return startRun({ kind: "qa_creative", brief_id: brief?.brief_id ?? null, model: "databricks-gemini-3-8-flash" }, [[500, "extracting on-image text"], [600, "checking against the offer"]], () => {
    if (!creative) {
      return { file_name: name, language: null, extracted_text: "(The sample data reads text only from this campaign's own creatives.)", report: { passed: true, issues: [], judge_score: null, judge_notes: null } };
    }
    const lang = match[2] === "EN" ? "en" : "th";
    const copies = match[2] === "BI" ? [creative.copy_th, creative.copy_en] : [lang === "th" ? creative.copy_th : creative.copy_en];
    const text = copies.filter(Boolean).flatMap((cp) => Object.entries(cp).filter(([k]) => k !== "language").map(([, v]) => v)).join("\n");
    return { file_name: name, language: match[2] === "BI" ? null : lang, extracted_text: text, report: factCheck(brief, text) };
  });
}

function allowedNumbers(brief) {
  const o = brief.offer;
  const nums = new Set();
  const add = (v) => v !== null && v !== undefined && String(v).match(/\d+(?:\.\d+)?/g)?.forEach((n) => nums.add(String(Number(n))));
  [o.current_price_thb, o.target_price_thb, o.ussd, o.offer_end_date, o.voice.all_networks_min, o.voice.per_call_cap_min,
    o.voice.onnet_per_call_cap_min, o.voice.excess_rate_thb_per_min, o.plan_name_en, o.plan_name_th, "24", "5"].forEach(add);
  if (o.current_price_thb !== null) add(o.target_price_thb - o.current_price_thb);
  o.data_tiers.forEach((t) => (add(t.amount_gb), add(t.speed)));
  o.freebies.forEach((f) => [f.data_gb, f.validity_days, f.validity_hours, f.free_months, f.price_after_thb].forEach(add));
  const [y] = o.offer_end_date.split("-").map(Number);
  add(y + 543);
  return nums;
}

function factCheck(brief, text) {
  const allowed = allowedNumbers(brief);
  const issues = [];
  // USSD codes are checked as codes, not as loose numbers, however the vision model spaces them.
  const numbersOnly = text.replace(/\*?\s*\d+(?:\s*\*\s*\d+)+\s*#?/g, " ");
  for (const n of new Set(numbersOnly.match(/\d+(?:\.\d+)?/g) ?? [])) {
    if (!allowed.has(String(Number(n)))) issues.push({ severity: "error", rule: "R13", message: `On-image number ${n} is not in the offer.`, field: null, language: null });
  }
  return { passed: !issues.length, issues, judge_score: null, judge_notes: null };
}

function draftBrief(d, offer, segment) {
  const line = offer.product_type === "prepaid" ? "prepaid" : "postpaid";
  const seed = [...d.briefs.values()].find((b) => b.offer.product_line === line && b.offer.target_price_thb === offer.list_price)
    ?? [...d.briefs.values()].find((b) => b.offer.product_line === line);
  const base = clone(seed);
  // Keep the seed's dates so the recorded copy (which prints them) still matches; the end date stays unconfirmed.
  return {
    ...base,
    brief_id: `nbo-${offer.offering_id.toLowerCase()}-${Math.random().toString(16).slice(2, 8)}`,
    campaign_name: `${offer.offering_name} upsell`,
    segment_name: segment || offer.top_segments[0] || base.segment_name,
    segment_description: `Customers ranked for ${offer.offering_name} by the NBO engine (${offer.ranked_customers.toLocaleString("en-US")} customers).`,
    offer: { ...base.offer, offer_id: offer.offering_id, product_line: line, target_price_thb: offer.list_price, ussd: null, action_link: null },
    status: "needs_facts",
  };
}

// A subset of the backend validator (R5 VAT, R7 dates, F2 TH/EN numbers) so inline edits get feedback in mock mode.
function validate(brief, msg) {
  const issues = [];
  const offer = brief?.offer;
  if (offer) {
    const th = `${msg.header_th ?? ""} ${msg.body_th}`, en = `${msg.header_en ?? ""} ${msg.body_en}`;
    const vatTh = offer.vat_mode === "excl" ? "ไม่รวม VAT" : "รวม VAT";
    const vatEn = offer.vat_mode === "excl" ? "excl. VAT" : "incl. VAT";
    if (/บ\./.test(msg.body_th) && !msg.body_th.includes(vatTh)) issues.push({ severity: "error", rule: "R5", message: `A price has no "(${vatTh})" beside it.`, field: "body_th", language: "th" });
    if (/THB/.test(msg.body_en) && !msg.body_en.includes(vatEn)) issues.push({ severity: "error", rule: "R5", message: `A price has no "(${vatEn})" beside it.`, field: "body_en", language: "en" });
    const tDate = thDate(offer.offer_end_date), eDate = enDate(offer.offer_end_date);
    if (!/final/i.test(msg.tone)) {
      if (!th.includes(tDate)) issues.push({ severity: "warning", rule: "R7", message: `Thai end date "${tDate}" is missing.`, field: "body_th", language: "th" });
      if (!en.includes(eDate)) issues.push({ severity: "warning", rule: "R7", message: `English end date "${eDate}" is missing.`, field: "body_en", language: "en" });
    }
    const nums = (s) => s.replace(tDate, "").replace(eDate, "").match(/\d+/g)?.sort() ?? [];
    if (nums(th).join(",") !== nums(en).join(",")) {
      issues.push({ severity: "error", rule: "F2", message: `Thai numbers [${nums(th).join(", ")}] differ from English numbers [${nums(en).join(", ")}].`, field: "body_en", language: "en" });
    }
  }
  return { passed: !issues.some((i) => i.severity === "error"), issues, judge_score: null, judge_notes: null };
}
