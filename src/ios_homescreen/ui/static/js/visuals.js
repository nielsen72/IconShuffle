// How items look: app icons (real ones from the phone, or a placeholder), folders,
// widgets, web clips and web apps.

import { html } from "./html.js";
import { useEffect, useState } from "preact/hooks";
import { iconUrl } from "./api.js";
import { t } from "./i18n.js";
import { appIcons } from "./ops.js";
import { getState } from "./store.js";

function hash(text) {
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

// A flat, muted colour per id for icons that have not arrived yet.
export function placeholderColor(id) {
  const hue = hash(id || "?") % 360;
  return `hsl(${hue} 32% 46%)`;
}

function initial(name) {
  const letter = (name || "?").trim().match(/[\p{L}\p{N}]/u);
  return letter ? letter[0].toUpperCase() : "?";
}

export function hasIcon(id) {
  return getState().icons.available.has(id);
}

// The icon square. `id` picks the image; `name` the placeholder letter.
export function Icon({ id, name, kind = "app", dim = false }) {
  const [failed, setFailed] = useState(false);
  const available = hasIcon(id) && !failed;
  useEffect(() => setFailed(false), [id]);
  if (available) {
    return html`<img
      class=${`icon-img${dim ? " is-dim" : ""}`}
      src=${iconUrl(id)}
      alt=""
      draggable="false"
      loading="lazy"
      onError=${() => setFailed(true)}
    />`;
  }

  const glyph = kind === "webclip" || kind === "webapp" ? globe : null;
  return html`<div
    class=${`icon-fallback${dim ? " is-dim" : ""}`}
    style=${{ background: placeholderColor(id) }}
  >
    ${glyph || html`<span>${initial(name)}</span>`}
  </div>`;
}

const globe = html`<svg viewBox="0 0 24 24" class="glyph" aria-hidden="true">
  <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" stroke-width="1.6" />
  <ellipse cx="12" cy="12" rx="3.6" ry="8.5" fill="none" stroke="currentColor" stroke-width="1.4" />
  <path d="M3.5 12h17M5 8h14M5 16h14" stroke="currentColor" stroke-width="1.3" fill="none" />
</svg>`;

const cloud = html`<svg viewBox="0 0 24 24" aria-hidden="true">
  <path d="M7.5 18h9.2a3.8 3.8 0 0 0 .4-7.6A5.2 5.2 0 0 0 7 9.6 4.2 4.2 0 0 0 7.5 18z" fill="currentColor" />
  <path d="M12 10.5v5m0 0-2-2m2 2 2-2" stroke="#1d2433" stroke-width="1.6" fill="none" stroke-linecap="round" />
</svg>`;

const copies = html`<svg viewBox="0 0 24 24" aria-hidden="true">
  <rect x="4" y="4" width="11" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="2" />
  <path d="M19 9.5v6.5a3 3 0 0 1-3 3H9.5" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
</svg>`;

export function ItemIcon({ item }) {
  if (item.type === "folder") return html`<${FolderIcon} item=${item} />`;
  if (item.type === "widget") {
    const shown = shownWidget(item);
    return html`<${Icon} id=${shown.app || item.id} name=${shown.name || item.name} />`;
  }
  if (item.extra_of) return html`<${Icon} id=${item.app} name=${item.extra_of} />`;
  return html`<${Icon} id=${item.id} name=${item.name} kind=${item.type} dim=${item.offloaded} />`;
}

export function FolderIcon({ item }) {
  const first = (item.pages[0] || []).slice(0, 9);
  return html`<div class="folder-icon">
    <div class="folder-grid">
      ${first.map(
        (inner) => html`<div class="folder-mini" key=${inner.id}><${ItemIcon} item=${inner} /></div>`,
      )}
    </div>
  </div>`;
}

// An item's name, for titles and messages: an extra icon says that it is one.
export function itemName(item) {
  return item.extra_of ? t("item.extra_icon", { name: item.extra_of }) : item.name;
}

// Badges for items that are not plain apps.
export function Badge({ item }) {
  if (item.offloaded) return html`<span class="badge badge-cloud" title=${t("badge.offloaded")}>${cloud}</span>`;
  if (item.type === "webclip") return html`<span class="badge" title=${t("badge.webclip")}>${globe}</span>`;
  if (item.extra_of) {
    // On its own it is just the app's icon; next to another one it is a duplicate.
    const { draft } = getState();
    const twice = draft && (appIcons(draft).get(item.app) || []).length > 1;
    return twice ? html`<span class="badge badge-extra" title=${t("badge.extra_icon", { name: item.extra_of })}>${copies}</span>` : null;
  }
  if (item.type === "webapp" && !item.extra_icon) return html`<span class="badge" title=${t("badge.webapp")}>${globe}</span>`;
  return null;
}

// The widgets of a widget or stack: [{ app, name, kind }]. Older views only had `apps`.
function widgetsOf(item) {
  if (item.widgets?.length) return item.widgets;
  const app = item.apps?.[0] || null;
  const name = app ? getState().apps.find((a) => a.id === app)?.name || "" : "";
  return [{ app, name: name || item.name, kind: "" }];
}

// The widget a stack shows on the phone (the one picked there), or the only one.
export function shownWidget(item) {
  const widgets = widgetsOf(item);
  return widgets[Math.min(Math.max(item.selected || 0, 0), widgets.length - 1)];
}

// The name under a widget: its app's, like on the phone.
export function widgetLabel(item) {
  return shownWidget(item).name || item.name;
}


// The phone does not say what a widget shows, so the tile does not pretend to: it has
// the widget's real size and corners, its app's icon, and the widget's name when the
// identifier gives one. A stack shows its other cards behind it and a dot per widget.
export function WidgetTile({ item }) {
  const widgets = widgetsOf(item);
  const shown = shownWidget(item);
  const stack = widgets.length > 1;
  const title = shown.kind || shown.name || item.name;
  const size = ["small", "medium", "large", "extraLarge"].includes(item.size) ? item.size : "small";
  let note = t(`widget.${size}`);
  if (stack) note = t("widget.stack", { count: widgets.length });
  else if (shown.kind && shown.name) note = shown.name;
  return html`<div class=${`widget widget-${item.size}${stack ? " is-stack" : ""}`}>
    ${stack ? html`<div class="widget-behind" aria-hidden="true"></div>` : null}
    <div class="widget-tile">
      <div class="widget-icon">${shown.app ? html`<${Icon} id=${shown.app} name=${shown.name} />` : null}</div>
      ${stack && item.size !== "small"
        ? html`<div class="widget-members" title=${widgets.map((w) => w.kind || w.name).join(", ")}>
            ${widgets.map((w, i) => html`<div class="widget-member" key=${i}>${w.app ? html`<${Icon} id=${w.app} name=${w.name} />` : null}</div>`)}
          </div>`
        : null}
      ${stack
        ? html`<div class="widget-dots" aria-hidden="true">
            ${widgets.map((w, i) => html`<span class=${w === shown ? "is-current" : ""} key=${i}></span>`)}
          </div>`
        : null}
      <div class="widget-text">
        <div class="widget-title">${title}</div>
        <div class="widget-note">${note}</div>
      </div>
    </div>
  </div>`;
}

export function Visual({ item }) {
  if (item.type === "widget") return html`<${WidgetTile} item=${item} />`;
  if (item.type === "folder") return html`<${FolderIcon} item=${item} />`;
  return html`<${ItemIcon} item=${item} />`;
}
