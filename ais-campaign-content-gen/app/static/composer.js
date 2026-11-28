// Canvas composer for AIS creatives at every placement size. The browser shapes Thai with the bundled Kanit fonts,
// so every word on a creative comes from validated copy, never from the image model. Square placements use the four
// 1040 templates; wide placements use one responsive banner layout built from the same components.

export const SIZE = 1040;
export const LOGO_ANCHORS = ["top_right", "top_left", "bottom_right", "bottom_left"];
// Fallback when /api/placements and brand/placements.json are both unreachable.
export const DEFAULT_PLACEMENTS = [
  { id: "ais_app_banner", label: "AIS App banner", width: 1080, height: 540 },
  { id: "line_broadcast", label: "LINE OA broadcast", width: 1040, height: 1040 },
  { id: "line_rich_message", label: "LINE OA rich message", width: 1040, height: 1040 },
  { id: "line_rich_menu", label: "LINE OA rich menu", width: 2500, height: 1686 },
  { id: "mobile_banner", label: "Mobile banner", width: 1200, height: 628 },
  { id: "desktop_banner", label: "Desktop banner", width: 1920, height: 600 },
  { id: "mms", label: "MMS", width: 1040, height: 1040 },
  { id: "pns", label: "PNS", width: 1040, height: 1040 },
];
export const MMS_PLACEMENT = DEFAULT_PLACEMENTS[6];
let placementsPromise = null;
export function loadPlacements() {
  const get = (url) => fetch(url, { cache: "no-store" }).then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.status))));
  // Mock mode has no API, so it reads the shipped config directly and the console stays free of 404s.
  const mock = new URLSearchParams(location.search).get("mock") === "1";
  placementsPromise ??= (mock ? get("/static/brand/placements.json") : get("/api/placements").catch(() => get("/static/brand/placements.json")))
    .then((cfg) => ({ safeMargin: cfg.safe_margin_ratio ?? 0.02, list: cfg.placements?.length ? cfg.placements : DEFAULT_PLACEMENTS }))
    .catch(() => ({ safeMargin: 0.02, list: DEFAULT_PLACEMENTS }));
  return placementsPromise;
}
export const TEMPLATES = ["hero_stat", "lifestyle", "gift_card", "phone_hero"];
export const LANG_SUFFIX = { th: "TH", en: "EN", bilingual: "BI" };

const FAMILY = 'Kanit, "Noto Sans Thai", sans-serif';
const FONT_FILES = [
  ["Regular", "400", "normal"], ["Medium", "500", "normal"], ["SemiBold", "600", "normal"],
  ["Bold", "700", "normal"], ["ExtraBold", "800", "normal"], ["Black", "900", "normal"],
  ["BoldItalic", "700", "italic"], ["ExtraBoldItalic", "800", "italic"], ["BlackItalic", "900", "italic"],
];

const MAGENTA = "#e5157a";
const LIME = "#8dc63f";
const NEON = "#3df27a";

let fontsReady = null;
export function ensureFonts() {
  fontsReady ??= (async () => {
    const faces = FONT_FILES.map(([file, weight, style]) =>
      new FontFace("Kanit", `url(/static/fonts/Kanit-${file}.ttf)`, { weight, style }));
    faces.push(new FontFace("Noto Sans Thai", "url(/static/fonts/NotoSansThai.ttf)", { weight: "100 900" }));
    await Promise.all(faces.map(async (f) => document.fonts.add(await f.load())));
    await document.fonts.ready;
  })();
  return fontsReady;
}

// brand/brand.json names the logo file once one is dropped in; probing the PNG directly logs a 404 in the console.
const BRAND_URL = "/static/brand/brand.json";
let logoPromise = null;
function brandLogo() {
  logoPromise ??= fetch(BRAND_URL, { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : {}))
    .then(async (b) => ({ img: b.logo ? await loadImage(`/static/brand/${b.logo}`) : null, clear: b.clear_space_ratio ?? 0.25 }))
    .catch(() => ({ img: null, clear: 0.25 }));
  return logoPromise;
}

const imageCache = new Map();
function loadImage(src) {
  if (!imageCache.has(src)) {
    imageCache.set(src, new Promise((resolve) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => resolve(null);
      img.src = src;
    }));
  }
  return imageCache.get(src);
}

// ---------- themes ----------

const st = (fill, extra = {}) => ({ fill, ...extra });
// White text drawn straight on a photo needs a dark outline; a shadow alone disappears on pale scenes.
const WHITE_ON_PHOTO = st("#fff", { stroke: "rgba(0,0,0,0.7)", strokeW: 0.12, shadow: "rgba(0,0,0,0.6)" });

