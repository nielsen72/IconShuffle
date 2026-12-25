// Everything the UI does: edits with undo/redo, validation, and the device jobs.

import { ApiError, followJob, get, post } from "./api.js";
import { configureDrag } from "./drag.js";
import { categoryNames } from "./folders.js";
import { MAX_PAGES, PAGE_CELLS, pageCells } from "./layout.js";
import { t } from "./i18n.js";
import { apiErrorText, refusalText } from "./messages.js";
import * as ops from "./ops.js";
import { getState, initState, setState } from "./store.js";
import { itemName } from "./visuals.js";

const HISTORY_LIMIT = 200;

initState({
  boot: "loading",
  server: null,
  baseline: null,
  // The read the draft was made from (its fingerprint); Apply sends it, so the server can
  // tell when the phone changed since, whatever was read in between.
  base: null,
  apps: [],
  draft: null,
  removed: [],
  past: [],
  future: [],
  page: 0,
  openFolder: null,
  drag: null,
  selecting: false,
  selected: [],
  dragPages: null,
  check: { ok: true, issues: [], changes: [], summary: null, dirty: false, pending: false },
  job: null,
  dialog: null,
  menu: null,
  toasts: [],
  search: "",
  appleStarting: false,
  // The App Library list: "library" (not on the home screen), "home" or "all".
  libraryFilter: "library",
  // The App Library's width in pixels, when the person dragged its edge; null is the default.
  libraryWidth: null,
  icons: { available: new Set(), pending: false },
  wallpaper: null,
  flash: null,
  drawer: null,
});

// ------------------------------------------------------------------ helpers

export function nameOf(id) {
  const state = getState();
  const found = state.draft && ops.allItems(state.draft).find((item) => item.id === id);
  if (found) return itemName(found);
  const inBaseline = state.baseline && ops.allItems(ops.fromView(state.baseline)).find((x) => x.id === id);
  if (inBaseline) return itemName(inBaseline);
  return state.apps.find((app) => app.id === id)?.name || id;
}

let toastId = 0;
export function toast(text, options = {}) {
  toastId += 1;
  const entry = { id: toastId, text, tone: options.tone || "info", action: options.action || null };
  setState((state) => ({ toasts: [...state.toasts.slice(-3), entry] }));
  setTimeout(() => dismissToast(entry.id), options.duration || 5000);
}

export function dismissToast(id) {
  setState((state) => ({ toasts: state.toasts.filter((entry) => entry.id !== id) }));
}

function explain(problem) {
  return refusalText(problem, nameOf);
}

function stuckHint(item) {
  showProblem({ code: "not_removable", details: { id: item.id, kind: item.type, extra_icon: Boolean(item.extra_icon), name: itemName(item) } });
}

function clampPage(page, draft) {
  return Math.max(0, Math.min(page, Math.max(0, draft.pages.length - 1)));
}

// ------------------------------------------------------------------ history

export function commit(draft, { removed, label, base } = {}) {
  const state = getState();
  const tidy = ops.tidyFolders(draft);
  const past = [...state.past, { draft: state.draft, removed: state.removed, base: state.base, page: state.page }].slice(-HISTORY_LIMIT);
  let openFolder = state.openFolder;
  if (openFolder && !ops.findFolder(tidy, openFolder.id)) openFolder = null;
  setState({
    draft: tidy,
    removed: removed ?? state.removed,
    base: base ?? state.base,
    past,
    future: [],
    openFolder,
    page: clampPage(state.page, tidy),
    menu: null,
  });
  scheduleCheck();
  if (label) toast(label, { action: { label: t("action.undo"), run: undo } });
  if (state.draft) {
    for (const [app, twin] of ops.possibleTwins(state.draft, tidy)) {
      toast(t("toast.maybe_twice", { name: app.name, other: itemName(twin) }), { tone: "warning", duration: 9000 });
    }
  }
}

