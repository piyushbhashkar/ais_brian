import { h } from "../dom.js";
import { compose } from "../composer.js";
import { assetUrl } from "../api.js";
import { todayIso } from "../format.js";

const TH_WEEKDAY = ["อาทิตย์", "จันทร์", "อังคาร", "พุธ", "พฤหัสบดี", "ศุกร์", "เสาร์"];
const TH_MONTH = ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"];
const EN_WEEKDAY = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const EN_MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

// The lock-screen date for an ISO day ("Friday, 20 November" or "วันศุกร์ 20 พฤศจิกายน"). Without a day, today's date.
export function lockDate(iso, lang) {
  const [y, mo, d] = (iso ?? todayIso()).split("-").map(Number);
  const wd = new Date(Date.UTC(y, mo - 1, d)).getUTCDay();
  return lang === "th" ? `วัน${TH_WEEKDAY[wd]} ${d} ${TH_MONTH[mo - 1]}` : `${EN_WEEKDAY[wd]}, ${d} ${EN_MONTH[mo - 1]}`;
}

function statusBar(dark) {
  return h(`div.ph-status${dark ? ".light" : ""}`, h("span.ph-time", "9:41"), h("span.ph-island", { "aria-hidden": "true" }),
    h("span.ph-icons", { "aria-hidden": "true" }, h("i.sig"), h("i.wifi"), h("i.bat")));
}

export function phone(label, screen, { dark = false } = {}) {
  return h("figure.phone", { "aria-label": label }, h("div.ph-screen", statusBar(dark), screen), h("div.ph-home", { "aria-hidden": "true" }));
}

function editable(text, cls, onCommit, label, lang) {
  const el = h(cls, { contenteditable: "plaintext-only", spellcheck: "false", role: "textbox", "aria-multiline": "true", "aria-label": label, lang, tabindex: "0" }, text ?? "");
  let before = text ?? "";
  el.addEventListener("focus", () => (before = el.textContent));
  el.addEventListener("blur", () => el.textContent !== before && onCommit(el.textContent));
  el.addEventListener("keydown", (e) => e.key === "Escape" && (el.textContent = before, el.blur()));
  return el;
}

export function creativeCanvas(creative, lang) {
  if (!creative) return h("div.creative-empty", { role: "img", "aria-label": "No creative yet" }, "No creative yet");
  const canvas = h("canvas.creative-canvas", { width: 1040, height: 1040, role: "img", "aria-label": creative ? `${creative.channel} creative V${creative.variant}` : "No creative" });
  if (creative) compose(canvas, creative, lang, { backgroundUrl: assetUrl(creative.background_path) }).catch((e) => console.warn(e));
  return canvas;
}

function threadHead(lang) {
  return h("div.th-head", h("span.th-back", { "aria-hidden": "true" }, "‹"), h("span.th-avatar", h("img", { src: "/static/brand/ais-logo-ui.png", alt: "AIS" })), h("span.th-name", "AIS"),
    h("span.th-sub", lang === "th" ? "ข้อความ · วันนี้ 9:41" : "Text Message · Today 9:41"));
}

export function smsPhone(msg, lang, onEdit) {
  const body = msg[`body_${lang}`];
  return phone(`SMS preview in ${lang === "th" ? "Thai" : "English"}`, h("div.thread",
    threadHead(lang),
    h("div.th-body", h("div.bubble", editable(body, "div.bubble-text", (t) => onEdit(`body_${lang}`, t), "SMS body, editable", lang))),
    h("div.th-compose", { "aria-hidden": "true" }, h("span", lang === "th" ? "ข้อความ" : "Text Message"))));
}

export function mmsPhone(msg, lang, creative, onEdit) {
  return phone(`MMS preview in ${lang === "th" ? "Thai" : "English"}`, h("div.thread",
    threadHead(lang),
    h("div.th-body",
      h("div.bubble.media", creativeCanvas(creative, lang)),
      h("div.bubble",
        editable(msg[`header_${lang}`], "div.bubble-head", (t) => onEdit(`header_${lang}`, t), "MMS subject, editable", lang),
        editable(msg[`body_${lang}`], "div.bubble-text", (t) => onEdit(`body_${lang}`, t), "MMS body, editable", lang))),
    h("div.th-compose", { "aria-hidden": "true" }, h("span", "MMS"))));
}

// sendDate: the stage's send day (ISO). Without one, the lock screen shows today.
export function pnsPhone(msg, lang, creative, onEdit, sendDate = null) {
  return phone(`Push notification preview in ${lang === "th" ? "Thai" : "English"}`, h("div.lock",
    h("p.lock-date", { lang }, lockDate(sendDate, lang)),
    h("p.lock-time", "9:41"),
    h("div.notif",
      h("span.notif-icon", { "aria-hidden": "true" }, h("img", { src: "/static/brand/ais-logo-ui.png", alt: "" })),
      h("div.notif-main",
        h("p.notif-top", h("b", "AIS"), h("span", lang === "th" ? "ตอนนี้" : "now")),
        editable(msg[`header_${lang}`], "p.notif-title", (t) => onEdit(`header_${lang}`, t), "Notification title, editable", lang),
        editable(msg[`body_${lang}`], "p.notif-body", (t) => onEdit(`body_${lang}`, t), "Notification body, editable", lang)),
      creative ? h("div.notif-thumb", creativeCanvas(creative, lang)) : null),
    h("div.lock-foot", { "aria-hidden": "true" }, h("span.lock-btn"), h("span.lock-btn"))), { dark: true });
}