export const THEMES = {
  sky: {
    label: "Sky",
    bg: { stops: ["#36c6c0", "#8fe3d8", "#e6fbf6"], paint: paintClouds },
    headline: st("#1b2559", { stroke: "#fff", strokeW: 0.12 }),
    sub: st(MAGENTA, { stroke: "#fff", strokeW: 0.12 }),
    hero: st(["#ff5aa8", "#e0137b"], { stroke: "#fff", strokeW: 0.07, shadow: "rgba(120,0,60,0.35)" }),
    unit: st(["#ff5aa8", "#e0137b"], { stroke: "#fff", strokeW: 0.07 }),
    footer: st("#1b2559", { stroke: "rgba(255,255,255,0.85)", strokeW: 0.14 }),
    accent: "#2fa84f", border: LIME, badge: MAGENTA, mark: "#4a4f55",
    pill: ["#c86dd7", "#9b45cf"], card: "#7b2fbf",
  },
  urban: {
    label: "Urban",
    bg: { stops: ["#0f1b3d", "#3d5a80", "#9fb4cf"], paint: paintCity },
    headline: st(MAGENTA, { stroke: "#fff", strokeW: 0.13 }),
    sub: st("#111", { box: NEON }),
    hero: st("#f3efff", { stroke: MAGENTA, strokeW: 0.06, extrude: "#2ee6c8" }),
    unit: st("#f3efff", { stroke: MAGENTA, strokeW: 0.06, extrude: "#2ee6c8" }),
    footer: WHITE_ON_PHOTO,
    accent: MAGENTA, border: MAGENTA, badge: MAGENTA, mark: "#ffffff",
    pill: ["#e5157a", "#a8148f"], card: MAGENTA,
  },
  lush: {
    label: "Lush",
    bg: { stops: ["#1f6b2a", "#5fae3e", "#b9e07a"], paint: paintBokeh },
    headline: st(["#b05ce0", "#7b2fbf"], { stroke: "#fff", strokeW: 0.12 }),
    sub: st(["#b05ce0", "#7b2fbf"], { stroke: "#fff", strokeW: 0.12 }),
    hero: st(["#b05ce0", "#7b2fbf"], { stroke: "#fff", strokeW: 0.07 }),
    unit: st(LIME, { stroke: "#1f5e2e", strokeW: 0.06 }),
    footer: WHITE_ON_PHOTO,
    accent: "#2fa84f", border: LIME, badge: "#9b45cf", mark: "#ffffff",
    pill: ["#d07be0", "#a24ed4"], card: "#7b2fbf",
  },
  neon: {
    label: "Neon",
    bg: { stops: ["#020604", "#0b2412", "#071a0c"], paint: paintNeon },
    headline: st("#d6ff3d", { stroke: "#06210f", strokeW: 0.1, glow: "#3df27a" }),
    sub: st("#ffffff", { glow: "#3df27a" }),
    hero: st(["#8b3ff0", "#5b1fb8"], {}),
    unit: st("#2fa84f", {}),
    footer: WHITE_ON_PHOTO,
    accent: "#2fa84f", border: LIME, badge: "#7b2fbf", mark: "#ffffff",
    pill: ["#7b2fbf", "#4b1a8f"], card: "#6d28d9",
  },
  cyber: {
    label: "Cyber",
    bg: { stops: ["#12002e", "#3b0a7a", "#0b3d91"], paint: paintGrid },
    headline: st("#ffffff", { stroke: "#5b1fb8", strokeW: 0.1, glow: "#c13cff" }),
    sub: st("#7dffb0", { stroke: "#12002e", strokeW: 0.1 }),
    hero: st(["#ff6ec7", "#e5157a"], { stroke: "#fff", strokeW: 0.06, glow: "#ff3fbf" }),
    unit: st(["#ff6ec7", "#e5157a"], { stroke: "#fff", strokeW: 0.06 }),
    footer: WHITE_ON_PHOTO,
    accent: MAGENTA, border: "#a855f7", badge: "#7b2fbf", mark: "#ffffff",
    pill: ["#a855f7", "#5b1fb8"], card: "#7b2fbf",
  },
  pastel: {
    label: "Pastel",
    bg: { stops: ["#ffd6e6", "#ffe9f1", "#fff8fb"], paint: paintBubbles },
    headline: st(MAGENTA, { stroke: "#fff", strokeW: 0.12 }),
    sub: st("#5b2a86", { stroke: "#fff", strokeW: 0.12 }),
    hero: st(["#ff5aa8", "#e0137b"], { stroke: "#fff", strokeW: 0.07 }),
    unit: st("#2fa84f", { stroke: "#fff", strokeW: 0.07 }),
    footer: st("#5b2a86", { stroke: "rgba(255,255,255,0.9)", strokeW: 0.14 }),
    accent: MAGENTA, border: "#f9a8d4", badge: MAGENTA, mark: "#4a4f55",
    pill: ["#e8f57a", "#b8e04a"], pillText: "#3a2a5c", card: MAGENTA,
    pillAccent: { fill: MAGENTA, stroke: "#fff", strokeW: 0.08 },
  },
  studio: {
    label: "Studio",
    bg: { stops: ["#ffffff", "#f1f5ec", "#dfe8d6"], paint: paintStreaks },
    headline: st("#1f5e2e", { stroke: "#fff", strokeW: 0.12 }),
    sub: st("#1f5e2e", { stroke: "#fff", strokeW: 0.12 }),
    hero: st(["#ff5aa8", "#e0137b"], { stroke: "#fff", strokeW: 0.07, shadow: "rgba(120,0,60,0.25)" }),
    unit: st(["#ff5aa8", "#e0137b"], { stroke: "#fff", strokeW: 0.07 }),
    footer: st("#1f2a1f", { stroke: "rgba(255,255,255,0.9)", strokeW: 0.14 }),
    accent: "#2fa84f", border: LIME, badge: "#2fa84f", mark: "#4a4f55",
    pill: ["#c86dd7", "#9b45cf"], card: "#7b2fbf",
  },
};

// ---------- text primitives ----------