export function undo() {
  const state = getState();
  const last = state.past[state.past.length - 1];
  if (!last || state.drag) return;
  setState({
    draft: last.draft,
    removed: last.removed,
    base: last.base,
    page: clampPage(last.page, last.draft),
    past: state.past.slice(0, -1),
    future: [{ draft: state.draft, removed: state.removed, base: state.base, page: state.page }, ...state.future],
    openFolder: null,
    menu: null,
  });
  scheduleCheck();
}

export function redo() {
  const state = getState();
  const next = state.future[0];
  if (!next || state.drag) return;
  setState({
    draft: next.draft,
    removed: next.removed,
    base: next.base,
    page: clampPage(next.page, next.draft),
    past: [...state.past, { draft: state.draft, removed: state.removed, base: state.base, page: state.page }],
    future: state.future.slice(1),
    openFolder: null,
    menu: null,
  });
  scheduleCheck();
}

export function discardChanges() {
  const state = getState();
  if (!state.baseline) return;
  commit(ops.fromView(state.baseline), { removed: [], base: state.baseline.fingerprint, label: t("toast.discarded") });
  setState({ page: 0, dialog: null });
}

// ------------------------------------------------------------------ validation

let checkTimer = null;
let checkSeq = 0;

export function scheduleCheck() {
  clearTimeout(checkTimer);
  setState((state) => ({ check: { ...state.check, pending: true } }));
  checkTimer = setTimeout(runCheck, 120);
}

async function runCheck() {
  const state = getState();
  if (!state.draft) return;
  checkSeq += 1;
  const seq = checkSeq;
  try {
    const result = await post("/api/plan", { layout: ops.toLayout(state.draft), remove: state.removed });
    if (seq === checkSeq) setState({ check: { ...result, pending: false } });
  } catch (error) {
    if (seq === checkSeq) {
      setState((s) => ({ check: { ...s.check, pending: false } }));
      if (error.code !== "no_read") toast(apiErrorText(error), { tone: "error" });
    }
  }
}

// ------------------------------------------------------------------ server state

function adopt(server, { reset }) {
  const state = getState();
  const view = server.read?.view || null;
  const patch = { server, baseline: view, apps: server.read?.apps || [], boot: "ready" };
  if (view && (reset || !state.draft)) {
    // Showcase mode can start from another layout than the one changes are counted from.
    const draft = ops.fromView(server.read.draft || view);
    Object.assign(patch, {
      draft,
      base: view.fingerprint,
      removed: [],
      past: [],
      future: [],
      page: clampPage(state.page, draft),
      openFolder: null,
      selecting: false,
      selected: [],
    });
  }
  setState(patch);
  if (view) scheduleCheck();
  if (server.icons) adoptIcons(server.icons);
  adoptStore(server.appstore, Boolean(view));
}

// ------------------------------------------------------------------ App Store types

// Asked once, after the first read: may the editor look up app types in the App Store?
// While lookups run, the state is fetched again now and then to show the progress and
// the types found so far.
const STORE_POLL_MS = 2000;
let storeAsked = false;
let storeTimer = null;

function adoptStore(store, read) {
  if (store && store.enabled === null && read && !storeAsked && !getState().dialog) {
    storeAsked = true;
    setState({ dialog: { kind: "appstore" } });
  }
  if (store?.running && !storeTimer) {
    storeTimer = setTimeout(async () => {
      storeTimer = null;
      try {
        await reload(false);
      } catch {
        // the next read or reload tries again
      }
    }, STORE_POLL_MS);
  }
}

function storeCountry() {
  try {
    return new Intl.Locale(navigator.language).maximize().region || null;
  } catch {
    return null;
  }
}

export async function setAppStore(enabled) {
  setState({ dialog: null });
  try {
    const { appstore } = await post("/api/appstore", { enabled, country: storeCountry() });
    setState((state) => ({ server: state.server && { ...state.server, appstore } }));
    await reload(false);
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
  }
}

function adoptIcons(icons) {
  setState({
    icons: { available: new Set(icons.available), pending: icons.pending },
    wallpaper: icons.wallpaper || null,
  });
  if (icons.pending) setTimeout(pollIcons, 1000);
}

