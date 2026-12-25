// The two side panels: the App Library on the left, the changes and Apply on the right.

import { useRef } from "preact/hooks";
import * as actions from "./actions.js";
import { startPress } from "./drag.js";
import { html } from "./html.js";
import { ICON } from "./layout.js";
import { joinList, t } from "./i18n.js";
import { describeChange, errorText, eventText, issueText, refusalShort, relativeTime } from "./messages.js";
import { allItems, appIcons, fromView, libraryItem, locate } from "./ops.js";
import { getState, setState, useStore } from "./store.js";
import { Icon, ItemIcon } from "./visuals.js";

const HOME_TYPES = new Set(["User", "System", ""]);

// The line over the list counts what the list shows, after the filter and the search.
const HINTS = { library: "library.hint", home: "library.hint_home", all: "library.hint_all" };

const FILTERS = [
  ["all", "library.filter_all"],
  ["home", "library.filter_home"],
  ["library", "library.filter_library"],
];

// Installed apps for the list. Apps on the home screen carry `where`, where they are in
// the draft, and `iconIds`, their icons there; the filter picks which of the two kinds show.
function libraryApps(state) {
  if (!state.draft) return [];
  const shown = appIcons(state.draft);
  const before = state.baseline ? appIcons(fromView(state.baseline)) : new Map();
  return state.apps
    .filter((app) => HOME_TYPES.has(app.type))
    .map((app) =>
      shown.has(app.id)
        ? { ...app, iconIds: shown.get(app.id), where: whereText(state.draft, shown.get(app.id)[0]) }
        : { ...app, leaving: before.has(app.id) },
    );
}

function whereText(draft, id) {
  const found = locate(draft, id);
  if (!found) return "";
  const place = (c) => (c.s === "dock" ? t("library.where_dock") : t("phone.page", { page: c.p + 1 }));
  if (found.c.s !== "folder") return place(found.c);
  const folder = locate(draft, found.c.fid);
  return t("library.where_folder", { where: folder ? place(folder.c) : "", folder: folder?.item.name || "" });
}

// The app's type, and where it comes from: the App Store, or a guess from its name.
function kindText(app) {
  if (!app.kind) return "";
  const source = t(app.kind_source === "appstore" ? "appstore.source_store" : "appstore.source_guess");
  return `${t(`category.${app.kind}`)} · ${source}`;
}

function KindNote({ app }) {
  const text = kindText(app);
  return text ? html`<span class="lib-kind">${text}</span>` : null;
}

function matches(app, query) {
  return (
    app.name.toLocaleLowerCase().includes(query) ||
    app.id.toLowerCase().includes(query) ||
    (app.kind ? t(`category.${app.kind}`).toLocaleLowerCase().includes(query) : false)
  );
}

// Lookups in the App Store: a switch at the foot of the list, and how far they are.
function StoreFooter({ store }) {
  if (!store) return null;
  let line = null;
  if (store.enabled && store.running) {
    line = store.total
      ? t("appstore.progress", { done: store.done, total: store.total })
      : t("appstore.starting");
  } else if (store.enabled && store.error) {
    line = t("appstore.failed");
  }
  return html`<div class="lib-store">
    <label class="lib-store-toggle" title=${t("appstore.toggle_title")}>
      <input
        type="checkbox"
        checked=${Boolean(store.enabled)}
        onChange=${(e) => actions.setAppStore(e.currentTarget.checked)}
      />
      <span>${t("appstore.toggle")}</span>
    </label>
    ${line ? html`<p class=${`lib-store-line${store.error && !store.running ? " is-error" : ""}`} role="status">${line}</p>` : null}
  </div>`;
}