const SEGMENTER = new Intl.Segmenter("th", { granularity: "word" });
const GRAPHEMES = new Intl.Segmenter("th", { granularity: "grapheme" });
const THAI = /[฀-๿]/;
// Chunks that must never break across lines: parentheticals like (ไม่รวม VAT) and number+unit pairs.
const GLUE = /\([^()]{1,24}\)|\*[\d*#]+#?|\d[\d,.]*(?:\s?(?:บ\.\/เดือน|บ\.|นาที|วัน|(?:THB|mins?|days?|months?)(?![A-Za-z]))|[A-Za-z]+)?/g;
const NUMBER = /(\d+(?:[.,]\d+)?(?:\s?(?:GB|MB|Mbps)|G(?![a-z]))?)/;

function fontOf(spec, size) {
  return `${spec.italic ? "italic " : ""}${spec.weight ?? 700} ${size}px ${FAMILY}`;
}

function tokens(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(GLUE)) {
    if (m.index > last) out.push(...words(text.slice(last, m.index)));
    out.push(m[0]);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(...words(text.slice(last)));
  return out;
}
const words = (s) => [...SEGMENTER.segment(s)].map((x) => x.segment);

function wrap(ctx, text, maxW) {
  const lines = [];
  for (const para of String(text).split("\n")) {
    let line = "";
    for (const tok of tokens(para)) {
      const next = line + tok;
      if (!line.trim() || ctx.measureText(next.trimEnd()).width <= maxW) {
        line = next;
        continue;
      }
      lines.push(line.trim());
      line = tok.trimStart();
    }
    lines.push(line.trim());
  }
  return lines.flatMap((l) => (ctx.measureText(l).width > maxW ? breakGraphemes(ctx, l, maxW) : [l]));
}

function breakGraphemes(ctx, line, maxW) {
  const out = [];
  let cur = "";
  for (const { segment } of GRAPHEMES.segment(line)) {
    if (cur && ctx.measureText(cur + segment).width > maxW) {
      out.push(cur);
      cur = segment;
    } else cur += segment;
  }
  if (cur) out.push(cur);
  return out;
}

// Auto-fit shrink (layout repair): a creative with layout_fit "shrink" lets every text block wrap onto one more line
// and keep shrinking, instead of clipping. Set for the synchronous layout pass of one compose() call.
let extraLines = 0;

const padOf = (spec, size) => size * ((spec.style?.strokeW ?? 0) + (spec.style?.extrude ? 0.06 : 0));

// Shrinks the font until the wrapped text fits the box. Returns a measured block ready to draw.
function fitText(ctx, text, spec, w, h) {
  const max = spec.max ?? 120;
  const maxLines = (spec.lines ?? 1) + extraLines;
  let block = null;
  for (let size = max; size >= 6; size -= Math.max(1, Math.round(size * 0.025))) {
    ctx.font = fontOf(spec, size);
    const pad = padOf(spec, size);
    const lines = wrap(ctx, text, w - 2 * pad);
    const lh = size * (THAI.test(text) ? Math.max(spec.lh ?? 1.12, 1.24) : spec.lh ?? 1.08);
    const m0 = ctx.measureText(lines[0] || " ");
    const mN = ctx.measureText(lines[lines.length - 1] || " ");
    const asc = Math.max(m0.actualBoundingBoxAscent, size * 0.72);
    const desc = Math.max(mN.actualBoundingBoxDescent, size * 0.05);
    const height = asc + (lines.length - 1) * lh + desc + 2 * pad;
    const width = Math.max(...lines.map((l) => ctx.measureText(l).width)) + 2 * pad;
    block = { kind: "text", spec, size, lines, lh, asc, pad, height, width, overflow: false };
    if (lines.length <= maxLines && height <= h && width <= w + 0.5) return balance(ctx, block, text, w);
  }
  return { ...block, overflow: true };
}

// Narrows the wrap width while the line count holds, so a two-line headline never ends on an orphan word.
function balance(ctx, block, text, w) {
  if (block.lines.length < 2 || text.includes("\n")) return block;
  let lo = w * 0.5, hi = w - 2 * block.pad, best = block.lines;
  for (let i = 0; i < 10; i++) {
    const mid = (lo + hi) / 2;
    const lines = wrap(ctx, text, mid);
    if (lines.length === block.lines.length) {
      hi = mid;
      best = lines;
    } else lo = mid;
  }
  const width = Math.max(...best.map((l) => ctx.measureText(l).width)) + 2 * block.pad;
  return { ...block, lines: best, width };
}

function runsOf(text) {
  return String(text).split(NUMBER).filter(Boolean).map((t) => ({ text: t, emph: NUMBER.test(t) }));
}

// Rich text where numbers are emphasised (bigger, brand colour). Stays on one line unless that would shrink
// it below 75% of its maximum size, then wraps to spec.lines (default 2).
function fitRich(ctx, text, spec, w, h) {
  const max = spec.max ?? 60;
  const one = fitRichLines(ctx, text, spec, w, h, 1);
  const maxLines = (spec.lines ?? 2) + extraLines;
  if (one.size >= max * 0.75 || maxLines < 2) return one;
  const two = fitRichLines(ctx, text, spec, w, h, maxLines);
  return two.size > one.size ? two : one;
}

function measureRich(ctx, line, spec, size) {
  const scale = spec.emphScale ?? 1.3;
  let width = 0, asc = 0, desc = 0;
  const runs = runsOf(line).map((r) => {
    const s = r.emph ? size * scale : size;
    ctx.font = fontOf(r.emph ? { ...spec, weight: spec.emphWeight ?? 700 } : spec, s);
    const m = ctx.measureText(r.text);
    width += m.width;
    asc = Math.max(asc, m.actualBoundingBoxAscent, s * 0.7);
    desc = Math.max(desc, m.actualBoundingBoxDescent);
    return { ...r, size: s, w: m.width };
  });
  return { runs, width, asc, desc };
}

function fitRichLines(ctx, text, spec, w, h, maxLines) {
  let block = null;
  for (let size = spec.max ?? 60; size >= 6; size -= 1) {
    ctx.font = fontOf(spec, size);
    let rows = null;
    for (let k = 1; k >= 0.6 && !rows; k -= 0.08) {
      const lines = maxLines === 1 ? [String(text)] : wrap(ctx, text, w * k);
      const measured = lines.map((l) => measureRich(ctx, l, spec, size));
      if (lines.length <= maxLines && measured.every((m) => m.width <= w)) rows = measured;
    }
    rows ??= [measureRich(ctx, String(text), spec, size)];
    const lh = size * (THAI.test(text) ? 1.3 : 1.18) * (spec.emphScale ? 1 + (spec.emphScale - 1) * 0.5 : 1);
    const height = rows[0].asc + (rows.length - 1) * lh + rows[rows.length - 1].desc;
    const width = Math.max(...rows.map((r) => r.width));
    block = { kind: "rich", spec, size, rows, lh, asc: rows[0].asc, height, width, pad: 0, overflow: false };
    if (rows.length <= maxLines && width <= w && height <= h) return block;
  }
  return { ...block, overflow: true };
}


function resolveFill(ctx, fill, top, bottom) {
  if (!Array.isArray(fill)) return fill;
  const g = ctx.createLinearGradient(0, top, 0, bottom);
  fill.forEach((c, i) => g.addColorStop(i / (fill.length - 1), c));
  return g;
}

function paintString(ctx, text, x, y, size, style, align) {
  ctx.textAlign = align;
  ctx.lineJoin = "round";
  ctx.miterLimit = 2;
  const top = y - size * 0.9, bottom = y + size * 0.2;
  if (style.box) {
    const m = ctx.measureText(text);
    const bx = align === "center" ? x - m.width / 2 : align === "right" ? x - m.width : x;
    roundRect(ctx, bx - size * 0.35, top - size * 0.12, m.width + size * 0.7, bottom - top + size * 0.3, size * 0.12);
    ctx.fillStyle = style.box;
    ctx.fill();
  }
  if (style.extrude) {
    ctx.fillStyle = style.extrude;
    ctx.strokeStyle = style.extrude;
    ctx.lineWidth = size * (style.strokeW ?? 0) * 2;
    for (let d = 1; d <= Math.round(size * 0.06); d++) {
      if (ctx.lineWidth) ctx.strokeText(text, x + d, y + d);
      ctx.fillText(text, x + d, y + d);
    }
  }
  ctx.save();
  if (style.shadow) Object.assign(ctx, { shadowColor: style.shadow, shadowBlur: size * 0.18, shadowOffsetY: size * 0.04 });
  if (style.glow) Object.assign(ctx, { shadowColor: style.glow, shadowBlur: size * 0.35 });
  if (style.stroke) {
    ctx.strokeStyle = style.stroke;
    ctx.lineWidth = size * style.strokeW * 2;
    ctx.strokeText(text, x, y);
    ctx.shadowColor = "transparent";
  }
  ctx.fillStyle = resolveFill(ctx, style.fill, top, bottom);
  ctx.fillText(text, x, y);
  ctx.restore();
}

function drawBlock(ctx, block, x, y, w, align = "left") {
  const ax = align === "center" ? x + w / 2 : align === "right" ? x + w - block.pad : x + block.pad;
  let base = y + block.pad + block.asc;
  if (block.kind === "rich") {
    for (const row of block.rows) {
      let cx = align === "center" ? x + (w - row.width) / 2 : align === "right" ? x + w - row.width : x;
      for (const r of row.runs) {
        const spec = r.emph ? { ...block.spec, weight: block.spec.emphWeight ?? 700 } : block.spec;
        ctx.font = fontOf(spec, r.size);
        paintString(ctx, r.text, cx, base, r.size, { fill: r.emph ? block.spec.emph : block.spec.color }, "left");
        cx += r.w;
      }
      base += block.lh;
    }
    return;
  }
  ctx.font = fontOf(block.spec, block.size);
  for (const line of block.lines) {
    paintString(ctx, line, ax, base, block.size, block.spec.style, align);
    base += block.lh;
  }
}

// Fits primary text (and, in bilingual mode, the English line beneath it) into one box and draws it.
// opts.measure: fit only, draw nothing, so a caller can stack boxes by their real heights.
function textBox(ctx, out, name, pair, spec, box, opts = {}) {
  if (!pair.p) return null;
  const fit = spec.rich ? fitRich : fitText;
  const gap = pair.s ? Math.max(4, box.h * 0.04) : 0;
  const share = pair.s ? opts.share ?? 0.64 : 1;
  const a = fit(ctx, pair.p, spec, box.w, box.h * share - gap / 2);
  const b = pair.s
    ? fit(ctx, pair.s, { ...spec, ...(spec.secondary ?? {}), max: Math.round((spec.max ?? 60) * 0.55), lines: spec.secondaryLines ?? spec.lines }, box.w, box.h - a.height - gap)
    : null;
  const total = a.height + (b ? gap + b.height : 0);
  const valign = opts.valign ?? "top";
  if (opts.measure) return { width: Math.max(a.width, b?.width ?? 0), height: total };
  let y = valign === "middle" ? box.y + (box.h - total) / 2 : valign === "bottom" ? box.y + box.h - total : box.y;
  drawBlock(ctx, a, box.x, y, box.w, opts.align);
  if (b) drawBlock(ctx, b, box.x, y + a.height + gap, box.w, opts.align);
  const width = Math.max(a.width, b?.width ?? 0);
  const x = opts.align === "center" ? box.x + (box.w - width) / 2 : opts.align === "right" ? box.x + box.w - width : box.x;
  // Rects are in layout space; blocks drawn inside a rotated frame (the phone) skip them.
  const t = ctx.getTransform();
  const rect = t.b === 0 && t.c === 0 && t.e === 0 && t.f === 0 ? { x, y, w: width, h: total } : null;
  out.push({ block: name, size: a.size, overflow: a.overflow || !!b?.overflow, rect });
  return { width: Math.max(a.width, b?.width ?? 0), height: total };
}

// Fits text to a pill whose width hugs the text.
function pill(ctx, out, name, pair, spec, frame, colors) {
  if (!pair.p) return;
  const padX = frame.h * 0.32;
  const probe = [];
  const measureCanvas = document.createElement("canvas").getContext("2d");
  const size = textBox(measureCanvas, probe, name, pair, spec, { x: 0, y: 0, w: frame.maxW - 2 * padX, h: frame.h * 0.8 });
  const w = Math.min(frame.maxW, Math.max(frame.minW ?? 0, size.width + 2 * padX));
  const x = frame.anchor === "right" ? frame.x - w : frame.x;
  ctx.save();
  Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.25)", shadowBlur: 14, shadowOffsetY: 4 });
  roundRect(ctx, x, frame.y, w, frame.h, frame.r ?? frame.h / 2);
  ctx.fillStyle = resolveFill(ctx, colors.bg, frame.y, frame.y + frame.h);
  ctx.fill();
  ctx.restore();
  textBox(ctx, out, name, pair, spec, { x: x + padX, y: frame.y + frame.h * 0.1, w: w - 2 * padX, h: frame.h * 0.8 }, { align: "center", valign: "middle" });
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
}

