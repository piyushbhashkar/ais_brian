// Walks Campaign Studio in a private headless Chrome, screenshots every step and fails on any console error.
//
//   node scripts/ui_walk.mjs <baseUrl> <outDir> [--live] [--sizes 1440x900,1280x800] [--themes light,dark] [--brief postpaid-seg3-399]
//                            [--expect-http "<url regex>"] [--header "Name: value"]... [--offer "<NBO offer name>"]
//                            [--real-runs light] [--name "E2E test"]
//
// Mock walk (default): serve app/static so that / is index.html and /static/* are the files, then pass that URL;
// the walker adds ?mock=1 and drives the full flow from fixtures. Live walk (--live): point it at the FastAPI app or the
// deployed Databricks App. --header adds a request header to every request the browser makes (CDP
// Network.setExtraHTTPHeaders), so `--header "Authorization: Bearer $(databricks auth token ...)"` loads a Databricks App
// without the interactive login. Header values are never written to the report, logs or screenshots.
// The live walk in each theme listed in --real-runs (default: the first theme) makes real model runs: drafts a brief from
// the --offer NBO offer, names it --name, fills the USSD and end date, composes, injects a wrong price into one message and
// reverts it, paints every scene of --brief, waits for Brand QA on each, saves the creatives to Unity Catalog, downloads
// the xlsx and zip, then checks Runs, Brand QA on the Deloitte samples and the command palette. The other themes walk the
// same screens on the data those runs left, without starting new model runs. Measurements go to <outDir>/live_results.json.
// --expect-http names failed requests that are the API's own answer (a 404 "no plan yet", offers that need a warehouse);
// Chrome logs those as console errors, so the walker lists them as expected instead of failing. Anything else fails.
// Each walk also checks the shared grid, horizontal overflow, layout shift and WCAG AA contrast of the theme tokens.
// A compose over an existing plan clicks through the replace confirm step. The live walk fails when /api/health counts
// any failed trace export.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = process.argv.slice(2);
const flag = (name, fallback) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : fallback;
};
const flags = (name) => args.flatMap((a, i) => (a === name ? [args[i + 1]] : []));
const VALUED = new Set(["--sizes", "--themes", "--brief", "--expect-http", "--header", "--offer", "--real-runs", "--name"]);
const positional = args.filter((a, i) => !a.startsWith("--") && !VALUED.has(args[i - 1]));
const [BASE, OUT] = positional;
if (!BASE || !OUT) {
  console.error("usage: node scripts/ui_walk.mjs <baseUrl> <outDir> [--live] [--sizes 1440x900,1280x800] [--themes light,dark] [--brief id]");
  process.exit(2);
}
const LIVE = args.includes("--live");
const SIZES = flag("--sizes", LIVE ? "1440x900" : "1440x900,1280x800").split(",").map((s) => s.split("x").map(Number));
const THEMES = flag("--themes", LIVE ? "light" : "light,dark").split(",");
const BRIEF = flag("--brief", "postpaid-seg3-399");
const EXPECT_HTTP = flag("--expect-http", null) ? new RegExp(flag("--expect-http")) : null;
const HEADERS = Object.fromEntries(flags("--header").map((hv) => {
  const i = hv.indexOf(":");
  if (i < 1) throw new Error("--header takes \"Name: value\"");
  return [hv.slice(0, i).trim(), hv.slice(i + 1).trim()];
}));
const OFFER = flag("--offer", "AIS Serenade Emerald");
const REAL_RUNS = flag("--real-runs", THEMES[0]).split(",");
const NAME = flag("--name", "E2E test");
const DOWNLOADS = join(OUT, "downloads");
const results = { started_at: new Date().toISOString(), base: BASE, themes: {} };
const expected = [];
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = 9400 + Math.floor(Math.random() * 400);
const url = (hash) => `${BASE.replace(/\/$/, "")}/${LIVE ? "" : "?mock=1"}${hash}`;
mkdirSync(OUT, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const problems = [];
const report = [];
let ws, seq = 0, label = "";
const pending = new Map();

const profile = mkdtempSync(join(tmpdir(), "ui-walk-"));
const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`, "--no-first-run",
  "--no-default-browser-check", "--hide-scrollbars", "--force-color-profile=srgb", "about:blank"], { stdio: "ignore" });

async function connect() {
  for (let i = 0; i < 100; i++) {
    try {
      const page = (await (await fetch(`http://127.0.0.1:${PORT}/json`)).json()).find((t) => t.type === "page");
      if (page) {
        ws = new WebSocket(page.webSocketDebuggerUrl);
        await new Promise((r, j) => (ws.addEventListener("open", r), ws.addEventListener("error", j)));
        ws.addEventListener("message", (m) => {
          const msg = JSON.parse(m.data);
          if (msg.method === "Fetch.requestPaused") {
            const headers = Object.entries({ ...msg.params.request.headers, ...HEADERS }).map(([name, value]) => ({ name, value }));
            send("Fetch.continueRequest", { requestId: msg.params.requestId, headers }).catch((e) => problems.push(`[${label}] header injection: ${e.message}`));
          } else if (msg.id && pending.has(msg.id)) {
            pending.get(msg.id)(msg);
            pending.delete(msg.id);
          } else if (msg.method === "Runtime.exceptionThrown") {
            problems.push(`[${label}] exception: ${msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text}`);
          } else if (msg.method === "Runtime.consoleAPICalled" && ["error", "warning", "assert"].includes(msg.params.type)) {
            problems.push(`[${label}] console.${msg.params.type}: ${msg.params.args.map((a) => a.value ?? a.description).join(" ")}`);
          } else if (msg.method === "Log.entryAdded" && ["error", "warning"].includes(msg.params.entry.level)) {
            const line = `[${label}] log.${msg.params.entry.level}: ${msg.params.entry.text} ${msg.params.entry.url ?? ""}`;
            if (EXPECT_HTTP && msg.params.entry.source === "network" && EXPECT_HTTP.test(msg.params.entry.url ?? "")) expected.push(line);
            else problems.push(line);
          }
        });
        return;
      }
    } catch {}
    await sleep(150);
  }
  throw new Error("Chrome did not start");
}

const send = (method, params = {}) => new Promise((resolve, reject) => {
  const id = ++seq;
  pending.set(id, (msg) => (msg.error ? reject(new Error(`${method}: ${msg.error.message}`)) : resolve(msg.result)));
  ws.send(JSON.stringify({ id, method, params }));
});

async function js(fn, ...a) {
  const r = await send("Runtime.evaluate", { expression: `(${fn})(...${JSON.stringify(a)})`, awaitPromise: true, returnByValue: true });
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
  return r.result.value;
}

async function until(fn, what, ms = 30000, ...a) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await js(fn, ...a)) return;
    await sleep(200);
  }
  throw new Error(`timed out after ${ms} ms waiting for ${what}`);
}

function check(ok, what) {
  if (!ok) problems.push(`[${label}] check failed: ${what}`);
  return ok;
}