// Only apps a person installed can be deleted, wherever they are; the phone closes the
// gap an app on the home screen leaves.
function DeleteButton({ app }) {
  const state = getState();
  if (app.type !== "User" || state.server?.showcase) return null;
  return html`<button class="lib-add lib-delete" disabled=${state.job?.state === "running"} title=${t("delete.confirm")} aria-label=${t("library.delete_label", { name: app.name })} onClick=${() => actions.askDelete(app)}>
    <svg viewBox="0 0 24 24"><path d="M4 7h16M6 7l1 12h10l1-12M9 7V4h6v3" /></svg>
  </button>`;
}

function FilterChips({ value }) {
  return html`<div class="lib-filter" role="radiogroup" aria-label=${t("library.filter_label")}>
    ${FILTERS.map(
      ([key, label]) => html`<button
        role="radio"
        aria-checked=${String(value === key)}
        class=${`lib-chip${value === key ? " is-on" : ""}`}
        title=${t(label)}
        onClick=${() => setState({ libraryFilter: key })}
      >
        ${t(label)}
      </button>`,
    )}
  </div>`;
}

// One row for every installed app, on the home screen or not: the same menu, selection
// and drag as on the phone. An app on the home screen moves from where it is.
function AppRow({ app }) {
  const icon = useRef(null);
  const state = getState();
  const found = app.where ? locate(state.draft, app.iconIds[0]) : null;
  const item = found ? found.item : libraryItem(app);
  const from = found ? { c: found.c, i: found.i } : null;
  const selected = state.selected.includes(item.id);
  const page = state.page + 1;
  const openMenu = (x, y) => setState({ menu: { x, y, item, fromLibrary: true } });
  return html`<li
    class=${`lib-row${app.where ? " is-placed" : ""}${selected ? " is-selected" : ""}`}
    onClick=${(event) => {
      if (event.target.closest("button")) return;
      if (state.selecting || event.ctrlKey || event.metaKey) actions.toggleSelected(item);
    }}
    onPointerDown=${(event) => {
      if (event.target.closest("button")) return;
      startPress(event, { item, from, fromList: true, el: icon.current, w: ICON, h: ICON });
    }}
    onContextMenu=${(event) => {
      event.preventDefault();
      openMenu(event.clientX, event.clientY);
    }}
  >
    <div class="lib-icon" ref=${icon}><${Icon} id=${app.id} name=${app.name} /></div>
    <div class="lib-text">
      <span class="lib-name">${app.name}</span>
      <span class="lib-sub">
        ${app.where
          ? html`<button
              class="lib-where"
              title=${t("library.show_title")}
              aria-label=${t("library.show_label", { name: app.name, where: app.where })}
              onClick=${() => actions.reveal(item.id)}
            >
              ${app.where}
            </button>`
          : null}
        ${app.iconIds?.length > 1
          ? html`<span class="lib-note" title=${t("library.icons_title")}>${t("library.icons", { count: app.iconIds.length })}</span>`
          : null}
        ${app.leaving ? html`<span class="lib-note">${t("library.leaving")}</span>` : html`<${KindNote} app=${app} />`}
      </span>
    </div>
    <div class="lib-actions">
      <${DeleteButton} app=${app} />
      ${app.where
        ? null
        : html`<button class="lib-add" title=${t("library.add_title", { page })} aria-label=${t("library.add_label", { name: app.name, page })} onClick=${() => actions.addFromLibrary(app)}>
            <svg viewBox="0 0 16 16"><path d="M8 3v10M3 8h10" /></svg>
          </button>`}
      <button
        class="lib-add lib-more"
        title=${t("phone.options", { name: app.name })}
        aria-label=${t("phone.options", { name: app.name })}
        aria-haspopup="menu"
        onClick=${(event) => {
          event.stopPropagation();
          const rect = event.currentTarget.getBoundingClientRect();
          openMenu(rect.left, rect.bottom + 4);
        }}
      >
        <svg viewBox="0 0 16 16"><circle cx="3.5" cy="8" r="1.3" /><circle cx="8" cy="8" r="1.3" /><circle cx="12.5" cy="8" r="1.3" /></svg>
      </button>
      <span class="grip" aria-hidden="true">
        <svg viewBox="0 0 10 16"><circle cx="3" cy="3" r="1.3" /><circle cx="7" cy="3" r="1.3" /><circle cx="3" cy="8" r="1.3" /><circle cx="7" cy="8" r="1.3" /><circle cx="3" cy="13" r="1.3" /><circle cx="7" cy="13" r="1.3" /></svg>
      </span>
    </div>
  </li>`;
}

