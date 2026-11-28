// Walks the v2 screens of Campaign Studio in mock mode: nav, Review, the approval gate on the launch pack, results,
// the SMS length line and width previews on Journey, Ask (Genie) and Settings. Fails on any console error.
//
//   node scripts/ui_walk_v2.mjs <baseUrl> <outDir> [--sizes 1440x900] [--themes light,dark]
//
// Serve app/static so that / is index.html and /static/* are the files; the walker adds ?mock=1.
import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const args = process.argv.slice(2);
const flag = (name, fallback) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : fallback;
};
const positional = args.filter((a, i) => !a.startsWith("--") && !["--sizes", "--themes"].includes(args[i - 1]));
const [BASE, OUT] = positional;
if (!BASE || !OUT) {
  console.error("usage: node scripts/ui_walk_v2.mjs <baseUrl> <outDir> [--sizes 1440x900] [--themes light,dark]");
  process.exit(2);
}
const SIZES = flag("--sizes", "1440x900").split(",").map((s) => s.split("x").map(Number));
const THEMES = flag("--themes", "light,dark").split(",");
const CHROME = process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = 9800 + Math.floor(Math.random() * 400);
const url = (hash) => `${BASE.replace(/\/$/, "")}/?mock=1${hash}`;
mkdirSync(OUT, { recursive: true });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const problems = [];
const passed = [];
let ws, seq = 0, label = "", shotN = 0;
const pending = new Map();
const profile = mkdtempSync(join(tmpdir(), "ui-walk-v2-"));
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
          if (msg.id && pending.has(msg.id)) {
            pending.get(msg.id)(msg);
            pending.delete(msg.id);
          } else if (msg.method === "Runtime.exceptionThrown") {
            problems.push(`[${label}] exception: ${msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text}`);
          } else if (msg.method === "Runtime.consoleAPICalled" && ["error", "warning", "assert"].includes(msg.params.type)) {
            problems.push(`[${label}] console.${msg.params.type}: ${msg.params.args.map((a) => a.value ?? a.description).join(" ")}`);
          } else if (msg.method === "Log.entryAdded" && ["error", "warning"].includes(msg.params.entry.level)) {
            problems.push(`[${label}] log.${msg.params.entry.level}: ${msg.params.entry.text} ${msg.params.entry.url ?? ""}`);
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

async function until(fn, what, ms = 15000, ...a) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await js(fn, ...a)) return;
    await sleep(150);
  }
  throw new Error(`timed out after ${ms} ms waiting for ${what}`);
}

function check(ok, what) {
  (ok ? passed : problems).push(`[${label}] ${ok ? "ok" : "check failed"}: ${what}`);
  return ok;
}

async function shot(name) {
  await sleep(300);
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  const file = `${OUT}/${label}_${String(++shotN).padStart(2, "0")}_${name}.png`;
  writeFileSync(file, Buffer.from(data, "base64"));
  console.log("shot", file);
}

async function clickAt(sel, text = null) {
  const pt = await js((s, t) => {
    const el = [...document.querySelectorAll(s)].find((x) => t === null || x.textContent.includes(t));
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

// Sets a field's value the way typing would, so input listeners run.
const fill = (sel, value) => js((s, v) => {
  const el = document.querySelector(s);
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value").set.call(el, v);
  el.dispatchEvent(new Event("input", { bubbles: true }));
  return true;
}, sel, value);

async function open(hash) {
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url: url(hash) });
  await until(() => document.readyState === "complete" && !document.querySelector(".loading-page"), `page ${hash}`, 20000);
}

async function setup(w, hgt, theme) {
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: hgt, deviceScaleFactor: 1, mobile: false });
  await send("Page.addScriptToEvaluateOnNewDocument", {
    source: `if (location.protocol.startsWith("http")) { localStorage.setItem("theme", ${JSON.stringify(theme)}); localStorage.setItem("activity", "0"); }`,
  });
}

const TABS = ["Campaigns", "Offers", "Style kits", "Ask (Genie)", "Brand QA", "Runs", "Settings"];
const STEPS = ["Offer", "Facts", "Compose", "Journey", "Creatives", "Review", "Launch pack"];