// ---------- shared blocks ----------

function priceBox(ctx, out, c, theme, box) {
  ctx.save();
  Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.25)", shadowBlur: 18, shadowOffsetY: 6 });
  roundRect(ctx, box.x, box.y, box.w, box.h, 26);
  ctx.fillStyle = "#fff";
  ctx.fill();
  ctx.restore();
  roundRect(ctx, box.x + 2, box.y + 2, box.w - 4, box.h - 4, 24);
  ctx.lineWidth = 4;
  ctx.strokeStyle = theme.border;
  ctx.stroke();
  const split = box.x + box.w * 0.485;
  ctx.fillStyle = "#c9cdd2";
  ctx.fillRect(split - 1.5, box.y + box.h * 0.16, 3, box.h * 0.68);
  const padX = 26;
  const cells = [
    { x: box.x + padX, w: split - box.x - 2 * padX, main: c("price_main"), sub: c("price_sub"), emph: theme.accent, subEmph: "#111" },
    { x: split + padX, w: box.x + box.w - split - 2 * padX, main: c("benefit_main"), sub: c("benefit_sub"), emph: theme.accent, subEmph: theme.accent },
  ];
  const bi = !!cells[0].main.s;
  for (const [i, cell] of cells.entries()) {
    const inner = { x: cell.x, y: box.y + 14, w: cell.w, h: box.h - 28 };
    const mainH = inner.h * 0.56;
    const mainSpec = { rich: true, weight: 600, color: "#1b1b1b", emph: cell.emph, emphScale: 1.32, max: bi ? 40 : 46, secondary: { weight: 500 } };
    const subSpec = { rich: true, weight: 500, color: "#333", emph: cell.subEmph, emphWeight: 800, emphScale: 1.2, max: bi ? 26 : 30, secondary: { weight: 400 } };
    textBox(ctx, out, i ? "benefit_main" : "price_main", cell.main, mainSpec, { ...inner, h: mainH }, { align: "center", valign: "bottom", share: 0.6 });
    textBox(ctx, out, i ? "benefit_sub" : "price_sub", cell.sub, subSpec, { ...inner, y: inner.y + mainH + 4, h: inner.h - mainH - 4 }, { align: "center", valign: "top", share: 0.58 });
  }
}

function bottomRow(ctx, out, c, theme, creative, top) {
  textBox(ctx, out, "footer", c("footer"), { weight: 500, max: 32, lines: 2, lh: 1.0, style: theme.footer }, { x: 40, y: top, w: 560, h: SIZE - top - 22 }, { valign: "middle" });
  const pns = creative.channel === "PNS";
  pill(ctx, out, "cta", c("cta"), { weight: 700, max: 40, style: { fill: pns ? "#0b2a12" : "#fff" } },
    { x: SIZE - 30, y: top + 4, h: SIZE - top - 30, maxW: 440, minW: 200, anchor: "right" },
    { bg: pns ? [NEON, "#22d35f"] : ["#ff3d9a", MAGENTA] });
}

function badge(ctx, out, c, theme, x, bottomY) {
  const h = c("badge").s ? 92 : 70;
  pill(ctx, out, "badge", c("badge"), { weight: 600, max: 34, lines: 2, lh: 1.0, style: { fill: "#fff" } },
    { x, y: bottomY - h, h, maxW: 520, minW: 220, r: 18 }, { bg: theme.badge });
}

