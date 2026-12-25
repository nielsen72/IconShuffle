// Pure edits on a draft layout: { dock: [item], pages: [[item]] }.
// A folder is { type: "folder", id, name, pages: [[item]] }. Every function returns a
// new draft and leaves its input alone.
//
// A place ("container") is { s: "dock" } | { s: "page", p } | { s: "folder", fid, fp }.

import { DOCK_SLOTS, FOLDER_SLOTS, PAGE_CELLS, overflows, pageCells } from "./layout.js";

export const FOLDABLE = new Set(["app", "webclip", "webapp"]);
// Widgets can be removed, after a confirmation; they cannot be put back from here.
export const REMOVABLE = new Set(["widget"]);
// A write cannot remove web clips or web apps: the iPhone puts them back.
export const STUCK = new Set(["webclip", "webapp"]);

let folderCounter = 0;
export function newFolderId() {
  folderCounter += 1;
  return `new-folder-${Date.now().toString(36)}-${folderCounter}`;
}

export function fromView(view) {
  return {
    dock: [...(view.dock || [])],
    pages: (view.pages || []).map((page) => [...(Array.isArray(page) ? page : page.items || [])]),
  };
}

export function toLayout(draft) {
  return { dock: draft.dock, pages: draft.pages.map((items) => ({ items })) };
}

function topLevel(draft) {
  return [
    ...draft.dock.map((item, i) => ({ item, s: "dock", i })),
    ...draft.pages.flatMap((page, p) => page.map((item, i) => ({ item, s: "page", p, i }))),
  ];
}

export function findFolder(draft, fid) {
  return topLevel(draft).find((entry) => entry.item.type === "folder" && entry.item.id === fid);
}

export function getList(draft, c) {
  if (c.s === "dock") return draft.dock;
  if (c.s === "page") return draft.pages[c.p] || [];
  const found = findFolder(draft, c.fid);
  return found ? found.item.pages[c.fp] || [] : [];
}

function replaceTop(draft, entry, item) {
  if (entry.s === "dock") {
    const dock = [...draft.dock];
    dock[entry.i] = item;
    return { ...draft, dock };
  }
  const pages = [...draft.pages];
  pages[entry.p] = [...pages[entry.p]];
  pages[entry.p][entry.i] = item;
  return { ...draft, pages };
}

export function setList(draft, c, list) {
  if (c.s === "dock") return { ...draft, dock: list };
  if (c.s === "page") {
    const pages = [...draft.pages];
    while (pages.length <= c.p) pages.push([]);
    pages[c.p] = list;
    return { ...draft, pages };
  }
  const found = findFolder(draft, c.fid);
  if (!found) return draft;
  const folderPages = [...found.item.pages];
  while (folderPages.length <= c.fp) folderPages.push([]);
  folderPages[c.fp] = list;
  return replaceTop(draft, found, { ...found.item, pages: folderPages });
}

// Where an item is: { c, i, item } or null.
export function locate(draft, id) {
  for (const entry of topLevel(draft)) {
    const c = entry.s === "dock" ? { s: "dock" } : { s: "page", p: entry.p };
    if (entry.item.id === id) return { c, i: entry.i, item: entry.item };
    if (entry.item.type === "folder") {
      for (let fp = 0; fp < entry.item.pages.length; fp++) {
        const i = entry.item.pages[fp].findIndex((x) => x.id === id);
        if (i >= 0) {
          return { c: { s: "folder", fid: entry.item.id, fp }, i, item: entry.item.pages[fp][i] };
        }
      }
    }
  }
  return null;
}

export function removeId(draft, id) {
  const where = locate(draft, id);
  if (!where) return { draft, item: null, from: null };
  const list = getList(draft, where.c).filter((x) => x.id !== id);
  return { draft: setList(draft, where.c, list), item: where.item, from: where };
}

// `item` is one item, or a list that goes in together (also in mergeInto and blockReason).
export function insert(draft, c, index, item) {
  const list = [...getList(draft, c)];
  list.splice(Math.max(0, Math.min(index, list.length)), 0, ...[item].flat());
  return setList(draft, c, list);
}

// Folders: no empty pages, at most 9 items a page (the rest flows on), no empty folders.
export function tidyFolders(draft, keep = null) {
  const tidy = (item) => {
    if (item.type !== "folder") return item;
    const flowed = [];
    let carry = [];
    for (const page of item.pages) {
      const all = [...carry, ...page];
      carry = all.slice(FOLDER_SLOTS);
      flowed.push(all.slice(0, FOLDER_SLOTS));
    }
    while (carry.length) {
      flowed.push(carry.slice(0, FOLDER_SLOTS));
      carry = carry.slice(FOLDER_SLOTS);
    }
    const pages = flowed.filter((page) => page.length);
    if (!pages.length && item.id !== keep) return null;
    return { ...item, pages: pages.length ? pages : [[]] };
  };
  const clean = (list) => list.map(tidy).filter(Boolean);
  return { dock: clean(draft.dock), pages: draft.pages.map(clean) };
}

export function canMerge(item, target) {
  if (!item || !target || item.id === target.id || item.ghost || target.ghost) return false;
  return FOLDABLE.has(item.type) && (FOLDABLE.has(target.type) || target.type === "folder");
}