let shotN = 0;
async function shot(name) {
  const ids = await js(() => {
    const out = [];
    const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      const t = n.textContent.trim();
      if (!/[A-Za-z0-9]_[A-Za-z0-9]/.test(t)) continue;
      const el = n.parentElement;
      if (!el || !el.getClientRects().length || el.closest("pre, .path, details:not([open]) > :not(summary), [hidden]")) continue;
      const r = el.getBoundingClientRect();
      if (r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth) continue;
      if (/^[\w.-]+\.(png|jpe?g)$/i.test(t)) continue;
      out.push(t.slice(0, 80));
    }
    return out;
  });
  check(!ids.length, `${name}: underscore ids visible: ${ids.slice(0, 4).join(" | ")}`);
  const bare = await js(() => [...document.querySelectorAll(".issue")].filter((li) => li.querySelector(".issue-rule")?.textContent === li.querySelector(".issue-text b")?.textContent).map((li) => li.textContent.slice(0, 60)));
  check(!bare.length, `${name}: rule ids without a label: ${bare.slice(0, 3).join(" | ")}`);
  await sleep(400);
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  const file = `${OUT}/${label}_${String(++shotN).padStart(2, "0")}_${name}.png`;
  writeFileSync(file, Buffer.from(data, "base64"));
  console.log("shot", file);
}

// Clicks and keys go through Input.dispatch* so the page sees trusted input, as it would from a person
// (layout-shift entries right after real input are excluded from CLS, exactly as in the field).
async function clickAt(sel, text = null) {
  const pt = await js((s, t) => {
    const el = [...document.querySelectorAll(s)].find((x) => t === null || x.textContent.trim().startsWith(t) || x.textContent.includes(t));
    if (!el) return null;
    el.scrollIntoView({ block: "center", inline: "nearest" });
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  }, sel, text);
  if (!pt) throw new Error(`no element ${sel}${text ? ` with text ${text}` : ""}`);
  for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) {
    await send("Input.dispatchMouseEvent", { type, x: pt.x, y: pt.y, button: "left", clickCount: type === "mouseMoved" ? 0 : 1 });
  }
}
const click = (sel) => clickAt(sel);
const clickText = (sel, text) => clickAt(sel, text);
const KEYS = { Enter: 13, Escape: 27 };
async function key(k, mods = 0) {
  const code = KEYS[k] ?? k.toUpperCase().charCodeAt(0);
  const text = k.length === 1 && !mods ? k : undefined;
  await send("Input.dispatchKeyEvent", { type: text ? "keyDown" : "rawKeyDown", key: k, windowsVirtualKeyCode: code, modifiers: mods, text });
  await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, windowsVirtualKeyCode: code, modifiers: mods });
}
const primary = async (labelStart) => {
  await until((t) => {
    const b = document.getElementById("primary-action");
    return b && !b.disabled && (!t || b.textContent.startsWith(t));
  }, `primary action ${labelStart ?? ""}`, 15000, labelStart ?? "");
  await click("#primary-action");
};
const hashIs = (suffix, ms = 20000) => until((s) => location.hash.endsWith(s), `route ${suffix}`, ms, suffix);

// The nav brand, first tab, breadcrumb, first step, page title and action hint must share one left edge.
async function gridCheck(where) {
  const r = await js(() => {
    const left = (sel, pad = 0) => {
      const el = document.querySelector(sel);
      if (!el || !el.offsetParent) return null;
      return Math.round(el.getBoundingClientRect().left + pad);
    };
    const tab = document.querySelector(".tab");
    return {
      brand: left(".brand-mark"), tab: tab ? Math.round(tab.getBoundingClientRect().left + parseFloat(getComputedStyle(tab).paddingLeft)) : null,
      crumbs: left(".crumbs"), step: left(".step-num"), title: left(".page-head h1"), action: left(".action-hint"),
      overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    };
  });
  const edges = Object.entries(r).filter(([k, v]) => k !== "overflow" && v !== null);
  const xs = edges.map(([, v]) => v);
  check(Math.max(...xs) - Math.min(...xs) <= 1, `${where}: left edges differ ${JSON.stringify(Object.fromEntries(edges))}`);
  check(r.overflow <= 0, `${where}: page scrolls sideways by ${r.overflow}px`);
}

async function layoutShift(where) {
  const [cls, shifts] = await js(() => {
    const v = [window.__cls ?? 0, window.__shifts ?? []];
    window.__cls = 0;
    window.__shifts = [];
    return v;
  });
  report.push(`${label} ${where} CLS ${cls.toFixed(4)}${shifts.length ? ` (${shifts.join(" | ")})` : ""}`);
  check(cls < 0.02, `${where}: layout shift ${cls.toFixed(4)} while data arrived`);
}

// WCAG 2.x contrast of the theme tokens, read from the live page so the numbers match what renders.
async function contrastCheck() {
  const pairs = [
    ["text", "bg", 4.5], ["text", "surface", 4.5], ["text", "hover", 4.5],
    ["text-2", "bg", 4.5], ["text-2", "surface", 4.5], ["text-2", "surface-2", 4.5], ["text-2", "hover", 4.5],
    ["text-3", "bg", 4.5], ["text-3", "surface", 4.5], ["text-3", "surface-2", 4.5], ["text-3", "hover", 4.5],
    ["accent", "surface", 4.5], ["accent", "accent-bg", 4.5], ["err-text", "surface", 4.5], ["err-text", "err-bg", 4.5],
    ["warn", "surface", 4.5], ["warn", "warn-bg", 4.5], ["blue", "surface", 4.5], ["inverse", "text", 4.5],
    ["focus", "surface", 3], ["border-strong", "surface", 1.5],
  ];
  const out = await js((ps) => {
    const cs = getComputedStyle(document.documentElement);
    const rgb = (name) => {
      const v = cs.getPropertyValue(`--${name}`).trim();
      const m = /^#([0-9a-f]{6})$/i.exec(v);
      if (!m) return null;
      return [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16));
    };
    const lum = (c) => {
      const [r, g, b] = c.map((x) => {
        const s = x / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    return ps.map(([fg, bg, min]) => {
      const a = rgb(fg), b = rgb(bg);
      if (!a || !b) return { fg, bg, min, ratio: null };
      const [l1, l2] = [lum(a), lum(b)].sort((x, y) => y - x);
      return { fg, bg, min, ratio: Math.round(((l1 + 0.05) / (l2 + 0.05)) * 100) / 100 };
    });
  }, pairs);
  for (const p of out) {
    report.push(`${label} contrast --${p.fg} on --${p.bg}: ${p.ratio ?? "unparsed"} (needs ${p.min})`);
    check(p.ratio !== null && p.ratio >= p.min, `contrast --${p.fg} on --${p.bg} is ${p.ratio}, needs ${p.min}`);
  }
}

// A fresh document every time: a hash-only navigation would keep the previous walk's in-memory state.
async function open(hash) {
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url: url(hash) });
  await until(() => document.readyState === "complete" && !document.querySelector(".loading-page"), `page ${hash}`, 20000);
}

let initScript = null;
async function setup(w, hgt, theme) {
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: hgt, deviceScaleFactor: 1, mobile: false });
  if (initScript) await send("Page.removeScriptToEvaluateOnNewDocument", { identifier: initScript });
  ({ identifier: initScript } = await send("Page.addScriptToEvaluateOnNewDocument", {
    source: `if (location.protocol.startsWith("http")) {
      localStorage.setItem("theme", ${JSON.stringify(theme)}); localStorage.setItem("activity", "0");
      window.__cls = 0; window.__shifts = [];
      new PerformanceObserver((l) => { for (const e of l.getEntries()) if (!e.hadRecentInput) {
        window.__cls += e.value;
        window.__shifts.push(e.value.toFixed(4) + " " + (e.sources ?? []).map((s) => (s.node?.className || s.node?.nodeName || "?") + " y" + Math.round(s.previousRect.y) + "->" + Math.round(s.currentRect.y)).join(", "));
      } }).observe({ type: "layout-shift", buffered: true });
    }`,
  }));
}