let polling = false;
async function pollIcons() {
  if (polling) return;
  polling = true;
  try {
    adoptIcons(await get("/api/icons"));
  } catch {
    // the next read or reload tries again
  } finally {
    polling = false;
  }
}

export async function boot() {
  try {
    const server = await get("/api/state");
    adopt(server, { reset: true });
    // The editor starts the first read itself, so it is often still running here.
    if (server.job && server.job.state === "running") await settle(server.job);
  } catch (error) {
    setState({ boot: "ready", server: { error: { title: t("error.no_server"), steps: [], detail: error.message } } });
  }
}

async function reload(reset) {
  adopt(await get("/api/state"), { reset });
}

// ------------------------------------------------------------------ jobs

async function follow(job) {
  setState({ job });
  const finished = await followJob(job.event_count ?? job.events.length, (event) =>
    setState((state) => ({ job: state.job && { ...state.job, events: [...state.job.events, event] } })),
  );
  if (finished) setState((state) => ({ job: { ...finished, events: state.job?.events || finished.events } }));
  return finished;
}

// Every job ends here: follow it, then take the server's state, so a failure always
// reaches the screen (the error card, or a dialog when a layout is already shown).
async function settle(job) {
  const hadRead = Boolean(getState().baseline);
  const finished = await follow(job);
  const done = finished?.state === "done";
  // After "applied" the phone matches the draft: start fresh from the new read.
  const untouched = done && !isDirty() && !getState().check.pending;
  // Deleting an app leaves the layout alone, so edits in the draft are kept.
  const reset = job.kind === "uninstall" ? untouched : job.kind === "read" ? done : finished?.result?.status === "applied";
  try {
    await reload(reset);
  } catch (error) {
    setState((state) => ({
      boot: "ready",
      server: {
        ...(state.server || {}),
        error: {
          title: t("error.no_server"),
          steps: [t("error.no_server_step")],
          detail: error.message,
        },
      },
    }));
    return finished;
  }
  if (job.kind === "read" && !done && hadRead && finished?.error) {
    setState({ dialog: { kind: "error", error: finished.error } });
  }
  return finished;
}

function isDirty() {
  const state = getState();
  return state.check.dirty || state.removed.length > 0;
}

export function readFromPhone({ confirmed = false } = {}) {
  if (!confirmed && isDirty()) {
    setState({ dialog: { kind: "confirm-read" } });
    return;
  }
  setState({ dialog: null });
  runRead();
}

async function runRead() {
  let job;
  try {
    ({ job } = await post("/api/read"));
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
    return;
  }
  const finished = await settle(job);
  if (finished?.state === "done") toast(t("toast.read_done"), { tone: "success" });
  return finished;
}

// Windows: the Microsoft Store version of Apple Devices carries Apple Mobile Device
// Service, which may only run while the app does. Open the app, then read again until the
// service answers; it takes a few seconds to start.
const APPLE_TRIES = 6;
const APPLE_WAIT_MS = 3000;

export async function startAppleDevices() {
  if (getState().appleStarting) return;
  setState({ appleStarting: true, dialog: null });
  try {
    try {
      await post("/api/apple-devices/start", {});
    } catch (error) {
      toast(t(error?.code === "apple_devices_missing" ? "apple.missing" : "apple.failed"), { tone: "error" });
      return;
    }
    toast(t("apple.started"));
    for (let attempt = 0; attempt < APPLE_TRIES; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, APPLE_WAIT_MS));
      const finished = await runRead();
      if (finished?.error?.code !== "usbmuxd_unreachable") return;
    }
  } finally {
    setState({ appleStarting: false });
  }
}

export function openApply() {
  const state = getState();
  if (!state.check.ok || !state.check.dirty || state.check.pending) return;
  if (state.server?.showcase) {
    setState({ dialog: { kind: "showcase" }, drawer: null });
    return;
  }
  setState({ dialog: { kind: "apply" }, drawer: null });
}