// Drop `item` (already taken out of `draft`) onto `targetId`: into its folder, or a new
// folder in the target's place.
export function mergeInto(draft, targetId, item, name = "New Folder") {
  const where = locate(draft, targetId);
  if (!where) return { draft, folderId: null };
  const target = where.item;
  if (target.type === "folder") {
    const last = target.pages.length - 1;
    const pages = target.pages.map((page) => [...page]);
    // More than fit on the folder's page flow on to new ones (tidyFolders).
    if (pages[last].length >= FOLDER_SLOTS) pages.push([item].flat());
    else pages[last].push(...[item].flat());
    const list = [...getList(draft, where.c)];
    list[where.i] = { ...target, pages };
    return { draft: setList(draft, where.c, list), folderId: target.id };
  }
  const folder = { type: "folder", id: newFolderId(), name, cells: 1, pages: [[target, ...[item].flat()]] };
  const list = [...getList(draft, where.c)];
  list[where.i] = folder;
  return { draft: setList(draft, where.c, list), folderId: folder.id };
}

export function renameFolder(draft, fid, name) {
  const found = findFolder(draft, fid);
  if (!found) return draft;
  return replaceTop(draft, found, { ...found.item, name });
}

// Put a folder's items where the folder was. Returns null if they do not fit.
export function ungroup(draft, fid) {
  const found = findFolder(draft, fid);
  if (!found) return null;
  const inner = found.item.pages.flat();
  if (found.s === "dock") {
    if (draft.dock.length - 1 + inner.length > DOCK_SLOTS) return null;
    const dock = [...draft.dock];
    dock.splice(found.i, 1, ...inner);
    return { ...draft, dock };
  }
  const page = draft.pages[found.p];
  if (pageCells(page) - 1 + inner.length > PAGE_CELLS) return null;
  const pages = [...draft.pages];
  pages[found.p] = [...page.slice(0, found.i), ...inner, ...page.slice(found.i + 1)];
  return { ...draft, pages };
}

export function addPage(draft, at) {
  const pages = [...draft.pages];
  pages.splice(at, 0, []);
  return { ...draft, pages };
}

export function removePage(draft, p) {
  if (draft.pages[p]?.length) return draft;
  return { ...draft, pages: draft.pages.filter((_, i) => i !== p) };
}

// Why `item` cannot go into `c` of `draft` (without the item), or null if it can.
export function blockReason(draft, item, c) {
  const items = [item].flat();
  const widget = items.some((x) => x.type === "widget");
  const folder = items.some((x) => x.type === "folder");
  if (c.s === "dock") {
    if (widget) return { code: "widget_in_dock" };
    const count = draft.dock.length + items.length;
    return count > DOCK_SLOTS ? { code: "dock_full", refused: true, details: { count, capacity: DOCK_SLOTS } } : null;
  }
  if (c.s === "folder") {
    if (widget) return { code: "widget_in_folder" };
    if (folder) return { code: "nested_folder" };
    return null;
  }
  const used = pageCells([...(draft.pages[c.p] || []), ...items]);
  if (used > PAGE_CELLS) {
    return {
      code: "page_full",
      refused: true,
      location: { page: c.p + 1 },
      details: { cells: used, capacity: PAGE_CELLS },
    };
  }
  return null;
}

// Widgets differ in size, so they are moved one at a time.
export function selectable(item) {
  return item.type !== "widget";
}

// The items with these ids: home screen order first, then the ones only in the App
// Library. An item inside a folder that is picked as well goes along with its folder.
export function pick(draft, apps, ids) {
  const wanted = new Set(ids);
  const found = [];
  const visit = (item) => {
    if (wanted.has(item.id)) found.push(item);
    else if (item.type === "folder") item.pages.flat().forEach(visit);
  };
  draft.dock.forEach(visit);
  draft.pages.flat().forEach(visit);
  const shown = new Set(allItems(draft).map((item) => item.id));
  for (const app of apps) if (wanted.has(app.id) && !shown.has(app.id)) found.push(libraryItem(app));
  return found;
}

export function libraryItem(app) {
  return { type: "app", id: app.id, name: app.name, cells: 1, offloaded: Boolean(app.offloaded) };
}

export function removeAll(draft, items) {
  return items.reduce((next, item) => removeId(next, item.id).draft, draft);
}

// The installed app an icon opens: the app itself, or the one an extra icon belongs to.
export function appOf(item) {
  if (item.type === "app") return item.id;
  return item.extra_of ? item.app : null;
}

// Ids of the icons of each app on the home screen (folders included), the app's own icon
// first: { app id: [item id] }. An extra icon has an id of its own.
export function appIcons(draft) {
  const icons = new Map();
  for (const item of allItems(draft)) {
    const app = appOf(item);
    if (!app) continue;
    const ids = icons.get(app) || [];
    icons.set(app, item.id === app ? [item.id, ...ids] : [...ids, item.id]);
  }
  return icons;
}

// Page numbers (1-based, empty pages skipped) that changed and whose items do not fit in
// their order. A page the phone already had like that is its own business.
export function crowdedPages(draft, baseline) {
  const key = (items) => items.map((item) => item.id).join("\n");
  const known = new Set(baseline.pages.map(key));
  return draft.pages
    .filter((items) => items.length)
    .map((items, i) => (overflows(items) && !known.has(key(items)) ? i + 1 : 0))
    .filter(Boolean);
}

// Apps new in `next` that may already have an icon: an item of the app's own that is not
// known to be a web app or a second icon. Returns [app item, that item] pairs.
export function possibleTwins(before, next) {
  const had = new Set(allItems(before).map((item) => item.id));
  const items = allItems(next);
  return items
    .filter((item) => item.type === "app" && !had.has(item.id))
    .map((item) => [item, items.find((x) => x.type === "webapp" && !x.extra_of && x.app === item.id)])
    .filter(([, twin]) => twin);
}

// Everything that is not a folder, folders included, flattened.
export function allItems(draft) {
  const found = [];
  const visit = (item) => {
    found.push(item);
    if (item.type === "folder") item.pages.flat().forEach(visit);
  };
  draft.dock.forEach(visit);
  draft.pages.flat().forEach(visit);
  return found;
}
