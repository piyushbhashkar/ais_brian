// Cmd/Ctrl-K command palette: every action in the app, filtered by what the current campaign allows.
// Grafted from the Linear-style prototype; commands come from the shell (app.js) so they always match the screen.
import { clear, h } from "./dom.js";

let openState = null;

export const paletteOpen = () => !!openState;

// commands(): [{group, label, sub?, hint?, run}], built fresh on every keystroke so state changes show at once.
export function openPalette(commands) {
  if (openState) return;
  const opener = document.activeElement;
  let active = 0;
  let shown = [];
  const input = h("input.palette-input", {
    type: "text", placeholder: "Type a command, step or campaign", "aria-label": "Command", role: "combobox",
    "aria-expanded": "true", "aria-controls": "palette-list", "aria-autocomplete": "list", autocomplete: "off", spellcheck: "false",
  });
  const list = h("ul.palette-list", { id: "palette-list", role: "listbox", "aria-label": "Commands" });
  const back = h("div.palette-back", { onmousedown: (e) => e.target === back && close() },
    h("div.palette", { role: "dialog", "aria-modal": "true", "aria-label": "Command palette" }, input, list,
      h("div.palette-foot", h("span", h("kbd", "↑"), h("kbd", "↓"), " move"), h("span", h("kbd", "↵"), " run"), h("span", h("kbd", "esc"), " close"))));

  function close() {
    back.remove();
    openState = null;
    opener?.focus?.();
  }

  function paint() {
    const q = input.value.trim().toLowerCase();
    const words = q.split(/\s+/).filter(Boolean);
    shown = commands().filter((c) => {
      const hay = `${c.group} ${c.label} ${c.sub ?? ""}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    }).slice(0, 60);
    active = Math.min(active, Math.max(0, shown.length - 1));
    let lastGroup = null;
    clear(list, shown.length ? shown.flatMap((c, i) => {
      const head = c.group !== lastGroup ? h("li.palette-group", { role: "presentation" }, c.group) : null;
      lastGroup = c.group;
      return [head, h("li.palette-item", {
        role: "option", id: `pal-${i}`, "aria-selected": String(i === active),
        onmousemove: () => {
          if (active !== i) {
            active = i;
            mark();
          }
        },
        onclick: () => run(i),
      }, h("span.pal-label", c.label), c.sub ? h("span.pal-sub", c.sub) : null, c.hint ? h("kbd", c.hint) : null)];
    }) : h("li.palette-empty", "No command matches. Try “visuals”, “export”, a step name or a campaign."));
    mark();
  }

  function mark() {
    list.querySelectorAll(".palette-item").forEach((el) => el.setAttribute("aria-selected", String(el.id === `pal-${active}`)));
    if (shown.length) input.setAttribute("aria-activedescendant", `pal-${active}`);
    else input.removeAttribute("aria-activedescendant");
    list.querySelector(`#pal-${active}`)?.scrollIntoView({ block: "nearest" });
  }

  function run(i) {
    const c = shown[i];
    if (!c) return;
    close();
    c.run();
  }

  input.addEventListener("input", () => {
    active = 0;
    paint();
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown") active = Math.min(shown.length - 1, active + 1);
    else if (e.key === "ArrowUp") active = Math.max(0, active - 1);
    else if (e.key === "Home") active = 0;
    else if (e.key === "End") active = Math.max(0, shown.length - 1);
    else if (e.key === "Enter") run(active);
    else if (e.key === "Escape") close();
    else if (e.key === "Tab") e.preventDefault();
    else return;
    e.preventDefault();
    mark();
  });
  document.body.append(back);
  openState = { close, repaint: paint };
  paint();
  input.focus();
}

// The palette's list depends on data that may still be loading (NBO offers); repaint when it lands.
export const repaintPalette = () => openState?.repaint();