// Edits the first message on the stage with `mutate(text)` (returns the broken text, or null if it cannot), checks the
// trust badge turns to an error, then restores the text and checks the error clears. Returns both badges.
async function editAndRevert(persistNote, mutate, what) {
  const before = await js(() => document.querySelector(".device-col .bubble-text, .device-col .notif-body").textContent);
  const meta = () => js(() => document.querySelector(".device-col .sms-count")?.textContent ?? "");
  const metaBefore = await meta();
  const broken = mutate(before);
  if (!check(broken !== null && broken !== before, `first message body has ${what}`)) return null;
  const badge = () => js(() => {
    const b = document.querySelector(".device-col .trust-badge");
    const issues = [...document.querySelectorAll(".device-col .trust-card")][0]?.querySelectorAll(".issue");
    return { cls: b.className, text: b.textContent, issues: [...(issues ?? [])].map((i) => i.textContent.trim()) };
  });
  const edit = (text) => js((t) => {
    const el = document.querySelector(".device-col .bubble-text, .device-col .notif-body");
    el.focus();
    el.textContent = t;
    el.blur();
    return true;
  }, text);
  await edit(broken);
  await until(() => !document.querySelector(".device-col .trust-badge.busy"), "re-check after edit", 30000);
  const flagged = await badge();
  check(flagged.cls.includes("error"), `${persistNote}: ${what} turns the trust badge to an error (badge: ${flagged.text})`);
  const metaEdited = await meta();
  if (/judge \d/.test(metaBefore)) check(metaEdited.includes("judge pending"), `${persistNote}: an edit marks the judge score pending (${metaEdited})`);
  await shot("journey_edit_flagged");
  await edit(before);
  await until(() => !document.querySelector(".device-col .trust-badge.busy"), "re-check after revert", 30000);
  const restored = await badge();
  check(!restored.cls.includes("error"), `${persistNote}: restoring the text clears the error (badge: ${restored.text})`);
  const metaRestored = await meta();
  check(metaRestored === metaBefore, `${persistNote}: restoring the text brings the judge score back (before "${metaBefore}", after "${metaRestored}")`);
  return { flagged, restored, judge: { before: metaBefore, edited: metaEdited, restored: metaRestored } };
}

async function setDate(id, iso) {
  await js((i, v) => {
    const el = document.getElementById(i);
    el.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, v);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.blur();
    return true;
  }, id, iso);
}
const daysFromToday = (n) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
};
const EXPIRED = "Offer ended on 9 Oct 2026 / 9 ต.ค. 2569. Set a new end date to compose.";
const needsText = () => js(() => [...document.querySelectorAll(".needs li")].map((l) => l.textContent));

// A seeded campaign whose offer ended blocks composing until a new end date is set; nothing is composed here.
async function expiredSeed(brief) {
  await open(`#/c/${brief}/facts`);
  await until(() => document.querySelector(".needs h2"), "blocking notice on the seeded campaign");
  const needs = await needsText();
  check(needs.some((t) => t.includes(EXPIRED)), `seeded ${brief} shows "${EXPIRED}" (shows: ${needs.join(" | ")})`);
  check(await js(() => document.getElementById("primary-action").disabled), "facts primary is disabled while the offer has ended");
  await shot("facts_expired");
  await setDate("f-offer_end_date", daysFromToday(30));
  await until(() => document.querySelector(".needs.ok"), "a new end date clears the notice", 5000);
  check(await js(() => !document.getElementById("primary-action").disabled), "a new end date enables composing");
}

const summaryText = () => js(() => document.querySelector(".wall-summary")?.textContent ?? "");
const hintText = () => js(() => document.querySelector(".action-hint")?.textContent ?? "");

// Creatives with no Brand QA result in this session are counted as unchecked, and the launch pack will not save them.
async function uncheckedCreatives(brief) {
  await open(`#/c/${brief}/creatives`);
  await until(() => document.querySelectorAll(".tile").length > 0, "creative tiles");
  const n = await js(() => document.querySelectorAll(".tile").length);
  const sum = await summaryText(), hint = await hintText();
  check(sum.includes(`0 of ${n} checked`), `a fresh session shows 0 of ${n} checked (${sum})`);
  check(!/passed Brand QA|text checked/.test(hint), `the hint claims no checks that never ran (${hint})`);
  check(await js(() => [...document.querySelectorAll(".tile")].every((t) => t.dataset.state !== "idle")), "arriving on Creatives queues a scene for every unpainted creative");
  check(await js(() => [...document.querySelectorAll('.tile[data-scene="none"]')].every((t) => t.querySelector(".tile-placeholder").style.display === "flex" && t.querySelector("canvas").style.visibility === "hidden")),
    "an unpainted tile shows the scene placeholder, never the composed layout");
  await shot("creatives_unchecked");
  await primary("Build launch pack");
  await hashIs("/launch");
  await until(() => document.querySelector(".manifest"), "manifest");
  check(await js(() => document.getElementById("primary-action").disabled), "Save to Unity Catalog is locked while creatives are unchecked");
  const why = await hintText();
  check(why.includes(`Save unlocks when all ${n}`), `the launch pack says why saving is locked (${why})`);
  check(await js(() => !!document.querySelector(".unchecked") && !document.querySelector(".blockers")), "unchecked creatives are listed apart from errors");
  await until(() => !/Brand QA|Save unlocks/.test(document.querySelector(".action-hint")?.textContent ?? ""), "Launch reads back the unchecked creatives itself, no trip to Creatives", 60000);
  await shot("launch_unchecked");
  return n;
}

const dropVat = (text) => {
  const vat = text.includes("(ไม่รวม VAT)") ? "(ไม่รวม VAT)" : text.includes("(รวม VAT)") ? "(รวม VAT)" : null;
  return vat ? text.replaceAll(vat, "") : null;
};