export async function startApply({ force = false } = {}) {
  const state = getState();
  let job;
  try {
    ({ job } = await post("/api/apply", { layout: ops.toLayout(state.draft), remove: state.removed, base: state.base, force }));
  } catch (error) {
    if (error instanceof ApiError && error.data.issues) {
      setState({ check: { ...state.check, ok: false, issues: error.data.issues }, dialog: null });
      toast(t("toast.apply_issues"), { tone: "error" });
    } else {
      toast(apiErrorText(error), { tone: "error" });
    }
    return;
  }
  setState({ dialog: { kind: "job", jobKind: "apply" } });
  await settle(job);
}

// Reads the phone and shows what the backup would change; the person confirms that list.
export async function previewRestore(name) {
  let job;
  try {
    ({ job } = await post("/api/backups/preview", { name }));
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
    return;
  }
  const finished = await settle(job);
  if (getState().dialog?.kind !== "backups") return;
  if (finished?.state === "done") setState((state) => ({ dialog: { ...state.dialog, preview: finished.result } }));
  else if (finished?.error) setState({ dialog: { kind: "error", error: finished.error, closeOnly: true } });
}

export function closePreview() {
  setState((state) => ({ dialog: { ...state.dialog, preview: null } }));
}

export async function restoreBackup(preview) {
  const name = preview.backup;
  let job;
  try {
    ({ job } = await post("/api/backups/restore", {
      name,
      expected: preview.expected,
      other_device: Boolean(preview.other_device),
    }));
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
    return;
  }
  setState({ dialog: { kind: "job", jobKind: "restore", backup: name } });
  await settle(job);
}

export function askDelete(app) {
  setState({ dialog: { kind: "confirm-delete", app }, menu: null });
}

// A deleted app leaves the draft and its undo history, so no step can bring it back.
function forgetApp(id) {
  // Its extra icons go with it.
  // So do the widgets that left the phone with it, by the read after the delete.
  const left = new Set(ops.allItems(ops.fromView(getState().baseline || {})).map((item) => item.id));
  const goes = (item) =>
    ops.appOf(item) === id || (item.type === "widget" && (item.apps || []).includes(id) && !left.has(item.id));
  const drop = (draft) => ops.tidyFolders(ops.removeAll(draft, ops.allItems(draft).filter(goes)));
  const step = (entry) => ({ ...entry, draft: drop(entry.draft) });
  const state = getState();
  if (!state.draft) return;
  setState({
    draft: drop(state.draft),
    past: state.past.map(step),
    future: state.future.map(step),
    selected: state.selected.filter((x) => x !== id),
  });
  scheduleCheck();
}

// Deletes the app and its data from the phone, at once and for good.
export async function deleteApp(app) {
  setState({ dialog: null });
  let job;
  try {
    ({ job } = await post("/api/apps/delete", { id: app.id }));
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
    return;
  }
  const finished = await settle(job);
  if (finished?.state === "done") {
    forgetApp(app.id);
    toast(t("toast.deleted", { name: app.name }), { tone: "success" });
  }
  else if (finished?.error) setState({ dialog: { kind: "error", error: finished.error, closeOnly: true } });
}

export async function openBackups() {
  setState({ dialog: { kind: "backups", backups: null } });
  try {
    const { backups } = await get("/api/backups");
    setState((state) => (state.dialog?.kind === "backups" ? { dialog: { ...state.dialog, backups } } : null));
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
  }
}

// ------------------------------------------------------------------ files