// The App Library's width: drag its right edge, or focus the edge and use the arrow
// keys; a double click goes back to the default. The page remembers the last width.
const WIDTH_KEY = "iconshuffle.libraryWidth";
const MIN_WIDTH = 240;
const MAX_WIDTH = 600;
// The phone and the changes panel keep at least this much of the window.
const KEEP_FOR_REST = 760;

function clampWidth(width) {
  const room = Math.max(MIN_WIDTH, Math.min(MAX_WIDTH, window.innerWidth - KEEP_FOR_REST));
  return Math.round(Math.max(MIN_WIDTH, Math.min(room, width)));
}

export function savedLibraryWidth() {
  try {
    const value = Number(localStorage.getItem(WIDTH_KEY));
    return value >= MIN_WIDTH && value <= MAX_WIDTH ? value : null;
  } catch {
    return null;
  }
}

function rememberWidth(width) {
  try {
    if (width) localStorage.setItem(WIDTH_KEY, String(width));
    else localStorage.removeItem(WIDTH_KEY);
  } catch {
    // private windows may refuse; the width then lasts until the page closes
  }
}

function ResizeHandle({ panel }) {
  const state = getState();
  const current = () => state.libraryWidth || panel.current?.getBoundingClientRect().width || 300;
  const set = (width) => setState({ libraryWidth: width === null ? null : clampWidth(width) });
  return html`<div
    class="lib-resize"
    role="separator"
    aria-orientation="vertical"
    aria-label=${t("library.resize_label")}
    aria-valuemin=${MIN_WIDTH}
    aria-valuemax=${MAX_WIDTH}
    aria-valuenow=${Math.round(current())}
    tabindex="0"
    onPointerDown=${(event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      const handle = event.currentTarget;
      const startX = event.clientX;
      const startWidth = current();
      handle.setPointerCapture(event.pointerId);
      handle.classList.add("is-active");
      const move = (e) => set(startWidth + e.clientX - startX);
      const end = () => {
        handle.removeEventListener("pointermove", move);
        handle.removeEventListener("pointerup", end);
        handle.removeEventListener("pointercancel", end);
        handle.classList.remove("is-active");
        rememberWidth(getState().libraryWidth);
      };
      handle.addEventListener("pointermove", move);
      handle.addEventListener("pointerup", end);
      handle.addEventListener("pointercancel", end);
    }}
    onDblClick=${() => {
      set(null);
      rememberWidth(null);
    }}
    onKeyDown=${(event) => {
      const step = event.shiftKey ? 40 : 10;
      const by = { ArrowLeft: -step, ArrowRight: step }[event.key];
      if (!by) return;
      event.preventDefault();
      event.stopPropagation();
      set(current() + by);
      rememberWidth(getState().libraryWidth);
    }}
  ></div>`;
}