async function mockWalk() {
  await open("#/");
  await until(() => document.querySelectorAll(".table tbody tr.clickable").length === 3, "three seeded campaigns");
  check(await js(() => document.getElementById("trace-chip").hidden), "no trace chip while exports are healthy");
  await until(() => !document.querySelector(".skeleton-line"), "plan checks in the campaign table");
  await gridCheck("campaigns");
  await layoutShift("campaigns");
  await shot("campaigns");

  await click('a.btn[href="#/new"]');
  await until(() => document.querySelector(".describe-card"), "describe card");
  await shot("offer");
  check(await js(() => !document.querySelector(".offer-grid")), "Describe a campaign shows no NBO offer grid");
  await clickText(".describe-card .btn", "Draft from description");
  await until(() => document.querySelector(".describe-status")?.textContent === "Describe the campaign first.", "empty-description message");
  check(await js(() => location.hash.endsWith("/new")), "an empty description stays on the Offer step");
  await click(".describe-input");
  await send("Input.insertText", { text: "Upsell 5G Max Speed 399 to heavy-data postpaid customers, ends 31 Dec." });
  await clickText(".describe-card .btn", "Draft from description");
  await hashIs("/facts");
  await until(() => document.querySelector(".needs h2"), "missing facts banner after free-form draft");
  check((await needsText()).some((t) => /USSD/i.test(t)), "the free-form draft's Facts blocker lists USSD");
  await open("#/");
  await click('a.btn.secondary[href="#/new/nbo"]');
  await until(() => document.querySelectorAll(".offer-tile:not(.skeleton)").length > 0, "NBO offer tiles");
  check(await js(() => !document.querySelector(".describe-card")), "Use a ranked NBO offer shows no describe card");
  await clickText(".offer-tile", "5G Max Speed 399");
  await primary("Draft campaign from offer");
  await hashIs("/facts");
  await until(() => document.querySelector(".needs h2"), "missing facts banner");
  check(await js(() => document.getElementById("primary-action").disabled), "facts primary is disabled while USSD and end date are missing");
  await gridCheck("facts");
  await layoutShift("facts");
  await shot("facts_missing");
  const draftNeeds = await needsText();
  check(draftNeeds.some((t) => t.includes(EXPIRED)), `an NBO draft with an ended offer shows "${EXPIRED}" (shows: ${draftNeeds.join(" | ")})`);
  check(await js(() => document.querySelector(".fact .btn")?.hidden !== false), "an ended offer cannot be confirmed as correct");
  await click("#f-ussd");
  await send("Input.insertText", { text: "*788*1061#" });
  await setDate("f-offer_end_date", daysFromToday(30));
  await until(() => document.querySelector(".needs.ok"), "facts complete");
  await primary("Lock facts");
  await hashIs("/compose");
  await until(() => [...document.querySelectorAll(".meta")].some((m) => /Written\s*([4-9]|1\d) of/.test(m.textContent)), "4+ messages written", 30000);
  check(await js(() => document.querySelectorAll('.sp-chan[data-state="written"]').length >= 4), "stage chips light up as messages land");
  await gridCheck("compose");
  await shot("compose_running");
  await until(() => document.querySelector('.phase[data-state="current"] .phase-label')?.textContent === "Independent judge", "judge phase", 30000);
  await shot("compose_judging");
  await until(() => document.getElementById("primary-action")?.textContent.startsWith("Review the journey"), "plan ready", 40000);
  await click("#primary-action");
  await hashIs("/journey", 40000);
  await until(() => document.querySelector(".device-col canvas"), "device previews");
  check(await js(() => document.querySelectorAll(".plan-checks").length === 1), "PLAN report shown once at the top of Journey");
  await gridCheck("journey");
  await layoutShift("journey");
  await shot("journey");
  await editAndRevert("mock", dropVat, "a VAT phrase to remove");
  await clickText(".seg button", "English");
  await shot("journey_en");
  await clickText(".seg button", "ไทย");

  await primary("Generate ");
  await hashIs("/creatives");
  await sleep(1500);
  await shot("creatives_painting");
  await until(() => document.querySelectorAll('.tile[data-state="done"]').length === document.querySelectorAll(".tile").length, "every scene painted", 120000);
  await until(() => !document.querySelector(".tile-qa.busy"), "Brand QA on every tile", 60000);
  const tilesN = await js(() => document.querySelectorAll(".tile").length);
  check((await summaryText()).includes(`${tilesN} of ${tilesN} checked`), `every creative checked after painting (${await summaryText()})`);
  check((await hintText()) === `Every creative is painted and all ${tilesN} passed Brand QA.`, `the all-checked hint appears only once every check passed (${await hintText()})`);
  const raw = await js(() => [...document.querySelectorAll(".placard-concept, .placard-meta")].map((e) => e.textContent).filter((t) => /_/.test(t)));
  check(!raw.length, `creative labels are human, found raw ids: ${raw.slice(0, 3).join(" | ")}`);
  await gridCheck("creatives");
  await layoutShift("creatives");
  await shot("creatives");
  await click(".tile");
  await until(() => document.querySelector(".side-panel.open .trust-badge.pass, .side-panel.open .trust-badge.error"), "panel QA result", 20000);
  const opts = await js(() => [...document.querySelectorAll(".side-panel select option")].map((o) => o.textContent).filter((t) => /_/.test(t)));
  check(!opts.length, `template and theme options are human, found ${opts.join(", ")}`);
  await shot("creative_panel");
  await key("Escape");
  await sleep(400);

  await primary("Build launch pack");
  await hashIs("/launch");
  await until(() => document.querySelector(".manifest"), "manifest");
  check(await js(() => document.getElementById("primary-action").disabled), "Save to Unity Catalog stays locked until the campaign is approved");
  await js(() => { location.hash = location.hash.replace(/\/launch$/, "/review"); });
  await hashIs("/review");
  await primary("Approve");
  await until(() => /Approved/.test(document.getElementById("primary-action")?.textContent ?? "") || /launch pack/i.test(document.getElementById("primary-action")?.textContent ?? ""), "approval recorded", 20000);
  await js(() => { location.hash = location.hash.replace(/\/review$/, "/launch"); });
  await hashIs("/launch");
  await until(() => document.querySelector(".manifest"), "manifest after approval");
  check(await js(() => !document.getElementById("primary-action").disabled), "Save to Unity Catalog is open once the campaign is approved and every creative passed Brand QA");
  await gridCheck("launch");
  await layoutShift("launch");
  await shot("launch");

  await key("a");
  await until(() => document.querySelectorAll("#activity .act-item:not(.skeleton-row)").length >= 3, "campaign activity rows", 10000);
  await shot("activity");
  await key("a");

  await key("k", 4);
  await until(() => document.querySelector(".palette"), "command palette");
  await until(() => [...document.querySelectorAll(".palette-item")].some((i) => i.textContent.startsWith("Draft from")), "offers in the palette", 10000);
  const groups = await js(() => [...new Set([...document.querySelectorAll(".palette-group")].map((g) => g.textContent))]);
  for (const g of ["Go to step", "Open campaign", "New campaign", "View", "Go to page"]) check(groups.includes(g), `palette lists "${g}"`);
  await shot("palette");
  await js(() => {
    const i = document.querySelector(".palette-input");
    i.value = "journey";
    i.dispatchEvent(new Event("input"));
    return true;
  });
  await shot("palette_filtered");
  await key("Enter");
  await hashIs("/journey");
  await key("3");
  await hashIs("/compose");

  await key("r");
  await hashIs("#/runs");
  // A collapsed group row stands for its ×N runs, so count runs, not rows.
  await until(() => [...document.querySelectorAll(".runs-table tbody tr:not(.run-child)")].reduce((n, t) => n + Number(t.querySelector(".run-count")?.textContent.slice(1) || 1), 0) >= 20, "runs from GET /api/runs", 10000);
  if (await js(() => !!document.querySelector(".table-more button"))) await click(".table-more button");
  check(await js(() => document.querySelector(".runs-table").textContent.includes(" in · ")), "runs show token usage from the server log");
  const dupes = await js(() => {
    const ids = [...document.querySelectorAll('.runs-table tr.run-row[data-focus^="r-"]')].map((e) => e.dataset.focus);
    return ids.filter((x, i) => ids.indexOf(x) !== i);
  });
  check(!dupes.length, `each run is listed once (session and server rows merged), duplicates: ${dupes.join(", ")}`);
  await gridCheck("runs");
  await layoutShift("runs");
  await shot("runs");

  await open("#/c/postpaid-seg2-fixxy499/journey");
  await until(() => document.querySelector(".device-col canvas"), "Segment 2 journey from its own fixture");
  check(await js(() => document.querySelector(".crumbs .crumb-seg").textContent.startsWith("Segment 2")), "Segment 2 breadcrumb");
  await layoutShift("seg2 journey");
  await shot("seg2_journey");
  await key("a");
  await until(() => document.querySelectorAll("#activity .act-item:not(.skeleton-row)").length >= 1, "Segment 2 activity from the generation log", 10000);
  check(await js(() => {
    const items = [...document.querySelectorAll("#activity .act-item")];
    return items.length === 1 && items[0].textContent.includes("Comm plan") && items[0].textContent.includes(" in · ");
  }), "Segment 2 activity shows only its own logged compose run, with token usage");
  await shot("seg2_activity");
  await key("a");

  await open("#/qa");
  await clickText("button", "Check sample creatives");
  await until(() => document.querySelector(".qa-table"), "sample QA table", 20000);
  await sampleCount();
  await gridCheck("qa");
  await shot("brand_qa");

  await expiredSeed("postpaid-seg3-399");
  const n = await uncheckedCreatives("postpaid-seg3-399");
  await js(() => { location.hash = location.hash.replace(/\/launch$/, "/creatives"); });
  await hashIs("/creatives");
  await until((k) => document.querySelector(".wall-summary")?.textContent.includes(`${k} of ${k} checked`), "the checks Launch ran show on Creatives", 60000, n);
  await until(() => [...document.querySelectorAll(".tile")].every((t) => t.dataset.scene === "painted"), "auto-started scenes land", 120000);
  await primary("Build launch pack");
  await hashIs("/launch");
  await until(() => document.querySelector(".manifest"), "manifest");
  check(await js(() => !document.getElementById("primary-action").disabled && !document.querySelector(".unchecked")), "running the remaining checks unlocks Save to Unity Catalog");
  await contrastCheck();
  await replaceRefusedByServer("postpaid-seg2-fixxy499");
  await replaceConfirm("postpaid-seg3-399");
  await traceChip();
}