// The approved logo scales uniformly inside a white plate whose padding is the clear space (0.25 x logo height), so
// the black wordmark reads on dark scenes without a recolour. Returns the plate rect for the fit check.
function brandMark(ctx, logo, theme, { W, H, logoH, margin, anchor }) {
  const pad = logoH * (logo?.clear ?? 0.25);
  const img = logo?.img;
  const logoW = img ? logoH * (img.width / img.height) : logoH * 2.74;
  const plate = { w: logoW + 2 * pad, h: logoH + 2 * pad };
  plate.x = anchor.endsWith("left") ? margin : W - margin - plate.w;
  plate.y = anchor.startsWith("bottom") ? H - margin - plate.h : margin;
  ctx.save();
  Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.18)", shadowBlur: pad * 0.8, shadowOffsetY: pad * 0.15 });
  roundRect(ctx, plate.x, plate.y, plate.w, plate.h, pad * 0.9);
  ctx.fillStyle = "#fff";
  ctx.fill();
  ctx.restore();
  if (img) {
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(img, plate.x + pad, plate.y + pad, logoW, logoH);
  } else {
    ctx.font = fontOf({ weight: 800 }, logoH * 0.8);
    ctx.textAlign = "center";
    ctx.fillStyle = "#4f9e2f";
    ctx.fillText("AIS", plate.x + plate.w / 2, plate.y + pad + logoH * 0.8);
  }
  return plate;
}

// ---------- templates ----------

const headlineSpec = (theme, max, lines = 2) => ({ weight: 800, max, lines, style: theme.headline, secondary: { weight: 600 } });