async function nav() {
  await open("#/");
  await until(() => document.querySelectorAll(".tab").length > 0, "nav tabs");
  const tabs = await js(() => [...document.querySelectorAll(".tab")].map((t) => t.textContent.trim()));
  check(JSON.stringify(tabs) === JSON.stringify(TABS), `nav tabs are ${TABS.join(", ")} (${tabs.join(", ")})`);
  const logo = await js(() => document.querySelector(".brand-mark img")?.getAttribute("src") ?? document.querySelector(".brand-mark").textContent);
  check(/ais-logo-ui\.png$|^AIS$/.test(logo), `nav shows the AIS logo or the text mark (${logo})`);
  await shot("nav");
  for (const [hash, sel] of [["#/offers", ".page-head h1, .empty h2"], ["#/styles", ".page-head h1, .empty h2"]]) {
    await open(hash);
    await until((s) => document.querySelector(s), `${hash} renders`, 15000, sel);
    check(true, `${hash} renders (${await js((s) => document.querySelector(s).textContent, sel)})`);
  }
  await shot("styles");
}

async function reviewGate() {
  const id = "postpaid-seg2-fixxy499";
  await open(`#/c/${id}/launch`);
  await until(() => document.querySelector(".manifest"), "launch manifest");
  const steps = await js(() => [...document.querySelectorAll(".step-label")].map((s) => s.textContent));
  check(JSON.stringify(steps) === JSON.stringify(STEPS), `stepper has Review between Creatives and Launch pack (${steps.join(", ")})`);
  check(await js(() => !!document.querySelector(".approval-gate")), "launch pack names the approval it waits for");
  check(await js(() => document.getElementById("primary-action").disabled), "Save to Unity Catalog is locked before approval");
  await shot("launch_unapproved");

  await open(`#/c/${id}/review`);
  await until(() => document.querySelector(".review-checks") && document.querySelector(".comment") && document.querySelector(".diff-table"), "review checks, comments and version compare");
  const errs = await js(() => document.querySelectorAll(".review-checks > .review-issues > .issue.error").length);
  const fixes = await js(() => document.querySelectorAll(".review-checks .issue-fix").length);
  check(fixes === (await js(() => document.querySelectorAll(".review-checks .issue").length)), `every failed check carries a suggested fix (${fixes})`);
  if (errs) check(await js(() => document.getElementById("review-approve").disabled), `Approve is blocked while ${errs} checks fail and no reason is given`);
  await shot("review");

  const before = await js(() => document.querySelectorAll(".comment").length);
  await fill(".comment-form textarea", "Looks good for the December send.");
  await clickAt(".comment-form .btn", "Comment");
  await until((n) => document.querySelectorAll(".comment").length === n + 1, "the new comment", 5000, before);
  check(true, "a posted comment appears in the thread");
  check(await js(() => !!document.getElementById("history-download")), "history has a JSON download");

  if (errs) await fill(".review-reason", "Legal signed off the end-date wording on 23 Nov.");
  await until(() => !document.getElementById("review-approve").disabled, "Approve enabled");
  await clickAt("#primary-action");
  await until(() => document.querySelector(".review-status .status.approved"), "approved status", 5000);
  check(await js(() => [...document.querySelectorAll(".timeline b")].some((b) => b.textContent === "Approved")), "the approval appears in the status history");
  await shot("review_approved");

  await clickAt("#primary-action", "Open the launch pack");
  await until(() => location.hash.endsWith("/launch") && document.querySelector(".manifest"), "launch pack after approval");
  check(await js(() => !document.querySelector(".approval-gate")), "approval removes the approval gate");
  await results();
}

async function results() {
  await fill(".results-form input[name=sends]", "12000");
  await fill(".results-form input[name=clicks]", "480");
  await clickAt(".results-form button[type=submit]");
  await until(() => /^Saved/.test(document.querySelector(".results-actions [role=status]")?.textContent ?? ""), "results saved", 5000);
  check(await js(() => document.querySelector(".results-actions a")?.getAttribute("href")?.startsWith("#/ask?q=")), "results link to Ask with a channel and variant question");
  await shot("launch_results");
}