const composeHead = () => js(() => document.querySelector(".deploy h2")?.textContent ?? "");
const generateRuns = (b) => js(async (id) => (await import("/static/store.js")).store.runs.filter((r) => r.kind === "generate_plan" && r.briefId === id).length, b);
const metaValue = (k) => js((key) => [...document.querySelectorAll(".meta")].find((m) => m.querySelector(".meta-k")?.textContent === key)?.querySelector(".meta-v")?.textContent ?? null, k);

// Composing over an existing plan stops at a confirm step that names what is replaced; only the confirm sends replace.
async function replaceConfirm(brief) {
  await open(`#/c/${brief}/compose`);
  await until(() => document.querySelector(".deploy h2")?.textContent === "Last run", "compose idle on an existing plan");
  const [msgs, creatives] = [await metaValue("Messages"), await metaValue("Creatives")];
  const runs0 = await generateRuns(brief);
  await clickText(".action-buttons .btn.secondary", "Compose again");
  await until(() => document.querySelector(".deploy h2")?.textContent === "Replace the current plan?", "replace confirm step", 10000);
  const label = await js(() => document.getElementById("primary-action").textContent);
  check(label.startsWith(`Replace ${msgs} messages and ${creatives} creatives`), `confirm names what is replaced (${label}; plan has ${msgs} messages, ${creatives} creatives)`);
  check(await metaValue("Messages replaced") === msgs && await metaValue("Creatives replaced") === creatives, "confirm figures match the plan");
  check(await generateRuns(brief) === runs0, "the confirm step starts no run");
  await gridCheck("compose confirm");
  await layoutShift("compose confirm");
  await shot("compose_replace_confirm");
  await clickText(".action-buttons .btn.secondary", "Keep current plan");
  await until(() => document.querySelector(".deploy h2")?.textContent === "Last run", "keeping the plan returns to the last run", 5000);
  check(await generateRuns(brief) === runs0, "keeping the plan starts no run");
  await clickText(".action-buttons .btn.secondary", "Compose again");
  await until(() => document.querySelector(".deploy h2")?.textContent === "Replace the current plan?", "replace confirm step again", 10000);
  await primary("Replace ");
  await until(() => document.querySelector(".deploy h2")?.textContent === "Compose run", "the confirmed replace starts a run", 10000);
  check(await generateRuns(brief) === runs0 + 1, "the confirmed replace starts one run (the mock refuses it without replace)");
  await until(() => document.getElementById("primary-action")?.textContent.startsWith("Review the journey"), "plan ready", 40000);
  await click("#primary-action");
  await hashIs("/journey", 40000);
}

// A plan saved elsewhere after this page loaded: the server's 409 lands on the same confirm step, and is not listed as a run.
async function replaceRefusedByServer(brief) {
  await open(`#/c/${brief}/journey`);
  await until(() => document.querySelector(".device-col canvas"), `${brief} journey`);
  const out = await js(async (id) => {
    const m = await import("/static/store.js");
    const plan = m.store.plans.get(id);
    m.store.plans.set(id, null);
    await m.startCompose(m.store.briefs.get(id));
    const job = m.store.compose.get(id);
    const res = { status: job.status, replaces: job.replaces, messages: plan.messages.length, creatives: plan.creatives.length, errors: m.store.runs.filter((r) => r.briefId === id && r.status === "error").length };
    m.store.plans.set(id, plan);
    m.cancelReplace(id);
    return res;
  }, brief);
  check(out.status === "confirm" && out.replaces.messages === out.messages && out.replaces.creatives === out.creatives, `a 409 opens the confirm step with the server's counts (${JSON.stringify(out)})`);
  check(out.errors === 0, "a refused generate is not listed as a failed run");
}

// /api/health reporting failed trace exports puts a warning chip in the nav.
async function traceChip() {
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url: `${BASE.replace(/\/$/, "")}/?mock=1&trace_errors=3#/` });
  await until(() => document.getElementById("trace-chip")?.hidden === false, "trace chip from /api/health", 10000);
  const chip = await js(() => {
    const el = document.getElementById("trace-chip"), r = el.getBoundingClientRect(), s = document.querySelector(".search-btn").getBoundingClientRect(), nav = document.querySelector(".nav").getBoundingClientRect();
    return { text: el.textContent, title: el.title, inNav: r.top >= nav.top && r.bottom <= nav.bottom, clear: r.right <= s.left };
  });
  check(chip.text === "Trace export failing" && chip.title.startsWith("3 failed trace exports"), `trace chip text (${chip.text} | ${chip.title})`);
  check(chip.inNav && chip.clear, `trace chip sits in the nav left of search (${JSON.stringify(chip)})`);
  await shot("nav_trace_chip");
}

// The summary counts exactly the rows the check returned.
async function sampleCount() {
  const [total, rows] = await js(() => [document.querySelector(".qa-total")?.textContent ?? "", document.querySelectorAll(".qa-table tbody tr").length]);
  check(new RegExp(`^${rows} (prepaid|postpaid) samples? checked · \\d+ with errors · \\d+ notes?$`).test(total), `sample summary matches the ${rows} rows checked (${total})`);
  check(!/\b1 (errors|notes|issues)\b/.test(await js(() => document.querySelector(".qa-results").textContent)), "Brand QA counts are singular for one");
  return total;
}

const elapsedS = (t0) => Math.round((Date.now() - t0) / 100) / 10;

async function waitDownload(prefix, ms = 120000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    const f = readdirSync(DOWNLOADS).find((n) => n.startsWith(prefix) && !n.endsWith(".crdownload"));
    if (f && statSync(join(DOWNLOADS, f)).size > 0) return join(DOWNLOADS, f);
    await sleep(300);
  }
  throw new Error(`timed out after ${ms} ms waiting for the ${prefix} download`);
}

async function campaignsPage() {
  await open("#/");
  await until(() => document.querySelectorAll(".table tbody tr.clickable").length >= 3, "campaigns from GET /api/briefs", 30000);
  await until(() => !document.querySelector(".skeleton-line"), "plan checks in the campaign table", 60000);
  await gridCheck("campaigns");
  await shot("campaigns");
}