const LAYOUTS = {
  hero_stat(ctx, out, c, theme, creative) {
    const bi = !!c("headline").s;
    textBox(ctx, out, "headline", c("headline"), headlineSpec(theme, 64), { x: 50, y: 38, w: 770, h: bi ? 120 : 100 });
    textBox(ctx, out, "subheadline", c("subheadline"), { weight: 800, max: 64, lines: 1, style: theme.sub, secondary: { weight: 600 } }, { x: 50, y: bi ? 166 : 146, w: 770, h: bi ? 100 : 84 });
    // The scene prompt keeps the subject out of the left 45% (x < 468); the hero figures stay inside it.
    textBox(ctx, out, "hero_value", c("hero_value"), { weight: 900, italic: true, max: 250, style: theme.hero }, { x: 40, y: bi ? 274 : 252, w: 428, h: bi ? 186 : 210 });
    textBox(ctx, out, "hero_unit", c("hero_unit"), { weight: 900, italic: true, max: 150, style: theme.unit, secondary: { weight: 800 } }, { x: 40, y: bi ? 466 : 470, w: 428, h: bi ? 144 : 150 });
    const top = bi ? 708 : 738;
    badge(ctx, out, c, theme, 30, top + 6);
    priceBox(ctx, out, c, theme, { x: 30, y: top, w: 980, h: 900 - top + (bi ? 12 : 0) });
    bottomRow(ctx, out, c, theme, creative, bi ? 924 : 918);
  },

  gift_card(ctx, out, c, theme, creative) {
    const bi = !!c("headline").s;
    textBox(ctx, out, "headline", c("headline"), headlineSpec(theme, 70), { x: 50, y: 44, w: 770, h: bi ? 120 : 100 });
    textBox(ctx, out, "subheadline", c("subheadline"), { weight: 700, max: 44, lines: 1, style: theme.sub, secondary: { weight: 500 } }, { x: 50, y: bi ? 170 : 150, w: 480, h: bi ? 80 : 60 });
    const card = { x: 560, y: 190, w: 430, h: 420 };
    ctx.save();
    Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.35)", shadowBlur: 30, shadowOffsetY: 10 });
    roundRect(ctx, card.x, card.y, card.w, card.h, 44);
    ctx.fillStyle = "#fff";
    ctx.fill();
    ctx.restore();
    // Value and unit read as one figure: fit each, then centre the pair in the card with a fixed gap.
    const value = [c("hero_value"), { weight: 800, max: 220, style: { fill: [theme.card, "#4b1a8f"] } }, { x: card.x + 30, w: card.w - 60, h: 210 }];
    const unit = [c("hero_unit"), { weight: 700, max: 120, lines: 2, style: { fill: "#2fa84f" }, secondary: { weight: 600 } }, { x: card.x + 30, w: card.w - 60, h: 130 }];
    const vh = textBox(ctx, out, "hero_value", value[0], value[1], { ...value[2], y: 0 }, { measure: true })?.height ?? 0;
    const uh = textBox(ctx, out, "hero_unit", unit[0], unit[1], { ...unit[2], y: 0 }, { measure: true })?.height ?? 0;
    const gap = vh && uh ? 24 : 0;
    const top0 = card.y + (card.h - vh - gap - uh) / 2;
    textBox(ctx, out, "hero_value", value[0], value[1], { ...value[2], y: top0, h: vh || value[2].h }, { align: "center" });
    textBox(ctx, out, "hero_unit", unit[0], unit[1], { ...unit[2], y: top0 + vh + gap, h: uh || unit[2].h }, { align: "center" });
    const top = bi ? 708 : 738;
    badge(ctx, out, c, theme, 30, top + 6);
    priceBox(ctx, out, c, theme, { x: 30, y: top, w: 980, h: 900 - top + (bi ? 12 : 0) });
    bottomRow(ctx, out, c, theme, creative, bi ? 924 : 918);
  },

  phone_hero(ctx, out, c, theme, creative) {
    const bi = !!c("headline").s;
    textBox(ctx, out, "headline", c("headline"), headlineSpec(theme, 84, 3), { x: 50, y: 60, w: 500, h: bi ? 300 : 260 });
    const phone = { x: 600, y: 170, w: 360, h: 500 };
    ctx.save();
    ctx.translate(phone.x + phone.w / 2, phone.y + phone.h / 2);
    ctx.rotate(-0.06);
    ctx.translate(-phone.w / 2, -phone.h / 2);
    Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.35)", shadowBlur: 40, shadowOffsetY: 16 });
    roundRect(ctx, 0, 0, phone.w, phone.h, 54);
    ctx.fillStyle = "#16181c";
    ctx.fill();
    ctx.shadowColor = "transparent";
    const scr = { x: 14, y: 14, w: phone.w - 28, h: phone.h - 28 };
    roundRect(ctx, scr.x, scr.y, scr.w, scr.h, 42);
    const g = ctx.createLinearGradient(0, scr.y, 0, scr.y + scr.h);
    g.addColorStop(0, "#ffffff");
    g.addColorStop(1, "#eef7e4");
    ctx.fillStyle = g;
    ctx.fill();
    roundRect(ctx, phone.w / 2 - 50, 26, 100, 22, 11);
    ctx.fillStyle = "#16181c";
    ctx.fill();
    const inner = { x: scr.x + 26, w: scr.w - 52 };
    textBox(ctx, out, "subheadline", c("subheadline"), { weight: 700, max: 48, lines: 2, lh: 1.0, style: { fill: "#1f2a1f" }, secondary: { weight: 500 } }, { ...inner, y: 70, h: bi ? 86 : 70 }, { align: "center", valign: "middle" });
    textBox(ctx, out, "hero_value", c("hero_value"), { weight: 900, italic: true, max: 220, style: { fill: ["#a8d84a", "#2f8f2f"] } }, { ...inner, y: bi ? 160 : 145, h: 190 }, { align: "center", valign: "middle" });
    textBox(ctx, out, "hero_unit", c("hero_unit"), { weight: 800, max: 64, lines: 2, style: { fill: "#1f2a1f" }, secondary: { weight: 600 } }, { ...inner, y: 345, h: 110 }, { align: "center", valign: "top" });
    ctx.restore();
    const top = bi ? 708 : 738;
    badge(ctx, out, c, theme, 30, top + 6);
    priceBox(ctx, out, c, theme, { x: 30, y: top, w: 980, h: 900 - top + (bi ? 12 : 0) });
    bottomRow(ctx, out, c, theme, creative, bi ? 924 : 918);
  },

  lifestyle(ctx, out, c, theme, creative) {
    const bi = !!c("headline").s;
    const big = { weight: 800, max: 104, lines: 1, style: theme.headline, secondary: { weight: 600 } };
    textBox(ctx, out, "headline", c("headline"), big, { x: 50, y: 70, w: 780, h: bi ? 150 : 130 });
    textBox(ctx, out, "subheadline", c("subheadline"), { ...big, max: 84 }, { x: 110, y: bi ? 228 : 205, w: 720, h: bi ? 130 : 110 });
    const p = { x: 36, y: 748, w: 968, h: 190 };
    ctx.save();
    Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.3)", shadowBlur: 24, shadowOffsetY: 8 });
    roundRect(ctx, p.x, p.y, p.w, p.h, 44);
    ctx.fillStyle = resolveFill(ctx, theme.pill, p.y, p.y + p.h);
    ctx.fill();
    ctx.restore();
    const pillText = theme.pillText ?? "#fff";
    textBox(ctx, out, "benefit_main", c("benefit_main"), { weight: 600, max: 44, lines: 2, lh: 1.0, style: { fill: pillText }, secondary: { weight: 500 } }, { x: p.x + 34, y: p.y + 22, w: 470, h: p.h * 0.46 }, { align: "center", valign: "bottom" });
    textBox(ctx, out, "benefit_sub", c("benefit_sub"), { weight: 800, max: 50, lines: 2, lh: 1.0, style: theme.pillAccent ?? { fill: LIME, stroke: "#1f5e2e", strokeW: 0.08 }, secondary: { weight: 600 } }, { x: p.x + 34, y: p.y + 22 + p.h * 0.48, w: 470, h: p.h * 0.42 }, { align: "center", valign: "top" });
    const card = { x: 586, y: p.y + 18, w: p.w + p.x - 586 - 18, h: p.h - 36 };
    roundRect(ctx, card.x, card.y, card.w, card.h, 30);
    ctx.fillStyle = "#fff";
    ctx.fill();
    ctx.save();
    ctx.beginPath();
    ctx.arc(card.x - 6, p.y + p.h / 2, 28, 0, Math.PI * 2);
    ctx.fillStyle = "#f5a623";
    ctx.fill();
    ctx.fillStyle = "#fff";
    ctx.fillRect(card.x - 20, p.y + p.h / 2 - 4, 28, 8);
    ctx.fillRect(card.x - 10, p.y + p.h / 2 - 14, 8, 28);
    ctx.restore();
    // The white card holds one freebie statement: the figure, then its unit beneath. The badge rides the card's top edge.
    const tagH = c("badge").p ? (c("badge").s ? 64 : 44) : 0;
    if (tagH) pill(ctx, out, "badge", c("badge"), { weight: 600, max: 26, lines: 1, lh: 1.0, style: { fill: "#fff" }, secondary: { weight: 500 } },
      { x: card.x + 22, y: card.y - tagH / 2, h: tagH, maxW: card.w - 44, minW: 140, r: 14 }, { bg: theme.badge });
    const area = { x: card.x + 24, y: card.y + (tagH ? tagH / 2 + 2 : 12), w: card.w - 48 };
    area.h = card.y + card.h - 10 - area.y;
    const value = [c("hero_value"), { weight: 800, max: 80, lines: 1, style: { fill: theme.card }, secondary: { weight: 700 } }, { ...area, h: area.h * 0.58 }];
    const unit = [c("hero_unit"), { weight: 700, max: 38, lines: 2, lh: 1.0, style: { fill: "#1b1b1b" }, secondary: { weight: 600 } }, { ...area, h: area.h * 0.42 - 4 }];
    const vh = textBox(ctx, out, "hero_value", value[0], value[1], value[2], { measure: true })?.height ?? 0;
    const uh = textBox(ctx, out, "hero_unit", unit[0], unit[1], unit[2], { measure: true })?.height ?? 0;
    const gap = vh && uh ? 6 : 0;
    const top0 = area.y + (area.h - vh - gap - uh) / 2;
    textBox(ctx, out, "hero_value", value[0], value[1], { ...value[2], y: top0, h: vh || value[2].h }, { align: "center" });
    textBox(ctx, out, "hero_unit", unit[0], unit[1], { ...unit[2], y: top0 + vh + gap, h: uh || unit[2].h }, { align: "center" });
    // The price sits on the photo above the pill, so it gets its own white chip: legible on any scene.
    // price_main and price_sub are separate statements, so a dot keeps them from reading as one run-on line.
    // A long price line wraps to two lines and the chip grows to fit, instead of shrinking the text.
    const vatOnly = (t) => /^\(?\s*(ไม่)?รวม\s?VAT\s*\)?$|^\(?\s*(excl|incl)\.?\s?VAT\s*\)?$/i.test((t ?? "").trim());
    const join = (k) => {
      const [m, s] = [c("price_main")[k], c("price_sub")[k]];
      return [m, s].filter(Boolean).join(vatOnly(s) ? " " : " · ") || null;
    };
    const price = { p: join("p"), s: join("s") };
    const priceSpec = { rich: true, weight: 600, color: "#1b1b1b", emph: theme.accent, emphScale: 1.25, max: 30, lines: 2, secondary: { weight: 500 } };
    const tall = bi ? 150 : 110;
    const need = textBox(ctx, [], "price_main", price, priceSpec, { x: 0, y: 0, w: 760 - tall * 0.64, h: tall * 0.8 }, { measure: true });
    const chipH = Math.max(bi ? 96 : 62, Math.ceil((need?.height ?? 0) / 0.8) + 6);
    pill(ctx, out, "price_main", price, priceSpec, { x: p.x, y: p.y - 12 - chipH, h: chipH, maxW: 760, r: 20 }, { bg: "#fff" });
    bottomRow(ctx, out, c, theme, creative, 948);
  },
};

// ---------- backgrounds ----------