async function journey() {
  await open("#/c/postpaid-seg3-399/journey");
  await until(() => document.querySelector(".sms-len") && document.querySelectorAll(".lb-frame").length >= 2, "SMS length line and width previews");
  const len = await js(() => document.querySelector(".sms-len").textContent);
  check(/^TH \d+ of \d+-\d+.* · EN \d+ of \d+-\d+.* chars$/.test(len), `SMS card counts Thai and English against their targets (${len})`);
  const widths = await js(() => [...document.querySelectorAll(".lb-frame figcaption")].map((f) => f.textContent));
  check(widths.includes("320 px") && widths.includes("375 px"), `SMS preview at 320 and 375 px (${widths.join(", ")})`);
  await js(() => {
    const el = document.querySelector(".device-col .bubble-text");
    el.focus();
    el.textContent = `${el.textContent} extra words to push it over`;
    el.dispatchEvent(new InputEvent("input", { bubbles: true }));
    return true;
  });
  const live = await js(() => document.querySelector(".sms-len").textContent);
  check(live !== len, `the count follows typing before the edit is saved (${len} -> ${live})`);
  await js(() => {
    const el = document.querySelector(".device-col .bubble-text");
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    return true;
  });
  await shot("journey_sms");
}

async function ask() {
  await open("#/ask");
  await until(() => document.querySelector(".ask-suggest button"), "suggested questions");
  await clickAt(".ask-suggest button");
  await until(() => document.querySelector(".ask-a table"), "Genie answer table", 10000);
  check(await js(() => !!document.querySelector(".ask-a details.ask-sql pre")?.textContent.includes("SELECT")), "the answer carries its SQL in a collapsible block");
  check(await js(() => document.querySelectorAll(".ask-a tbody tr").length > 0), "the answer rows render as a table");
  check(await js(() => !document.querySelector(".page-tools a").hidden), "Open in Genie links to the space");
  await fill(".ask-input", "How many customers are in each segment?");
  await clickAt(".ask-form button[type=submit]");
  await until(() => document.querySelectorAll(".ask-a table").length === 2, "follow-up answer", 10000);
  await shot("ask");
}

async function settings() {
  await open("#/settings");
  await until(() => document.querySelector(".settings-terms tbody tr"), "prohibited terms");
  const n = await js(() => document.querySelectorAll(".settings-terms tbody tr").length);
  await clickAt(".settings .btn", "Add term");
  await fill(".settings-terms tbody tr:last-child input[name^=term]", "Don't miss out today");
  await fill(".settings-terms tbody tr:last-child input[name^=reason]", "Pressure wording");
  await fill("input[name=sms-th-max]", "72");
  await clickAt("#save-settings");
  await until(() => /^Saved/.test(document.querySelector(".page-tools [role=status]")?.textContent ?? ""), "settings saved", 5000);
  check(await js(() => document.querySelectorAll(".settings-terms tbody tr").length) === n + 1, "the added term is listed");
  await shot("settings");
}

try {
  await connect();
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Page.enable");
  for (const [w, hgt] of SIZES) {
    for (const theme of THEMES) {
      label = `${w}x${hgt}_${theme}`;
      shotN = 0;
      await setup(w, hgt, theme);
      for (const step of [nav, reviewGate, journey, ask, settings]) {
        try {
          await step();
        } catch (e) {
          problems.push(`[${label}] ${step.name} failed: ${e.message}`);
          await shot(`${step.name}_failure`).catch(() => {});
        }
      }
    }
  }
} catch (e) {
  problems.push(`walker failed: ${e.message}`);
} finally {
  writeFileSync(`${OUT}/report_v2.txt`, [...passed, "", ...(problems.length ? problems : ["no problems"])].join("\n") + "\n");
  console.log(problems.length ? `PROBLEMS (${problems.length}):\n${problems.join("\n")}` : `zero console errors, ${passed.length} checks passed`);
  ws?.close();
  chrome.kill();
  await sleep(500);
  rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  process.exit(problems.length ? 1 : 0);
}