async function offersPage(r) {
  await click('a.btn.secondary[href="#/new/nbo"]');
  await until(() => document.querySelectorAll(".offer-tile:not(.skeleton)").length > 0 || document.querySelector(".offer-grid .empty"), "NBO offers from the curated tables", 90000);
  const shown = await js(() => [...document.querySelectorAll(".offer-tile:not(.skeleton) .offer-name")].map((e) => e.textContent));
  const api = await js(async () => (await (await fetch("/api/nbo/offers?limit=50")).json()).map((o) => o.offering_name));
  check(shown.length > 0 && shown.length === api.length && shown.every((n, i) => n === api[i]), `offer tiles match GET /api/nbo/offers (${shown.length} tiles, ${api.length} rows)`);
  r.offers = shown.length;
  await gridCheck("offer");
  await shot("offers");
}

async function draftAndFill(r) {
  await clickText(".offer-tile", OFFER);
  await primary("Draft campaign from offer");
  const t0 = Date.now();
  await until(() => document.querySelector(".offer-progress"), "draft progress on the tile", 15000);
  await shot("offer_drafting");
  await hashIs("/facts", 240000);
  r.draft_s = elapsedS(t0);
  const id = decodeURIComponent(await js(() => location.hash.split("/")[2]));
  r.e2e_brief_id = id;
  await until(() => document.querySelector(".needs h2"), "missing facts banner");
  const needs = await js(() => [...document.querySelectorAll(".needs li b")].map((b) => b.textContent));
  check(needs.includes("USSD code") && needs.includes("End date"), `NBO draft asks for the USSD code and end date (asks for: ${needs.join(", ")})`);
  check(await js(() => document.getElementById("primary-action").disabled), "facts primary is disabled while USSD and end date are missing");
  await shot("facts_missing");
  await open(`#/c/${encodeURIComponent(id)}/facts`);
  await until(() => document.querySelector(".needs h2") || document.querySelector(".empty h2"), "facts after reload", 30000);
  check(await js(() => !!document.querySelector(".needs h2")), `the drafted brief ${id} reloads from the server (${await js(() => document.querySelector(".empty h2")?.textContent ?? "facts shown")})`);
  check(await js(async (bid) => (await (await fetch(`/api/briefs/${encodeURIComponent(bid)}`)).json()).status === "draft", id), "GET /api/briefs returns the draft with status draft");
  // The Facts step has no campaign name field, so the walker names the draft through POST /api/briefs and reloads,
  // which also proves a saved draft survives a refresh.
  const name = `${NAME} ${new Date().toISOString().slice(0, 16).replace("T", " ")} ${OFFER}`;
  r.e2e_campaign_name = name;
  await js(async (bid, nm) => {
    const b = (await import("/static/store.js")).store.briefs.get(bid);
    const res = await fetch("/api/briefs", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...b, campaign_name: nm }) });
    if (!res.ok) throw new Error(`POST /api/briefs ${res.status}`);
    return true;
  }, id, name);
  await open(`#/c/${encodeURIComponent(id)}/facts`);
  await until(() => document.querySelector(".needs h2"), "missing facts banner after reload");
  await click("#f-ussd");
  await send("Input.insertText", { text: "*788*1061#" });
  const end = await js(() => {
    const launch = new Date(document.getElementById("f-launch_date").value);
    launch.setDate(launch.getDate() + 30);
    const v = launch.toISOString().slice(0, 10);
    const el = document.getElementById("f-offer_end_date");
    el.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, v);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.blur();
    return v;
  });
  r.e2e_end_date = end;
  await until(() => document.querySelector(".needs.ok"), "facts complete after USSD and end date", 10000);
  check(!(await js(() => document.querySelector(".needs")?.textContent ?? "")).includes("Offer ended"), "a future end date shows no ended-offer notice");
  const dual = await js(() => document.querySelector(".dual-date").textContent);
  check(/\d{1,2} \S+ 25\d\d/.test(dual), `end date shows the Buddhist Era date too (${dual})`);
  await gridCheck("facts");
  await shot("facts_filled");
  return id;
}

async function composeRun(r) {
  await primary("Lock facts");
  const t0 = Date.now();
  await hashIs("/compose");
  const seen = [];
  while (!(await js(() => !!document.querySelector(".summary:not(.pending)") || location.hash.endsWith("/journey")))) {
    if (Date.now() - t0 > 900000) throw new Error("compose did not finish in 15 minutes");
    if ((await composeHead()) === "Replace the current plan?") {
      r.replaced = await js(() => document.getElementById("primary-action").textContent);
      await shot("compose_replace_confirm");
      await primary("Replace ");
    }
    const w = await js(() => [...document.querySelectorAll(".meta")].find((m) => m.querySelector(".meta-k")?.textContent === "Written")?.querySelector(".meta-v")?.textContent ?? null);
    if (w && w !== seen.at(-1)) {
      seen.push(w);
      console.log(`compose ${elapsedS(t0)}s written ${w}`);
      if (seen.length === 2) await shot("compose_writing");
    }
    const err = await js(() => document.querySelector(".deploy .pill")?.textContent ?? "");
    if (/error/i.test(err)) throw new Error(`compose run failed: ${await js(() => document.getElementById("primary-action")?.closest("footer, div")?.textContent ?? "")}`);
    await sleep(1000);
  }
  r.compose_s = elapsedS(t0);
  r.compose_ui_elapsed = await js(() => document.querySelector(".summary-title p")?.textContent ?? null);
  r.compose_counters = seen;
  const nums = seen.map((x) => Number(x.split(" of ")[0]));
  check(nums.length >= 2 && nums.some((n, i) => i && n > nums[i - 1]), `progress counter moved during compose (${seen.join(" -> ")})`);
  r.compose_summary = await js(() => document.querySelector(".summary-figs")?.textContent ?? null);
  await shot("compose_done");
  await until(() => document.getElementById("primary-action")?.textContent.startsWith("Review the journey"), "plan ready", 30000);
  await click("#primary-action");
  await hashIs("/journey", 30000);
}

async function journeyEdit(r) {
  await until(() => document.querySelector(".device-col canvas, .device-col .bubble-text"), "device previews", 30000);
  check(await js(() => document.querySelectorAll(".plan-checks").length === 1), "PLAN report shown once at the top of Journey");
  await gridCheck("journey");
  await shot("journey");
  const price = await js(async (bid) => (await (await fetch(`/api/briefs/${encodeURIComponent(bid)}`)).json()).offer.target_price_thb, decodeURIComponent(await js(() => location.hash.split("/")[2])));
  const p = String(Math.round(price));
  const wrong = String(Math.round(price) - 40);
  const out = await editAndRevert("live PUT", (t) => (new RegExp(`(^|\\D)${p}(\\D|$)`).test(t) ? t.replace(new RegExp(`(^|\\D)${p}(\\D|$)`), `$1${wrong}$2`) : null), `the price ${p} to change to ${wrong}`);
  if (out) {
    r.journey_edit = { price: p, injected: wrong, flagged: out.flagged.text, flagged_issues: out.flagged.issues, restored: out.restored.text };
    check(out.flagged.issues.some((i) => i.includes(wrong)), `the error names the injected price ${wrong} (${out.flagged.issues.join(" | ")})`);
  }
  await shot("journey_reverted");
  await clickText(".head-tools .seg button", "English");
  await shot("journey_en");
  await clickText(".head-tools .seg button", "ไทย");
}

