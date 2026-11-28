// Style kits: reference looks for the scene painter. The creative editor offers each kit as "Blend with kit" (kit look
// added to the house style) or "Kit replaces style". Brand-safety rules apply in both modes.
import { clear, h, toast } from "../dom.js";
import { api, assetUrl } from "../api.js";
import { pageHead, spin, empty, errorState } from "./common.js";

const KEYS = [["palette", "Palette"], ["lighting", "Lighting"], ["composition", "Composition"], ["subject_styling", "Subjects"], ["mood", "Mood"]];
const CHIP_KEYS = ["palette", "lighting", "mood"];
const MAX_IMAGES = 6;
const ACCEPT = /^image\/(png|jpeg|webp)$/;

// "Warm golden amber, terracotta, deep shadows" -> "Warm golden amber": the first clause reads as a label.
const chipText = (s) => {
  const first = String(s ?? "").split(/[,.;]/)[0].trim();
  return first.length > 28 ? `${first.slice(0, 27).trimEnd()}…` : first;
};

export function renderStyles(root, ctx) {
  const grid = h("div.kit-grid", { "aria-live": "polite" });
  const newBtn = h("button.btn.primary", { type: "button", onclick: () => openSheet() }, "New kit");
  root.append(pageHead("Style kits", "Reference looks the scene painter can blend with or follow. Brand-safety rules always apply.", newBtn), grid);

  function card(k) {
    const imgs = (k.image_paths ?? []).slice(0, 4);
    return h("article.kit-card",
      h(`div.kit-mosaic.n${Math.max(1, imgs.length)}`, imgs.length ? imgs.map((p) => h("img", { src: assetUrl(p), alt: "", loading: "lazy" })) : h("span.muted.small", "No images")),
      h("div.kit-body",
        h("h3.kit-name", k.name),
        h("div.kit-chips", CHIP_KEYS.map((key) => k.descriptors?.[key] && h("span.seg-chip", { title: `${KEYS.find(([x]) => x === key)[1]}: ${k.descriptors[key]}` }, chipText(k.descriptors[key])))),
        h("p.kit-meta.muted.small", `${(k.image_paths ?? []).length} reference image${(k.image_paths ?? []).length === 1 ? "" : "s"}`)));
  }

  async function load() {
    clear(grid, [0, 1, 2].map(() => h("div.kit-card.skeleton", { "aria-hidden": "true" })));
    let kits;
    try {
      kits = (await api("GET", "/api/style-kits")) ?? [];
    } catch (e) {
      clear(grid, errorState("Couldn't load style kits", e, "The style kits service", { retry: load }));
      return;
    }
    clear(grid, kits.length ? kits.map(card)
      : empty("No style kits yet", "Drop a few reference images and the vision model drafts the look for you to edit.",
        h("button.btn.primary", { type: "button", onclick: () => openSheet() }, "New kit")));
  }

  function openSheet() {
    let picked = [];
    let draft = null;
    const opener = document.activeElement;
    const name = h("input", { id: "kit-name", name: "kit_name", placeholder: "Songkran daylight", autocomplete: "off" });
    const fileErr = h("p.field-error", { role: "alert" });
    const thumbs = h("div.kit-picks");
    const input = h("input.sr-only", { type: "file", id: "kit-files", accept: "image/png,image/jpeg,image/webp", multiple: true, onchange: () => add([...input.files]) });
    const dropText = h("span.drop-text", "Drop up to six PNG, JPEG or WebP images, or ", h("u", "browse"));
    const drop = h("label.drop", { for: "kit-files" }, input, dropText);
    drop.addEventListener("dragover", (e) => (e.preventDefault(), drop.classList.add("over")));
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("over");
      add([...e.dataTransfer.files]);
    });
    const body = h("div.kit-sheet-body");
    const status = h("span.muted.small", { role: "status" });
    const primary = h("button.btn.primary", { type: "button" });
    const cancel = h("button.btn.secondary", { type: "button", onclick: () => close() }, "Cancel");
    const closeBtn = h("button.icon-btn", { type: "button", "aria-label": "Close", onclick: () => close() }, "×");
    const dialog = h("div.palette.sheet.kit-sheet", { role: "dialog", "aria-modal": "true", "aria-labelledby": "kit-sheet-title" },
      h("header.sheet-head", h("h2", { id: "kit-sheet-title" }, "New style kit"), closeBtn), body,
      h("footer.kit-sheet-foot", status, h("div.kit-sheet-actions", cancel, primary)));
    const back = h("div.palette-back.sheet-back", { onmousedown: (e) => e.target === back && close() }, dialog);
    const onKey = (e) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    };

    function add(files) {
      const ok = files.filter((f) => ACCEPT.test(f.type));
      fileErr.textContent = ok.length < files.length ? "Only PNG, JPEG or WebP images are used." : "";
      picked = [...picked, ...ok].slice(0, MAX_IMAGES);
      if (picked.length === MAX_IMAGES && ok.length) fileErr.textContent ||= `Kits use the first ${MAX_IMAGES} images.`;
      drawPick();
    }

    function drawPick() {
      clear(thumbs, picked.map((f, i) => h("figure.kit-pick", h("img", { src: URL.createObjectURL(f), alt: f.name }),
        h("button.icon-btn.kit-pick-x", { type: "button", "aria-label": `Remove ${f.name}`, onclick: () => (picked.splice(i, 1), drawPick()) }, "×"))));
      clear(dropText, picked.length ? [h("b", `${picked.length} of ${MAX_IMAGES} images`), " · drop more or ", h("u", "browse")]
        : ["Drop up to six PNG, JPEG or WebP images, or ", h("u", "browse")]);
      primary.disabled = !picked.length;
    }

    function stepPick() {
      clear(body, h("label.pfield", h("span", "Name"), name), drop, thumbs, fileErr);
      clear(primary, "Analyze images");
      primary.onclick = analyze;
      drawPick();
      name.focus();
    }

    async function analyze() {
      if (!picked.length) return;
      primary.disabled = true;
      cancel.disabled = true;
      clear(status, spin(), " Reading the look from the images");
      const form = new FormData();
      form.append("name", name.value.trim() || "Untitled kit");
      picked.forEach((f) => form.append("files", f));
      try {
        draft = await api("POST", "/api/style-kits/analyze", form);
        clear(status);
        stepReview();
      } catch (e) {
        clear(status, h("span.field-error", `Analysis failed: ${e.message}. Nothing was saved.`));
        primary.disabled = false;
      } finally {
        cancel.disabled = false;
      }
    }

    function stepReview() {
      const fields = Object.fromEntries(KEYS.map(([k]) => [k, h("textarea", { name: k, rows: 2 }, draft.descriptors?.[k] ?? "")]));
      clear(body,
        h("div.kit-picks.small", (draft.image_paths ?? []).map((p) => h("figure.kit-pick", h("img", { src: assetUrl(p), alt: "" })))),
        h("p.muted.small", "The vision model drafted these from your images. Edit anything before saving."),
        KEYS.map(([k, label]) => h("label.pfield", h("span", label), fields[k])));
      clear(primary, "Save kit");
      primary.disabled = false;
      primary.onclick = async () => {
        primary.disabled = true;
        const descriptors = Object.fromEntries(KEYS.map(([k]) => [k, fields[k].value.trim()]));
        try {
          await api("POST", "/api/style-kits", { name: draft.name, descriptors, image_paths: draft.image_paths });
        } catch (e) {
          // Without the Lakebase route the kit still works from the volume copy written at analyze time.
          if (e.status !== 404 && e.status !== 405) {
            clear(status, h("span.field-error", `Could not save: ${e.message}`));
            primary.disabled = false;
            return;
          }
        }
        toast(`Saved ${draft.name}`);
        close();
        load();
      };
      fields.palette.focus();
    }

    function close() {
      back.remove();
      document.removeEventListener("keydown", onKey, true);
      opener?.focus?.();
    }

    document.body.append(back);
    document.addEventListener("keydown", onKey, true);
    ctx?.onCleanup?.(close);
    stepPick();
  }

  load();
}
