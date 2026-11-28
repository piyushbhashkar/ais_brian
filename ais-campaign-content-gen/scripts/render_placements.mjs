// Renders a plan's creatives at every placement (GET /api/placements, else brand/placements.json) with composer.js in
// headless Chrome, writes one PNG per creative x language x placement and prints the fit check (clipped or
// out-of-safe-area elements). Same flags as render_creatives.mjs; exits 1 when any placement has a fit error.
//
//   node scripts/render_placements.mjs <baseUrl> <outDir> <briefId> [--only MMS:7,PNS:11] [--langs th,en] [--live] [--header "Name: value"]
//                                     [--static app/static]
//
// Mock (default): serve app/static with scripts/serve_static.py; creatives without a scene get the bundled
// fixtures/backgrounds/<concept>.jpg. Live: point it at the deployed app and pass --header with a bearer token.
// --static serves /static/* from a local folder instead of the server, so the deployed plan and scenes render with
// the composer in the working tree before it is deployed.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { extname, join, resolve } from "node:path";

const args = process.argv.slice(2);
const flag = (name, fallback) => (args.includes(name) ? args[args.indexOf(name) + 1] : fallback);
const VALUED = new Set(["--only", "--langs", "--header", "--static"]);
const [BASE, OUT, BRIEF] = args.filter((a, i) => !a.startsWith("--") && !VALUED.has(args[i - 1]));
if (!BASE || !OUT || !BRIEF) {
  console.error("usage: node scripts/render_placements.mjs <baseUrl> <outDir> <briefId> [--only MMS:7,PNS:11] [--langs th,en] [--live] [--header \"Name: value\"]");
  process.exit(2);
}
const LIVE = args.includes("--live");
const ONLY = flag("--only", "") ? flag("--only").split(",") : null;
const LANGS = flag("--langs", "th,en").split(",");
const header = flag("--header", null);
const STATIC = flag("--static", null) ? resolve(flag("--static")) : null;
const MIME = { ".js": "text/javascript", ".json": "application/json", ".css": "text/css", ".html": "text/html", ".png": "image/png", ".jpg": "image/jpeg", ".woff2": "font/woff2", ".ttf": "font/ttf", ".svg": "image/svg+xml" };
const HEADERS = header ? { [header.slice(0, header.indexOf(":")).trim()]: header.slice(header.indexOf(":") + 1).trim() } : {};
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = 9800 + Math.floor(Math.random() * 150);
mkdirSync(OUT, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "render-"))}`,
  "--no-first-run", "--force-color-profile=srgb", "about:blank"], { stdio: "ignore" });
let ws, seq = 0;
const pending = new Map();
const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq;
  pending.set(id, (m) => (m.error ? reject(new Error(`${method}: ${m.error.message}`)) : resolve(m.result)));
  ws.send(JSON.stringify({ id, method, params }));
});

try {
  for (let i = 0; i < 100 && !ws; i++) {
    try {
      const page = (await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).find((t) => t.type === "page");
      ws = new WebSocket(page.webSocketDebuggerUrl);
      await new Promise((r, j) => (ws.addEventListener("open", r), ws.addEventListener("error", j)));
    } catch {
      ws = null;
      await sleep(150);
    }
  }
  ws.addEventListener("message", (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && pending.has(msg.id)) pending.get(msg.id)(msg);
    else if (msg.method === "Fetch.requestPaused") {
      const rel = decodeURIComponent(new URL(msg.params.request.url).pathname.replace(/^\/static\//, ""));
      let body;
      try {
        body = readFileSync(join(STATIC, rel));
      } catch {
        send("Fetch.failRequest", { requestId: msg.params.requestId, errorReason: "FileNotFound" });
        return;
      }
      send("Fetch.fulfillRequest", { requestId: msg.params.requestId, responseCode: 200, body: body.toString("base64"),
        responseHeaders: [{ name: "Content-Type", value: MIME[extname(rel)] ?? "application/octet-stream" }] });
    }
  });
  await send("Page.enable");
  if (header) {
    await send("Network.enable");
    await send("Network.setExtraHTTPHeaders", { headers: HEADERS });
  }
  if (STATIC) await send("Fetch.enable", { patterns: [{ urlPattern: "*/static/*", requestStage: "Request" }] });
  await send("Page.navigate", { url: `${BASE.replace(/\/$/, "")}/${LIVE ? "" : "?mock=1"}#/runs` });
  await sleep(2500);
  const expression = `(async () => {
    const { api, assetUrl } = await import("/static/api.js");
    const { renderBlob, fileName, loadPlacements, placementIssues } = await import("/static/composer.js");
    const { list, safeMargin } = await loadPlacements();
    const plan = await api("GET", "/api/plans/${encodeURIComponent(BRIEF)}");
    const only = ${JSON.stringify(ONLY)};
    const out = [];
    for (const c of plan.creatives) {
      if (only && !only.includes(c.channel + ":" + c.variant)) continue;
      const bg = c.background_path ?? (${LIVE} ? null : "fixtures/" + c.concept + ".jpg");
      for (const lang of ${JSON.stringify(LANGS)}) {
        for (const placement of list) {
          const { blob, report } = await renderBlob(c, lang, { backgroundUrl: assetUrl(bg), placement });
          const data = await new Promise((r) => { const f = new FileReader(); f.onload = () => r(f.result); f.readAsDataURL(blob); });
          out.push({ name: fileName(c, lang, placement), data, issues: placementIssues(report, placement, safeMargin) });
        }
      }
    }
    return out;
  })()`;
  const r = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
  let errors = 0;
  for (const f of r.result.value) {
    writeFileSync(join(OUT, f.name), Buffer.from(f.data.split(",")[1], "base64"));
    const errs = f.issues.filter((i) => i.severity === "error");
    errors += errs.length;
    console.log(`${f.name}${f.issues.length ? "\n  " + f.issues.map((i) => `${i.severity} ${i.rule}: ${i.message}`).join("\n  ") : " ok"}`);
  }
  writeFileSync(join(OUT, "fit_report.json"), JSON.stringify(r.result.value.map(({ name, issues }) => ({ name, issues })), null, 2));
  process.exitCode = errors ? 1 : 0;
} finally {
  chrome.kill();
}