// Cover-fits the scene; wide placements keep the right of the scene (where the scene prompts put the subject) and
// the vertical centre. Procedural theme backgrounds are painted at 1040 and scaled to cover.
function paintBackground(ctx, theme, img, W = SIZE, H = SIZE) {
  if (img) {
    const s = Math.max(W / img.width, H / img.height);
    const fx = W > H ? 0.7 : 0.5;
    ctx.drawImage(img, (W - img.width * s) * fx, (H - img.height * s) / 2, img.width * s, img.height * s);
    return;
  }
  ctx.save();
  const k = Math.max(W, H) / SIZE;
  ctx.scale(k, k);
  const g = ctx.createLinearGradient(0, 0, SIZE * 0.4, SIZE);
  theme.bg.stops.forEach((c, i, a) => g.addColorStop(i / (a.length - 1), c));
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, SIZE, SIZE);
  theme.bg.paint(ctx);
  ctx.restore();
}

function rng(seed) {
  let s = seed;
  return () => ((s = (s * 16807) % 2147483647) / 2147483647);
}

function paintClouds(ctx) {
  const r = rng(7);
  ctx.fillStyle = "rgba(255,255,255,0.8)";
  for (let i = 0; i < 9; i++) {
    const x = r() * SIZE, y = 520 + r() * 300;
    for (let j = 0; j < 5; j++) {
      ctx.beginPath();
      ctx.arc(x + (j - 2) * 60, y + Math.sin(j) * 20, 70 + r() * 40, 0, Math.PI * 2);
      ctx.fill();
    }
  }
}
function paintCity(ctx) {
  const r = rng(3);
  for (let i = 0; i < 9; i++) {
    const w = 80 + r() * 120, x = r() * SIZE;
    ctx.fillStyle = `rgba(10,20,45,${0.35 + r() * 0.35})`;
    ctx.beginPath();
    ctx.moveTo(x, SIZE);
    ctx.lineTo(SIZE / 2 + (x - SIZE / 2) * 0.35, 0);
    ctx.lineTo(SIZE / 2 + (x + w - SIZE / 2) * 0.35, 0);
    ctx.lineTo(x + w, SIZE);
    ctx.fill();
  }
}
function paintBokeh(ctx) {
  const r = rng(11);
  for (let i = 0; i < 18; i++) {
    ctx.fillStyle = `rgba(230,255,180,${0.08 + r() * 0.15})`;
    ctx.beginPath();
    ctx.arc(r() * SIZE, r() * SIZE, 30 + r() * 90, 0, Math.PI * 2);
    ctx.fill();
  }
}
function paintNeon(ctx) {
  const g = ctx.createRadialGradient(300, 450, 20, 300, 450, 420);
  g.addColorStop(0, "rgba(61,242,122,0.55)");
  g.addColorStop(1, "rgba(61,242,122,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, SIZE, SIZE);
  ctx.strokeStyle = "rgba(61,242,122,0.5)";
  ctx.lineWidth = 3;
  for (let i = 0; i < 6; i++) {
    ctx.beginPath();
    ctx.moveTo(0, 620 + i * 40);
    ctx.bezierCurveTo(300, 560 + i * 30, 600, 700 + i * 20, SIZE, 600 + i * 45);
    ctx.stroke();
  }
}
function paintGrid(ctx) {
  ctx.strokeStyle = "rgba(193,60,255,0.35)";
  ctx.lineWidth = 2;
  for (let i = -10; i <= 10; i++) {
    ctx.beginPath();
    ctx.moveTo(SIZE / 2 + i * 40, 560);
    ctx.lineTo(SIZE / 2 + i * 160, SIZE);
    ctx.stroke();
  }
  for (let y = 580; y < SIZE; y += (y - 540) * 0.35) {
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(SIZE, y);
    ctx.stroke();
  }
}
function paintBubbles(ctx) {
  const r = rng(5);
  for (let i = 0; i < 14; i++) {
    const x = r() * SIZE, y = r() * SIZE, rad = 20 + r() * 50;
    const g = ctx.createRadialGradient(x - rad * 0.3, y - rad * 0.3, 2, x, y, rad);
    g.addColorStop(0, "rgba(255,255,255,0.95)");
    g.addColorStop(1, "rgba(236,72,153,0.25)");
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(x, y, rad, 0, Math.PI * 2);
    ctx.fill();
  }
}
function paintStreaks(ctx) {
  for (let i = 0; i < 7; i++) {
    ctx.strokeStyle = `rgba(141,198,63,${0.15 + i * 0.05})`;
    ctx.lineWidth = 6 + i * 3;
    ctx.beginPath();
    ctx.moveTo(-50, 1000 - i * 30);
    ctx.lineTo(SIZE + 50, 640 - i * 70);
    ctx.stroke();
  }
}

// ---------- responsive banner (wide placements) ----------

// One layout for every non-square size: a white copy card on the left holds headline, body copy, the offer figure,
// price, CTA and disclaimer, each sized from the placement height. The scene shows on the right.
function bannerLayout(ctx, out, c, theme, creative, W, H, { logoAnchor, logoH, margin }) {
  const m = margin;
  const logoTop = logoAnchor.startsWith("top") && logoAnchor.endsWith("left");
  const logoBottom = logoAnchor.startsWith("bottom") && logoAnchor.endsWith("left");
  const plateH = logoH * 1.5;
  const card = { x: m, y: m, w: Math.min(W * (W / H > 2.4 ? 0.46 : 0.5), W - 2 * m), h: H - 2 * m };
  ctx.save();
  Object.assign(ctx, { shadowColor: "rgba(0,0,0,0.22)", shadowBlur: H * 0.03, shadowOffsetY: H * 0.008 });
  roundRect(ctx, card.x, card.y, card.w, card.h, H * 0.035);
  ctx.fillStyle = "rgba(255,255,255,0.94)";
  ctx.fill();
  ctx.restore();
  const p = H * 0.045;
  const inner = { x: card.x + p, y: card.y + p + (logoTop ? plateH + p * 0.4 : 0), w: card.w - 2 * p };
  inner.h = card.y + card.h - p - (logoBottom ? plateH + p * 0.4 : 0) - inner.y;
  const ink = "#1b2559";
  const rows = [
    ["headline", 0.27, { weight: 800, max: H * 0.11, lines: 2, style: { fill: ink }, secondary: { weight: 600 } }],
    ["subheadline", 0.13, { weight: 600, max: H * 0.06, lines: 2, style: { fill: MAGENTA }, secondary: { weight: 500 } }],
    ["offer", 0.17, { rich: true, weight: 700, color: "#1b1b1b", emph: theme.accent === MAGENTA ? MAGENTA : "#2fa84f", emphScale: 1.35, max: H * 0.075, lines: 1, secondary: { weight: 600 } }],
    ["price_main", 0.12, { rich: true, weight: 600, color: "#1b1b1b", emph: MAGENTA, emphScale: 1.25, max: H * 0.05, lines: 2, secondary: { weight: 500 } }],
    ["cta", 0.17, null],
    ["footer", 0.1, { weight: 500, max: H * 0.032, lines: 2, lh: 1.0, style: { fill: "#4a4f55" }, secondary: { weight: 400 } }],
  ];
  const join = (a, b, sep) => ({ p: [a.p, b.p].filter(Boolean).join(sep) || "", s: [a.s, b.s].filter(Boolean).join(sep) || null });
  const fields = {
    headline: c("headline"), subheadline: c("subheadline"), footer: c("footer"), cta: c("cta"),
    offer: join(c("hero_value"), c("hero_unit"), " "),
    price_main: join(c("price_main"), c("price_sub"), " · "),
  };
  const gap = inner.h * 0.02;
  let y = inner.y;
  for (const [name, share, spec] of rows) {
    const h = inner.h * share - gap;
    if (name === "cta") {
      const ph = Math.min(h, H * 0.11);
      const pns = creative.channel === "PNS";
      pill(ctx, out, "cta", fields.cta, { weight: 700, max: ph * 0.5, style: { fill: pns ? "#0b2a12" : "#fff" } },
        { x: inner.x, y: y + (h - ph) / 2, h: ph, maxW: inner.w, minW: Math.min(inner.w, ph * 3) }, { bg: pns ? [NEON, "#22d35f"] : ["#ff3d9a", MAGENTA] });
    } else {
      textBox(ctx, out, name, fields[name], spec, { x: inner.x, y, w: inner.w, h }, { valign: name === "footer" ? "bottom" : "middle" });
    }
    y += h + gap;
  }
}

// ---------- fit check (Deloitte rows 4 and 7) ----------

// Blocks a placement must show for the asset to be complete, and the rule ids the Brand QA list uses.
export const REQUIRED_BLOCKS = ["headline", "cta", "brand_logo"];
export const FIT_RULES = {
  placement_overflow: "Text does not fit its box",
  placement_outside_canvas: "Element outside the visible area",
  placement_safe_area: "Element outside the safe area",
  placement_logo_overlap: "Logo overlaps copy",
  placement_missing: "Required element missing",
};

const intersects = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

// Pure: takes compose()'s report and the placement, returns Brand QA issues ({severity, rule, message, field}).
export function placementIssues(report, placement, safeMargin = 0.02) {
  const W = placement.width, H = placement.height, m = Math.min(W, H) * safeMargin;
  const where = placement.label ?? placement.id;
  const issues = [];
  const add = (severity, rule, field, message) => issues.push({ severity, rule, field, message: `${where}: ${message}`, placement: placement.id });
  for (const r of report) {
    if (r.overflow) add("error", "placement_overflow", r.block, `${r.block} is clipped or too long for its box`);
    if (!r.rect) continue;
    const { x, y, w, h } = r.rect;
    if (x < -0.5 || y < -0.5 || x + w > W + 0.5 || y + h > H + 0.5) add("error", "placement_outside_canvas", r.block, `${r.block} extends past the ${W}x${H} frame`);
    else if (x < m - 0.5 || y < m - 0.5 || x + w > W - m + 0.5 || y + h > H - m + 0.5) add("warning", "placement_safe_area", r.block, `${r.block} sits inside the ${Math.round(m)} px edge margin`);
  }
  const logo = report.find((r) => r.block === "brand_logo");
  for (const r of report) {
    if (logo?.rect && r.rect && r.block !== "brand_logo" && intersects(logo.rect, r.rect)) add("error", "placement_logo_overlap", r.block, `the logo covers ${r.block}`);
  }
  for (const b of REQUIRED_BLOCKS) if (!report.some((r) => r.block === b)) add("error", "placement_missing", b, `${b} is missing`);
  return issues;
}

// ---------- entry points ----------

function copyAccessor(creative, language) {
  const th = creative.copy_th, en = creative.copy_en;
  return (field) => {
    if (language === "bilingual") {
      const p = th?.[field] ?? en?.[field] ?? "";
      const s = en?.[field] ?? "";
      return { p, s: s && s !== p ? s : null };
    }
    const copy = language === "th" ? th : en;
    return { p: copy?.[field] ?? "", s: null };
  };
}

export function fileName(creative, language, placement = null) {
  const tail = placement && placement.id !== "mms" ? `_${placement.id}` : "";
  return `${creative.file_stem}_${LANG_SUFFIX[language]}${tail}.png`;
}

// Draws the creative and returns a per-block fit report ({block, size, overflow, rect}).
// opts.placement ({id, width, height}) picks the size; opts.logoAnchor one of LOGO_ANCHORS;
export async function compose(canvas, creative, language, { backgroundUrl, placement = null, logoAnchor = "top_right" } = {}) {
  await ensureFonts();
  const [logo, img] = await Promise.all([brandLogo(), backgroundUrl ? loadImage(backgroundUrl) : null]);
  const W = placement?.width ?? SIZE, H = placement?.height ?? SIZE;
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");
  ctx.textBaseline = "alphabetic";
  const theme = THEMES[creative.theme] ?? THEMES.sky;
  const report = [];
  paintBackground(ctx, theme, img, W, H);
  if ((language === "th" && !creative.copy_th) || (language === "en" && !creative.copy_en)) {
    ctx.font = fontOf({ weight: 600 }, 40);
    ctx.fillStyle = "#fff";
    ctx.textAlign = "center";
    ctx.fillText(`No ${language.toUpperCase()} copy yet`, W / 2, H / 2);
    return [{ block: "copy", size: 0, overflow: true, rect: null }];
  }
  const anchor = LOGO_ANCHORS.includes(logoAnchor) ? logoAnchor : "top_right";
  const c = copyAccessor(creative, language);
  let plate;
  extraLines = creative.layout_fit === "shrink" ? 1 : 0;
  try {
    if (W === H) {
      // Square placements reuse the 1040 templates, scaled.
      ctx.save();
      ctx.scale(W / SIZE, H / SIZE);
      const local = [];
      (LAYOUTS[creative.template] ?? LAYOUTS.hero_stat)(ctx, local, c, theme, creative);
      plate = brandMark(ctx, logo, theme, { W: SIZE, H: SIZE, logoH: 54, margin: 24, anchor });
      ctx.restore();
      const k = W / SIZE;
      const scale = (r) => r && { x: r.x * k, y: r.y * k, w: r.w * k, h: r.h * k };
      report.push(...local.map((r) => ({ ...r, rect: scale(r.rect) })));
      plate = scale(plate);
    } else {
      const margin = Math.round(Math.min(W, H) * 0.045);
      const logoH = Math.round(Math.min(W, H) * 0.085);
      bannerLayout(ctx, report, c, theme, creative, W, H, { logoAnchor: anchor, logoH, margin });
      plate = brandMark(ctx, logo, theme, { W, H, logoH, margin, anchor });
    }
  } finally {
    extraLines = 0;
  }
  report.push({ block: "brand_logo", size: 0, overflow: false, rect: plate });
  return report;
}

export async function renderBlob(creative, language, opts) {
  const canvas = document.createElement("canvas");
  const report = await compose(canvas, creative, language, opts);
  const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
  return { blob, report };
}