export function LibraryPanel() {
  const state = useStore();
  const everything = libraryApps(state);
  const filter = state.libraryFilter || "library";
  const listed = filter === "all" ? everything : everything.filter((app) => Boolean(app.where) === (filter === "home"));
  const query = state.search.trim().toLocaleLowerCase();
  const shown = query
    ? listed.filter((app) => matches(app, query))
    : listed;
  const drag = state.drag;
  const target = drag?.target;
  const dropping = drag && !drag.fromLibrary && !drag.fromList;
  const over = target?.zone === "library";
  const panel = useRef(null);
  return html`<aside
    ref=${panel}
    class=${`panel library${state.drawer === "library" ? " is-open" : ""}${dropping ? " is-drop" : ""}${over ? " is-over" : ""}${over && target.invalid ? " is-refused" : ""}`}
    data-zone="library"
    aria-label=${t("library.title")}
  >
    <${ResizeHandle} panel=${panel} />
    <header class="panel-head">
      <h2>${t("library.title")}</h2>
    </header>
    <p class="panel-hint">
      ${state.draft ? t(HINTS[filter], { count: shown.length }) : t("library.hint_empty")}
    </p>
    <label class="search">
      <svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="9" cy="9" r="5.5" /><path d="m13.2 13.2 3.8 3.8" /></svg>
      <input
        type="search"
        placeholder=${t("library.search")}
        value=${state.search}
        onInput=${(e) => setState({ search: e.currentTarget.value })}
        aria-label=${t("library.search_label")}
      />
    </label>
    ${state.draft ? html`<${FilterChips} value=${filter} />` : null}
    <ul class="lib-list">
      ${shown.map((app) => html`<${AppRow} key=${app.id} app=${app} />`)}
    </ul>
    ${state.draft && !shown.length
      ? html`<div class="empty">
          ${query
            ? t("library.no_match", { query: state.search })
            : filter === "library"
            ? t("library.all_shown")
            : t("library.none_home")}
        </div>`
      : null}
    ${state.draft ? html`<${StoreFooter} store=${state.server?.appstore} />` : null}
    <div class="drop-hint" aria-hidden="true">
      <svg viewBox="0 0 24 24"><path d="M4 7h16M6 7l1 12h10l1-12M9 7V4h6v3" /></svg>
      <span>${over && target.invalid ? refusalShort(target.invalid) : t("library.drop")}</span>
    </div>
  </aside>`;
}

function StatusLine() {
  const state = getState();
  const server = state.server || {};
  const job = state.job?.state === "running" ? state.job : null;
  const wifi = server.connection?.kind === "wifi";
  let tone = "ok";
  let text = server.read?.at
    ? t(wifi ? "status.wifi_read" : "status.usb_read", { time: relativeTime(server.read.at) })
    : t(wifi ? "status.wifi" : "status.usb");
  if (server.demo) {
    tone = "demo";
    text = t("status.demo");
  }
  if (job) {
    tone = "busy";
    text = eventText(job.events[job.events.length - 1], actions.nameOf) || t("status.connecting");
  } else if (server.error && !server.demo) {
    tone = "error";
    text = t("status.error", { reason: errorText(server.error).title });
  } else if (!server.read && !server.demo) {
    tone = "idle";
    text = t("status.not_read");
  }
  return html`<p class=${`status-line tone-${tone}`} role="status">
    <span class="status-dot" aria-hidden="true"></span>${text}
  </p>`;
}

function ChangeIcon({ change }) {
  const state = getState();
  if (change.kind === "pages") {
    return html`<div class="change-glyph"><svg viewBox="0 0 20 20"><rect x="4" y="3" width="12" height="14" rx="2" /></svg></div>`;
  }
  const item =
    (state.draft && allItems(state.draft).find((x) => x.id === change.id)) ||
    (state.baseline && allItems(fromView(state.baseline)).find((x) => x.id === change.id)) || {
      type: change.type,
      id: change.id,
      name: change.name,
      pages: [[]],
    };
  return html`<div class="change-icon"><${ItemIcon} item=${item} /></div>`;
}

function Change({ change }) {
  const state = getState();
  const text = describeChange(change, state.draft);
  const clickable = change.id && !["to_library", "removed", "folder_deleted"].includes(change.kind);
  return html`<li class=${`change tone-${text.tone}`}>
    <button class="change-btn" disabled=${!clickable} onClick=${() => actions.reveal(change.id)} title=${clickable ? t("changes.show") : undefined}>
      <${ChangeIcon} change=${change} />
      <span class="change-text">
        <span class="change-name">${text.title}</span>
        <span class="change-detail">${text.detail}</span>
      </span>
    </button>
  </li>`;
}