async function creativesRun(r, real) {
  if (!real) await open(`#/c/${BRIEF}/creatives`);
  else {
    await open(`#/c/${BRIEF}/journey`);
    await until(() => document.querySelector(".device-col"), `${BRIEF} journey`, 30000);
    r.journey_primary = await js(() => document.getElementById("primary-action")?.textContent ?? "");
    await primary(null);
  }
  const t0 = Date.now();
  await hashIs("/creatives");
  await until(() => document.querySelectorAll(".tile").length > 0, "creative tiles", 30000);
  const total = await js(() => document.querySelectorAll(".tile").length);
  r.tiles = total;
  check(total === 20, `${BRIEF} wall has 20 creatives (found ${total})`);
  if (!real) {
    check(await js(() => [...document.querySelectorAll(".tile")].every((t) => t.dataset.state === "done")), "every scene from the real run is painted");
    const drawn = () => {
      const probe = document.createElement("canvas");
      probe.width = probe.height = 1;
      const pc = probe.getContext("2d", { willReadFrequently: true });
      return [...document.querySelectorAll(".tile canvas")].filter((cv) => {
        pc.clearRect(0, 0, 1, 1);
        pc.drawImage(cv, cv.width / 2, cv.height / 2, 1, 1, 0, 0, 1, 1);
        return pc.getImageData(0, 0, 1, 1).data[3] > 0;
      }).length;
    };
    const t1 = Date.now();
    let drawnCount = await js(drawn);
    while (drawnCount < total && Date.now() - t1 < 60000) {
      await new Promise((ok) => setTimeout(ok, 1000));
      drawnCount = await js(drawn);
    }
    check(drawnCount === total, `every tile canvas has pixels (${drawnCount} of ${total})`);
    await gridCheck("creatives");
    await shot("creatives");
    return;
  }
  // "Generate all visuals" queues only creatives without a scene (once all are painted the button reads "Open the
  // creatives"); repaint the rest from their panels so every one of the 20 is painted by this run.
  const painted = await js(() => [...document.querySelectorAll(".tile")].map((t, i) => (t.dataset.state === "done" ? i : -1)).filter((i) => i >= 0));
  r.repainted_from_panel = painted.length;
  for (const i of painted) {
    const aria = await js((n) => document.querySelectorAll(".tile")[n].getAttribute("aria-label"), i);
    await click(`.tile[aria-label="${aria}"]`);
    await until((a) => document.querySelector(".side-panel.open")?.getAttribute("aria-label") === `Edit ${a.replace(/\. Open editor$/, "")}`, `panel for ${aria}`, 5000, aria);
    await until(() => Math.abs(document.querySelector(".side-panel.open").getBoundingClientRect().right - innerWidth) < 1 && !document.getAnimations().some((a) => a.playState === "running" && a.effect?.target?.closest?.(".side-panel")), "panel slid in", 5000);
    await clickText(".side-panel.open button", "Repaint scene");
    await until((n) => ["queued", "painting"].includes(document.querySelectorAll(".tile")[n].dataset.state), `repaint queued for ${aria}`, 5000, i);
    await key("Escape");
    await until(() => !document.querySelector(".side-panel"), "panel closed", 5000);
  }
  await sleep(3000);
  await shot("creatives_painting");
  let last = -1;
  for (;;) {
    const st = await js(() => [...document.querySelectorAll(".tile")].map((t) => t.dataset.state));
    const done = st.filter((x) => x === "done").length, failed = st.filter((x) => x === "error").length;
    if (done !== last) console.log(`paint ${elapsedS(t0)}s ${done}/${st.length} done, ${failed} failed`);
    last = done;
    if (done + failed === st.length && !st.some((x) => x === "queued" || x === "painting")) {
      r.paint_failed = failed;
      check(!failed, `every scene painted (${failed} failed: ${await js(() => [...document.querySelectorAll('.tile[data-state="error"] .veil-text')].map((e) => e.textContent).join(" | "))})`);
      break;
    }
    if (Date.now() - t0 > 1800000) throw new Error("scenes did not finish painting in 30 minutes");
    await sleep(2000);
  }
  r.paint_all_s = elapsedS(t0);
  await until(() => {
    const t = [...document.querySelectorAll(".tile")];
    return t.every((x) => x.querySelector(".tile-qa.pass, .tile-qa.error"));
  }, "Brand QA result on every tile", 900000);
  r.paint_and_qa_s = elapsedS(t0);
  const qa = await js(async () => {
    const s = (await import("/static/store.js")).store;
    return [...s.qa.entries()].map(([id, q]) => ({ id, status: q.status, findings: q.findings.map((f) => ({ file: f.file_name, language: f.language, passed: f.report.passed, issues: f.report.issues })) }));
  });
  writeFileSync(join(OUT, `${label}_ui_brand_qa.json`), JSON.stringify(qa, null, 2));
  r.wall_summary = await summaryText();
  check(r.wall_summary.includes(`${total} of ${total} checked`), `the wall counts every creative as checked (${r.wall_summary})`);
  const chips = await js(() => [...document.querySelectorAll(".tile-qa")].map((c) => c.className));
  r.ui_qa = { tiles: chips.length, pass: chips.filter((c) => c.includes("pass")).length, error: chips.filter((c) => c.includes("error")).length,
    files: qa.flatMap((q) => q.findings).length, file_errors: qa.flatMap((q) => q.findings).filter((f) => f.issues.some((i) => i.severity === "error")).length };
  check(r.ui_qa.error === 0, `Brand QA passes on every creative (${r.ui_qa.error} with issues, see ${label}_ui_brand_qa.json)`);
  await gridCheck("creatives");
  await shot("creatives_th");
  await clickText(".head-tools .seg button", "English");
  await sleep(1500);
  await shot("creatives_en");
  await clickText(".head-tools .seg button", "ไทย");
  await click(".tile");
  await until(() => document.querySelector(".side-panel.open .panel-qa .trust-badge"), "panel Brand QA result", 20000);
  await shot("creative_panel");
  await key("Escape");
  await sleep(400);
}

async function launchPack(r, real) {
  await primary("Build launch pack");
  await hashIs("/launch");
  await until(() => document.querySelector(".manifest"), "manifest", 30000);
  const blockers = await js(() => [...document.querySelectorAll(".blockers li")].map((l) => l.textContent));
  check(!blockers.length, `launch pack has no blocking errors (${blockers.join(" | ")})`);
  r.manifest = await js(() => [...document.querySelectorAll(".mf-row")].map((x) => `${x.querySelector("dt").textContent}: ${x.querySelector("dd").textContent}`));
  await gridCheck("launch");
  await shot("launch");
  if (!real) {
    // A fresh document has no Brand QA results, so the walk on the data the real runs left must find saving locked.
    r.launch_hint = await hintText();
    check(await js(() => document.getElementById("primary-action").disabled), "Save to Unity Catalog is locked in a session that checked nothing");
    check(/Save unlocks when all \d+|Brand QA is reading back/.test(r.launch_hint), `the launch pack says why saving is locked (${r.launch_hint})`);
    return;
  }
  check(r.manifest.some((x) => /^On-image checks: 20 of 20/.test(x)), `manifest counts 20 of 20 creatives checked (${r.manifest.join(" | ")})`);
  rmSync(DOWNLOADS, { recursive: true, force: true });
  mkdirSync(DOWNLOADS, { recursive: true });
  await send("Browser.setDownloadBehavior", { behavior: "allow", downloadPath: DOWNLOADS });
  await clickText(".export-row a.btn", "Download .xlsx");
  r.xlsx = await waitDownload(`${BRIEF}_comm_plan`);
  await clickText(".export-row button.btn", "Download all");
  r.zip = await waitDownload(`${BRIEF}_creatives`, 300000);
  await until(() => /Zip with \d+ PNGs/.test(document.querySelector(".export-status")?.textContent ?? ""), "zip status", 30000);
  const t0 = Date.now();
  await primary("Save creatives to Unity Catalog");
  await until(() => document.querySelector(".export-status .ok, .export-status .field-error")?.textContent.startsWith("Saved") || !!document.querySelector(".export-status .field-error"), "save to Unity Catalog", 600000);
  r.save_uc_s = elapsedS(t0);
  r.save_uc = await js(() => document.querySelector(".export-status").textContent);
  check(/^Saved 40 PNGs/.test(r.save_uc), `all 40 PNGs saved to the volume (${r.save_uc})`);
  await shot("launch_saved");
}

