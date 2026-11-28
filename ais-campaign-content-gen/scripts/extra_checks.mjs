// Screens and keyboard paths the walker does not reach: live-style offer error, arrow keys, J/K, ?, Shift+T, sticky stepper,
// dark primary hover, row hover action, language helper. Usage: node scripts/extra_checks.mjs <baseUrl> <outDir> [staticDir, default app/static]
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [BASE, OUT, STATIC = new URL("../app/static", import.meta.url).pathname] = process.argv.slice(2);
mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const PORT = 9800 + Math.floor(Math.random() * 150);
const chrome = spawn(process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "ais-extra-"))}`, "--no-first-run", "--hide-scrollbars", "--force-color-profile=srgb", "about:blank"], { stdio: "ignore" });
let ws, seq = 0;
const pending = new Map();
const results = [];
const exceptions = [];
let api = null; // live-sim responder: (url) => {status, body}

for (let i = 0; i < 100 && !ws; i++) {
  try {
    const page = (await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).find((t) => t.type === "page");
    if (page) {
      ws = new WebSocket(page.webSocketDebuggerUrl);
      await new Promise((r) => ws.addEventListener("open", r));
    }
  } catch { await sleep(150); }
}
ws.addEventListener("message", (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
  else if (msg.method === "Runtime.exceptionThrown") exceptions.push(msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text);
  else if (msg.method === "Fetch.requestPaused") {
    const r = api(msg.params.request.url);
    if (!r) send("Fetch.continueRequest", { requestId: msg.params.requestId });
    else send("Fetch.fulfillRequest", { requestId: msg.params.requestId, responseCode: r.status, responseHeaders: [{ name: "Content-Type", value: "application/json" }], body: Buffer.from(r.body).toString("base64") });
  }
});
const send = (method, params = {}) => new Promise((res, rej) => {
  const id = ++seq;
  pending.set(id, (msg) => (msg.error ? rej(new Error(`${method}: ${msg.error.message}`)) : res(msg.result)));
  ws.send(JSON.stringify({ id, method, params }));
});
const js = async (fn, ...a) => {
  const r = await send("Runtime.evaluate", { expression: `(${fn})(...${JSON.stringify(a)})`, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
  return r.result.value;
};
const until = async (fn, what, ms = 20000, ...a) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await js(fn, ...a)) return; await sleep(150); }
  throw new Error(`timed out: ${what}`);
};
const check = (ok, what) => results.push(`${ok ? "PASS" : "FAIL"} ${what}`);
const shot = async (name) => {
  await sleep(350);
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(`${OUT}/${name}.png`, Buffer.from(data, "base64"));
};
const KEYS = { Enter: 13, Escape: 27, ArrowRight: 39, ArrowLeft: 37, End: 35, Home: 36, Tab: 9 };
const key = async (k, mods = 0) => {
  const text = k.length === 1 ? k : undefined;
  const code = KEYS[k] ?? k.toUpperCase().charCodeAt(0);
  await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key: k, windowsVirtualKeyCode: code, modifiers: mods, text });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, windowsVirtualKeyCode: code, modifiers: mods });
  await sleep(120);
};
const mouseTo = async (sel) => {
  const p = await js((s) => { const r = document.querySelector(s).getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; }, sel);
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: p.x, y: p.y });
  await sleep(250);
};
const click = async (sel) => {
  const p = await js((s) => { const el = document.querySelector(s); el.scrollIntoView({ block: "center" }); const r = el.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; }, sel);
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x: p.x, y: p.y, button: "left", clickCount: 1 });
  await sleep(200);
};
async function open(path, theme = "light", w = 1440, h = 900) {
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url: `${BASE}/${path}` });
  await until(() => document.readyState === "complete", "load");
  await js((t) => { localStorage.setItem("theme", t); localStorage.setItem("activity", "0"); return true; }, theme);
  await send("Page.reload");
  await until(() => document.readyState === "complete" && !document.querySelector(".loading-page"), "ready");
  await sleep(400);
}

await send("Page.enable");
await send("Runtime.enable");

// A. Live-style: the API answers, but the offer table returns HTTP 500.
const briefs = readFileSync(`${STATIC}/fixtures/briefs.json`, "utf8");
api = (u) => {
  const p = new URL(u).pathname;
  if (!p.startsWith("/api/")) return null;
  if (p === "/api/briefs") return { status: 200, body: briefs };
  if (p === "/api/nbo/offers") return { status: 500, body: "Internal Server Error" };
  if (p === "/api/runs") return { status: 200, body: "[]" };
  return { status: 404, body: '{"detail":"not found"}' };
};
await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/*" }] });
await open("#/new/nbo");
await until(() => document.querySelector(".offer-grid > .empty"), "offer error state");
const err = await js(() => {
  const e = document.querySelector(".offer-grid > .empty"), g = document.querySelector(".offer-grid");
  return { full: Math.abs(e.getBoundingClientRect().width - g.getBoundingClientRect().width) < 2, text: e.textContent, hint: document.querySelector(".action-hint").textContent };
});
check(err.full, "offer error spans the whole grid");
check(err.text.includes("Couldn't load this month's NBO offers") && err.text.includes("HTTP 500") && err.text.includes("Nothing was changed"), `offer error copy: ${err.text}`);
check(err.hint === "Offers failed to load.", `footer hint: ${err.hint}`);
await shot("A_live_offers_error");
await send("Fetch.disable");
api = () => null;

// B. Offer grid arrow keys (mock).
await open("?mock=1#/new/nbo");
await until(() => document.querySelectorAll(".offer-tile:not(.skeleton)").length >= 3, "offer tiles");
await js(() => (document.querySelector(".offer-tile").focus(), true));
await key("ArrowRight");
const off = await js(() => ({ sel: [...document.querySelectorAll(".offer-tile")].findIndex((t) => t.getAttribute("aria-checked") === "true"), focus: document.activeElement.classList.contains("offer-tile") && document.activeElement.getAttribute("aria-checked"), tabs: [...document.querySelectorAll(".offer-tile")].map((t) => t.tabIndex).join(",") }));
check(off.sel === 1 && off.focus === "true", `ArrowRight selects and focuses the second offer (${JSON.stringify(off)})`);
await key("End");
check(await js(() => [...document.querySelectorAll(".offer-tile")].at(-1).getAttribute("aria-checked") === "true"), "End selects the last offer");
await shot("B_offer_keyboard");

// C. Journey strip arrows, plan-check popover, ? sheet, Shift+T (mock).
await open("?mock=1#/c/postpaid-seg3-399/journey");
await until(() => document.querySelector(".device-col canvas"), "journey");
const notice = await js(() => { const n = document.querySelector(".flow-notice"); return n ? Math.round(n.getBoundingClientRect().height + parseFloat(getComputedStyle(n).marginBottom)) : 0; });
const phoneTop = (await js(() => Math.round(document.querySelector(".phone").getBoundingClientRect().top))) - notice;
const bubbleTop = await js(() => Math.round(document.querySelector(".bubble").getBoundingClientRect().top));
check(phoneTop <= 420, `phone top at y=${phoneTop} (was 552), bubble top at y=${bubbleTop}`);
await js(() => (document.querySelector(".strip-stop.on").focus(), true));
await key("ArrowRight");
check(await js(() => document.querySelector(".strip-stop.on").dataset.key === "S2" && document.activeElement.dataset.key === "S2"), "ArrowRight moves to stage D1+5");
await key("End");
check(await js(() => document.querySelector(".strip-stop.on").dataset.key === "S6"), "End moves to the last stage");
await key("Home");
await click(".plan-checks > summary");
await shot("C_journey_plan_popover");
check(await js(() => document.querySelector(".plan-checks").open), "plan-check pill opens its detail");
await click(".plan-checks > summary");
await key("?");
check(await js(() => !!document.querySelector(".sheet")), "? opens the shortcut sheet");
await shot("C_shortcut_sheet");
await key("Escape");
check(await js(() => !document.querySelector(".sheet")), "Escape closes the sheet");
await key("t");
check(await js(() => document.documentElement.dataset.theme === "light"), "t alone no longer flips the theme");
await key("T", 8);
check(await js(() => document.documentElement.dataset.theme === "dark"), "Shift+T switches to dark");
await mouseTo("#primary-action");
const hover = await js(() => getComputedStyle(document.getElementById("primary-action")).backgroundColor);
check(hover === "rgb(255, 255, 255)", `dark primary hover is white (${hover})`);
await shot("C_dark_primary_hover");
await key("T", 8);

// D. Creatives: J/K in the panel, sticky stepper while scrolled, art direction placeholder.
await open("?mock=1#/c/postpaid-seg3-399/creatives");
await until(() => document.querySelectorAll(".tile").length === 20, "wall");
const cols = await js(() => { const r = [...document.querySelectorAll(".wall-group")][1].querySelectorAll(".tile"); return [r.length, Math.round(r[0].getBoundingClientRect().width)]; });
check(cols[1] === 248, `tiles are 248px (${cols.join(" tiles, ")}px)`);
await click(".tile");
await until(() => document.querySelector(".side-panel.open"), "panel");
const t1 = await js(() => document.querySelector(".side-panel h2").textContent);
await key("j");
const t2 = await js(() => [document.querySelector(".side-panel h2").textContent, document.querySelector(".side-panel .eyebrow").textContent, document.querySelectorAll(".side-panel").length]);
check(t1 !== t2[0] && t2[2] === 1, `J moves the editor to the next creative (${t1} -> ${t2[0]}, ${t2[1]})`);
await key("k");
check(await js((t) => document.querySelector(".side-panel h2").textContent === t, t1), "K moves back");
await js(() => (window.scrollTo(0, 700), true));
await sleep(300);
const sticky = await js(() => ({ stepper: Math.round(document.getElementById("stepper").getBoundingClientRect().top), panel: Math.round(document.querySelector(".side-panel").getBoundingClientRect().top), bottom: Math.round(document.getElementById("stepper").getBoundingClientRect().bottom) }));
check(sticky.stepper === 97 && sticky.panel === sticky.bottom, `stepper sticks under the nav and the panel starts below it (${JSON.stringify(sticky)})`);
await shot("D_panel_scrolled_sticky");
await js(() => (document.querySelector("#art-dir").scrollIntoView({ block: "center" }), true));
const ph = await js(() => document.querySelector("#art-dir").placeholder);
check(/^e\.g\. tighter crop on the /.test(ph), `art direction placeholder from the scene: ${ph}`);
await shot("D_panel_art_direction");
await key("Escape");

// E. Campaigns row action on hover only; F. language helper.
await open("?mock=1#/");
await until(() => !document.querySelector(".skeleton-line") && document.querySelectorAll(".table tbody tr").length === 3, "campaigns");
const hidden = await js(() => getComputedStyle(document.querySelector(".row-actions .btn")).opacity);
await mouseTo(".table tbody tr");
const shown = await js(() => getComputedStyle(document.querySelector(".row-actions .btn")).opacity);
check(hidden === "0" && shown === "1", `row action hidden until hover (${hidden} -> ${shown})`);
await shot("E_campaigns_row_hover");
await open("?mock=1#/c/postpaid-seg3-399/facts");
await until(() => document.querySelector(".opt-hint"), "facts");
await js(() => (document.querySelector(".facts-side .panel:last-child").scrollIntoView({ block: "center" }), true));
const before = await js(() => document.querySelector(".opt .opt-hint").textContent);
await click(".chips .chip-toggle:nth-child(3)");
const after = await js(() => document.querySelector(".opt .opt-hint").textContent);
check(before === "Makes 2 files per creative (TH, EN)" && after === "Makes 3 files per creative (TH, EN, Bilingual)", `language helper (${before} -> ${after})`);
await shot("F_facts_languages");

check(!exceptions.length, `no page exceptions ${exceptions.join(" | ")}`);
console.log(results.join("\n"));
chrome.kill();
process.exit(results.some((r) => r.startsWith("FAIL")) ? 1 : 0);