function Issues() {
  const state = getState();
  const issues = state.check.issues || [];
  if (!issues.length) return null;
  return html`<div class="issues" role="alert">
    <p class="issues-head">
      ${t("changes.issues", { count: issues.length })}
    </p>
    <ul>
      ${issues.map((issue) => {
        const page = issue.location?.section === "page" ? issue.location.page - 1 : null;
        return html`<li>
          <button class="issue" disabled=${page == null} onClick=${() => page != null && actions.goToPage(page)}>
            ${issueText(issue, actions.nameOf)}
          </button>
        </li>`;
      })}
    </ul>
  </div>`;
}

function summaryText(changes) {
  const count = (kinds) => changes.filter((c) => kinds.includes(c.kind)).length;
  const parts = [];
  const moved = count(["moved", "reordered"]);
  if (moved) parts.push(t("summary.moved", { count: moved }));
  const added = count(["added", "folder_created"]);
  if (added) parts.push(t("summary.added", { count: added }));
  const library = count(["to_library"]);
  if (library) parts.push(t("summary.to_library", { count: library }));
  const removed = count(["removed"]);
  if (removed) parts.push(t("summary.removed", { count: removed }));
  if (!parts.length) return "";
  const text = joinList(parts);
  return t("summary.sentence", { text: text[0].toLocaleUpperCase() + text.slice(1) });
}

export function ChangesPanel() {
  const state = useStore();
  const check = state.check;
  const changes = check.changes || [];
  const running = state.job?.state === "running";
  const ready = state.draft && check.ok && check.dirty && !check.pending && !running;
  let label = t("action.apply");
  if (!state.draft) label = t("action.apply");
  else if (running) label = ["read", "restore-preview"].includes(state.job.kind) ? t("changes.reading") : state.job.kind === "uninstall" ? t("job.working") : t("job.applying");
  else if (!check.ok) label = t("changes.fix", { count: check.issues.length });
  else if (!check.dirty) label = t("changes.none_to_apply");
  return html`<aside class=${`panel changes${state.drawer === "changes" ? " is-open" : ""}`} aria-label=${t("top.changes")}>
    <header class="panel-head">
      <h2>${t("top.changes")}</h2>
      <div class="head-actions">
        <button class="icon-btn" title=${t("changes.undo_title")} aria-label=${t("action.undo")} disabled=${!state.past.length} onClick=${actions.undo}>
          <svg viewBox="0 0 20 20"><path d="M7.5 5 3.5 9l4 4" /><path d="M4 9h8a4.5 4.5 0 0 1 0 9h-2" /></svg>
        </button>
        <button class="icon-btn" title=${t("changes.redo_title")} aria-label=${t("changes.redo")} disabled=${!state.future.length} onClick=${actions.redo}>
          <svg viewBox="0 0 20 20"><path d="m12.5 5 4 4-4 4" /><path d="M16 9H8a4.5 4.5 0 0 0 0 9h2" /></svg>
        </button>
      </div>
    </header>
    <${StatusLine} />
    <${Issues} />
    ${changes.length
      ? html`<ul class="change-list">${changes.map((change, i) => html`<${Change} key=${`${change.kind}-${change.id || i}`} change=${change} />`)}</ul>`
      : html`<div class="changes-empty">
          <p><strong>${t("changes.empty_title")}</strong></p>
          <p>${t("changes.empty_text")}</p>
        </div>`}
    <footer class="apply-bar">
      ${changes.length ? html`<div class="summary">${summaryText(changes)}</div>` : null}
      <button class="btn btn-apply" disabled=${!ready} onClick=${actions.openApply}>
        ${running ? html`<span class="spinner small"></span>` : null}${label}
      </button>
      <div class="apply-note">
        ${ready ? t("changes.apply_note") : ""}
        ${state.past.length && changes.length
          ? html`<button class="link-btn" onClick=${actions.discardChanges}>${t("changes.discard")}</button>`
          : null}
      </div>
    </footer>
  </aside>`;
}