async function runsQaPalette(r, real) {
  await key("r");
  await hashIs("#/runs");
  await until(() => document.querySelectorAll(".runs-table tbody tr").length >= 1, "runs from GET /api/runs", 30000);
  for (let i = 0; i < 20 && (await js(() => !!document.querySelector(".table-more button"))); i++) await click(".table-more button");
  // Each collapsed group row counts as its ×N runs; the kind is the cell text without the count.
  const kinds = await js(() => [...document.querySelectorAll(".runs-table tbody tr:not(.run-child)")].flatMap((t) => {
    const n = Number(t.querySelector(".run-count")?.textContent.slice(1) || 1);
    return Array(n).fill(t.children[1].textContent.replace(/×\d+$/, "").trim());
  }));
  r.runs_rows = kinds.length;
  if (real) {
    check(kinds.filter((k) => k === "Scene").length >= 20 && kinds.filter((k) => k === "Brand QA").length >= 40, `runs list the 20 scene and 40 Brand QA runs of this session (${kinds.length} rows)`);
    const composed = await js(async (b) => (await (await fetch(`/api/runs?brief_id=${encodeURIComponent(b)}&limit=50`)).json()).filter((x) => x.kind === "generate_plan" && x.status === "done").length, r.e2e_brief_id);
    check(composed >= 1, `GET /api/runs has the finished compose run of ${r.e2e_brief_id}`);
  }
  await gridCheck("runs");
  await shot("runs");

  await key("q");
  await hashIs("#/qa");
  await until(() => document.getElementById("qa-brief"), "Brand QA form");
  await js((b) => {
    const s = document.getElementById("qa-brief");
    s.value = b;
    s.dispatchEvent(new Event("change"));
    return true;
  }, BRIEF);
  if (real) {
    const t0 = Date.now();
    await clickText("button", "Check sample creatives");
    await until(() => document.querySelector(".qa-table") || document.querySelector(".qa-results .field-error"), "sample QA table", 900000);
    r.qa_samples_s = elapsedS(t0);
    r.qa_samples = await js(() => document.querySelector(".qa-total")?.textContent ?? document.querySelector(".qa-results").textContent);
    check(/^[1-9]\d* (prepaid|postpaid) samples? checked/.test(r.qa_samples), `Brand QA checked the Deloitte samples (${r.qa_samples})`);
    if (await js(() => !!document.querySelector(".qa-table"))) await sampleCount();
  }
  await gridCheck("qa");
  await shot("brand_qa");

  await key("k", 4);
  await until(() => document.querySelector(".palette"), "command palette");
  await until(() => [...document.querySelectorAll(".palette-item")].some((i) => i.textContent.startsWith("Draft from")), "offers in the palette", 30000);
  const groups = await js(() => [...new Set([...document.querySelectorAll(".palette-group")].map((g) => g.textContent))]);
  for (const g of ["New campaign", "View", "Go to page"]) check(groups.includes(g), `palette lists "${g}"`);
  await shot("palette");
  await js(() => {
    const i = document.querySelector(".palette-input");
    i.value = "segment 3 thb 299";
    i.dispatchEvent(new Event("input"));
    return true;
  });
  await shot("palette_filtered");
  await key("Enter");
  await until((b) => location.hash.includes(b), "palette opens the campaign", 10000, BRIEF);
}

async function liveWalk() {
  const real = REAL_RUNS.includes(label.split("_")[1]);
  const r = (results.themes[label] = { real_runs: real });
  await expiredSeed(BRIEF);
  await campaignsPage();
  await offersPage(r);
  if (real) {
    await draftAndFill(r);
    await composeRun(r);
    await journeyEdit(r);
  } else {
    const prior = Object.values(results.themes).find((x) => x.e2e_brief_id)?.e2e_brief_id;
    if (prior) {
      await open(`#/c/${encodeURIComponent(prior)}/facts`);
      await until(() => document.querySelector(".needs.ok"), "E2E brief facts complete", 15000);
      await shot("facts");
      await open(`#/c/${encodeURIComponent(prior)}/journey`);
      await journeyEdit(r);
    }
  }
  await creativesRun(r, real);
  await launchPack(r, real);
  await runsQaPalette(r, real);
  await tracingHealthy(r);
}

// Traces of the runs above must have reached MLflow: mlflow only logs export failures, /api/health counts them.
async function tracingHealthy(r) {
  const t = (r.tracing = await js(async () => (await (await fetch("/api/health")).json()).tracing ?? null));
  if (!check(t !== null, "/api/health has a tracing block")) return;
  check(t.error_count === 0, `no failed trace exports (${t.error_count}; last ${t.last_export_error_at}: ${t.last_export_error})`);
}

try {
  await connect();
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Page.enable");
  if (Object.keys(HEADERS).length) {
    await send("Network.enable");
    await send("Network.setExtraHTTPHeaders", { headers: HEADERS });
    // Chrome drops the extra headers when a document request turns into a download (the xlsx link), so document
    // requests get them through Fetch interception as well.
    await send("Fetch.enable", { patterns: [{ urlPattern: "*", resourceType: "Document", requestStage: "Request" }] });
  }
  await send("Emulation.setFocusEmulationEnabled", { enabled: true });
  for (const [w, hgt] of SIZES) {
    for (const theme of THEMES) {
      label = `${w}x${hgt}_${theme}`;
      shotN = 0;
      await setup(w, hgt, theme);
      try {
        await (LIVE ? liveWalk() : mockWalk());
      } catch (e) {
        problems.push(`[${label}] walk failed: ${e.message}`);
        await shot("failure").catch(() => {});
      }
    }
  }
} catch (e) {
  problems.push(`walker failed: ${e.message}`);
} finally {
  const exp = expected.length ? ["", `expected HTTP answers (${expected.length}):`, ...expected] : [];
  if (LIVE) writeFileSync(`${OUT}/live_results.json`, JSON.stringify({ ...results, finished_at: new Date().toISOString(), problems, expected }, null, 2));
  writeFileSync(`${OUT}/report.txt`, [...report, ...exp, "", ...(problems.length ? problems : ["no problems"])].join("\n") + "\n");
  if (expected.length) console.log(`expected HTTP answers (${expected.length}):\n${expected.join("\n")}`);
  console.log(report.filter((l) => /CLS/.test(l)).join("\n"));
  console.log(problems.length ? `PROBLEMS (${problems.length}):\n${problems.join("\n")}` : "zero console errors, all checks passed");
  ws?.close();
  const exited = new Promise((r) => chrome.once("exit", r));
  chrome.kill();
  await Promise.race([exited, sleep(5000)]);
  rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  process.exit(problems.length ? 1 : 0);
}