export async function exportLayout() {
  const state = getState();
  if (!state.draft) return;
  try {
    const { toml } = await post("/api/export", { layout: ops.toLayout(state.draft), remove: state.removed });
    const url = URL.createObjectURL(new Blob([toml], { type: "application/toml" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "layout.toml";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(t("toast.exported", { file: "layout.toml" }), { tone: "success" });
  } catch (error) {
    if (error.data?.issues) toast(t("toast.export_issues"), { tone: "error" });
    else toast(apiErrorText(error), { tone: "error" });
  }
}

export async function importLayout(file) {
  let text;
  try {
    text = await file.text();
  } catch {
    toast(t("toast.file_unreadable"), { tone: "error" });
    return;
  }
  try {
    const result = await post("/api/import", { toml: text });
    if (result.removed.length) {
      setState({ dialog: { kind: "confirm-import", result, file: file.name } });
    } else {
      useImported(result);
    }
  } catch (error) {
    if (error.data?.issues) {
      setState({ dialog: { kind: "import-issues", issues: error.data.issues, file: file.name } });
    } else {
      toast(apiErrorText(error), { tone: "error" });
    }
  }
}

export function useImported(result) {
  const state = getState();
  const removed = [...new Set([...state.removed, ...result.removed.map((x) => x.id)])];
  commit(ops.fromView(result.view), { removed, base: state.baseline?.fingerprint, label: t("toast.imported") });
  setState({ dialog: null, page: 0 });
}

// ------------------------------------------------------------------ edits

let sortConfirmed = false;

// A draft change like any other: the change list shows the moves and nothing
// reaches the phone until Apply. The server sorts so the same code serves the CLI.
export async function sortAZ({ confirmed = false } = {}) {
  const state = getState();
  if (!state.draft || state.drag) return;
  // Hidden pages look like any other here, and sorting deals their apps out over all pages.
  if (!confirmed && !sortConfirmed && state.draft.pages.filter((page) => page.length).length > 1) {
    setState({ dialog: { kind: "confirm-sort" }, menu: null });
    return;
  }
  sortConfirmed = true;
  setState({ dialog: null });
  try {
    const { layout } = await post("/api/sort", { layout: ops.toLayout(state.draft) });
    commit(ops.fromView(layout), { label: t("toast.sorted") });
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
  }
}

let folderSeq = 0;

// Ask the server which folders the loose apps could go in, and show them for review.
export async function openFolders({ keepFirst = false } = {}) {
  const state = getState();
  if (!state.draft || state.drag) return;
  folderSeq += 1;
  const seq = folderSeq;
  setState({ dialog: { kind: "folders", apps: null, keepFirst }, menu: null });
  try {
    const { apps } = await post("/api/folders/suggest", {
      layout: ops.toLayout(state.draft),
      names: categoryNames(),
      keep_first_page: keepFirst,
    });
    if (seq !== folderSeq) return;
    setState((s) => (s.dialog?.kind === "folders" ? { dialog: { ...s.dialog, apps } } : null));
  } catch (error) {
    setState((s) => (s.dialog?.kind === "folders" ? { dialog: null } : null));
    toast(apiErrorText(error), { tone: "error" });
  }
}

export async function makeFolders(groups) {
  const { draft } = getState();
  setState({ dialog: null });
  try {
    const { layout } = await post("/api/folders", { layout: ops.toLayout(draft), groups });
    commit(ops.fromView(layout), { label: t("toast.folders_made", { count: groups.length }) });
  } catch (error) {
    toast(apiErrorText(error), { tone: "error" });
  }
}

export function dropItem(source, target, base) {
  const { item, items } = source;
  if (items.length > 1) return dropMany(items, target, base);
  if (target.zone === "library") {
    if (ops.STUCK.has(item.type)) return stuckHint(item);
    if (ops.REMOVABLE.has(item.type)) return askRemove(item, base);
    return commit(base, { label: t("toast.to_library", { name: item.name }) });
  }
  if (target.zone === "merge") {
    const target_ = ops.locate(base, target.targetId)?.item;
    const { draft, folderId } = ops.mergeInto(base, target.targetId, item, t("folder.new_name"));
    if (!folderId) return;
    commit(draft);
    if (target_ && target_.type !== "folder") {
      const where = ops.locate(getState().draft, folderId);
      if (where) setState({ openFolder: { id: folderId, page: 0, editing: true } });
    }
    return;
  }
  const draft = ops.insert(base, target.c, target.index, item);
  if (target.c.s === "page") setState({ page: target.c.p });
  commit(draft);
}

// ------------------------------------------------------------------ several at once

export function selectedItems() {
  const { draft, apps, selected } = getState();
  return draft && selected.length ? ops.pick(draft, apps, selected) : [];
}

export function toggleSelected(item) {
  if (!ops.selectable(item)) return toast(t("select.no_widgets"), { tone: "warning" });
  setState(({ selected }) => ({
    selecting: true,
    selected: selected.includes(item.id) ? selected.filter((id) => id !== item.id) : [...selected, item.id],
    menu: null,
  }));
}

export function startSelecting() {
  setState({ selecting: true, selected: [] });
}

export function stopSelecting() {
  setState({ selecting: false, selected: [], menu: null });
}

function dropMany(items, target, base) {
  if (target.zone === "library") return manyToLibrary(items);
  let draft;
  if (target.zone === "merge") draft = ops.mergeInto(base, target.targetId, items, t("folder.new_name")).draft;
  else draft = ops.insert(base, target.c, target.index, items);
  if (target.c.s === "page") setState({ page: target.c.p });
  stopSelecting();
  commit(draft);
}

export function moveMany(items, c) {
  const base = ops.tidyFolders(ops.removeAll(getState().draft, items));
  const reason = ops.blockReason(base, items, c);
  if (reason) return showProblem(reason);
  dropMany(items, { zone: c.s, c, index: ops.getList(base, c).length }, base);
}

export function manyIntoFolder(items, folder) {
  dropMany(items, { zone: "merge", c: {}, targetId: folder.id }, ops.removeAll(getState().draft, items));
}

// The new folder goes where the first of them was on a page, else last on this page.
export function manyIntoNewFolder(items) {
  const state = getState();
  const base = ops.removeAll(state.draft, items);
  const folder = { type: "folder", id: ops.newFolderId(), name: t("folder.new_name"), cells: 1, pages: [items] };
  const where = items.map((item) => ops.locate(state.draft, item.id)).find((found) => found?.c.s === "page");
  const c = where ? where.c : { s: "page", p: state.page };
  const gone = new Set(items.map((item) => item.id));
  const index = where ? state.draft.pages[c.p].slice(0, where.i).filter((x) => !gone.has(x.id)).length : Infinity;
  const reason = ops.blockReason(base, folder, c);
  if (reason) return showProblem(reason);
  stopSelecting();
  commit(ops.insert(base, c, index, folder));
  setState({ page: c.p, openFolder: { id: folder.id, page: 0, editing: true } });
}

export function manyToLibrary(items) {
  const draft = getState().draft;
  if (items.some((item) => item.type === "folder")) return showProblem({ code: "folder_to_library" });
  const stuck = items.find((item) => ops.STUCK.has(item.type));
  if (stuck) return stuckHint(stuck);
  const count = items.filter((item) => ops.locate(draft, item.id)).length;
  stopSelecting();
  if (count) commit(ops.removeAll(draft, items), { label: t("toast.many_to_library", { count }) });
}

export function showProblem(problem) {
  toast(explain(problem), { tone: "warning" });
}

configureDrag({ drop: dropItem, message: showProblem });

export function askRemove(item, base = null) {
  setState({ dialog: { kind: "confirm-remove", item, base }, menu: null });
}

// Only widgets get here: they are the one kind a write can remove.
export function confirmRemove() {
  const state = getState();
  const { item, base } = state.dialog;
  const next = base || ops.removeId(state.draft, item.id).draft;
  setState({ dialog: null });
  commit(next, {
    removed: [...new Set([...state.removed, item.id])],
    label: t("toast.widget_removed", { name: item.name }),
  });
}

// The minus badge / Delete key / menu: apps go to the App Library, widgets ask first,
// web clips and web apps cannot go (the iPhone puts them back).
export function sendAway(item) {
  if (item.type === "folder") {
    const stuck = item.pages.flat().find((x) => ops.STUCK.has(x.type));
    if (stuck) {
      toast(t("toast.folder_stuck", { folder: item.name, name: itemName(stuck) }), { tone: "warning", duration: 7000 });
      return;
    }
    return commit(ops.removeId(getState().draft, item.id).draft, {
      label: t("toast.folder_to_library", { name: item.name }),
    });
  }
  if (ops.STUCK.has(item.type)) return stuckHint(item);
  if (ops.REMOVABLE.has(item.type)) return askRemove(item);
  commit(ops.removeId(getState().draft, item.id).draft, { label: t("toast.to_library", { name: item.name }) });
}

export function addFromLibrary(app) {
  const state = getState();
  if (!state.draft) return;
  const page = state.draft.pages[state.page] || [];
  const item = ops.libraryItem(app);
  if (pageCells(page) + 1 > PAGE_CELLS) {
    return showProblem({ code: "page_full", refused: true, location: { page: state.page + 1 }, details: { cells: PAGE_CELLS + 1, capacity: PAGE_CELLS } });
  }
  commit(ops.insert(state.draft, { s: "page", p: state.page }, page.length, item));
  flash(app.id);
}

export function moveTo(item, c) {
  const state = getState();
  const base = ops.removeId(state.draft, item.id).draft;
  const reason = ops.blockReason(base, item, c);
  if (reason) return showProblem(reason);
  const list = ops.getList(base, c);
  commit(ops.insert(base, c, list.length, item));
  if (c.s === "page") setState({ page: c.p });
  flash(item.id);
}

export function intoNewFolder(item) {
  const state = getState();
  const where = ops.locate(state.draft, item.id);
  if (!where || where.c.s === "folder") return;
  const folder = { type: "folder", id: ops.newFolderId(), name: t("folder.new_name"), cells: 1, pages: [[item]] };
  const list = [...ops.getList(state.draft, where.c)];
  list[where.i] = folder;
  commit(ops.setList(state.draft, where.c, list));
  setState({ openFolder: { id: folder.id, page: 0, editing: true } });
}

export function openFolder(id, editing = false) {
  setState({ openFolder: { id, page: 0, editing }, menu: null });
}

export function closeFolder() {
  setState({ openFolder: null });
}

export function renameFolder(id, name) {
  const state = getState();
  const clean = name.trim();
  const found = ops.findFolder(state.draft, id);
  if (!found) return;
  if (!clean) {
    showProblem({ code: "folder_name_missing" });
    return;
  }
  if (clean !== found.item.name) commit(ops.renameFolder(state.draft, id, clean));
}

export function ungroupFolder(item) {
  const state = getState();
  const next = ops.ungroup(state.draft, item.id);
  if (!next) {
    toast(t("toast.no_room_unpack", { name: item.name }), { tone: "warning" });
    return;
  }
  commit(next, { label: t("toast.unpacked", { name: item.name }) });
}

export function addPage() {
  const state = getState();
  if (state.draft.pages.length >= MAX_PAGES) {
    return showProblem({ code: "too_many_pages", refused: true, details: { capacity: MAX_PAGES } });
  }
  const at = state.page + 1;
  commit(ops.addPage(state.draft, at));
  setState({ page: at });
}

export function removePage() {
  const state = getState();
  if (state.draft.pages[state.page]?.length || state.draft.pages.length <= 1) return;
  commit(ops.removePage(state.draft, state.page));
}

export function goToPage(page) {
  const state = getState();
  const count = state.draft ? state.draft.pages.length : 0;
  if (page < 0 || page >= count) return;
  setState({ page, openFolder: null, menu: null });
}

export function flash(id) {
  setState({ flash: { id, at: Date.now() } });
  setTimeout(() => setState((state) => (state.flash?.id === id ? { flash: null } : null)), 1600);
}

// Jump to where a change happened.
export function reveal(id) {
  const state = getState();
  const where = ops.locate(state.draft, id);
  if (!where) return;
  if (where.c.s === "page") setState({ page: where.c.p, openFolder: null });
  if (where.c.s === "folder") {
    const folder = ops.locate(state.draft, where.c.fid);
    if (folder?.c.s === "page") setState({ page: folder.c.p });
    setState({ openFolder: { id: where.c.fid, page: where.c.fp, editing: false } });
  }
  setState({ drawer: null });
  flash(id);
}
