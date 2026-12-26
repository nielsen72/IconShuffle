"""Fit an old layout to the phone as it is now, so that restoring it can be verified.

A backup can name apps that were deleted since, and miss web clips that were added since.
Written as it is, such a backup never matches the read-back and is rolled back every time:
the iPhone has no icon for the deleted app, and it puts a left-out web clip back.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from .state import (
    MAX_PAGES,
    PAGE_CELLS,
    folder_pages,
    is_folder,
    item_id,
    item_kind,
    iter_items,
    page_usage,
    split_state,
)

# Items a write can neither make nor remove; the phone decides whether they exist.
_PHONE_OWNED = frozenset({"webclip", "webapp"})


@dataclass(frozen=True)
class RestoreTarget:
    state: dict[str, Any]
    optional: tuple[str, ...] = ()
    """Ids of web clips and web apps the last read does not show. The phone may have deleted
    them, or just not report them, so they are written but not required in the read-back."""
    uncertain: tuple[str, ...] = ()
    """The names of the ``optional`` items."""
    skipped: tuple[str, ...] = ()
    """Names of items in the backup that are no longer on the iPhone."""
    kept: tuple[str, ...] = ()
    """Names of web clips and web apps the backup lacks; they stay on the home screen."""


def _owner_missing(data: Mapping[str, Any], apps: Mapping[str, Any]) -> bool:
    """Whether the app a widget belongs to is gone. Apple's own widgets can belong to
    something Installation Proxy does not list, so those are never taken for missing."""
    owner = data.get("containerBundleIdentifier")
    return (
        isinstance(owner, str)
        and bool(owner)
        and not owner.startswith("com.apple.")
        and owner not in apps
    )


def _name(item: Any, apps: Mapping[str, Any], names: Mapping[str, str]) -> str:
    """``names`` holds the names the backup itself knows, for apps that are gone."""
    data = item if isinstance(item, Mapping) else {}
    if data.get("displayName"):
        return str(data["displayName"])
    owner = data.get("containerBundleIdentifier") or data.get("bundleIdentifier") or item_id(item)
    meta = apps.get(owner)
    if isinstance(meta, Mapping) and meta.get("name"):
        return str(meta["name"])
    return names.get(str(owner), str(owner))


def without(state: Any, ids: Collection[str]) -> dict[str, Any]:
    """``state`` without these items, and without folders and pages that leaves empty."""

    def section(items: list[Any]) -> list[Any]:
        found = []
        for item in items:
            if is_folder(item):
                pages = [page for page in map(section, folder_pages(item)) if page]
                if pages:
                    found.append({**item, "iconLists": pages})
            elif item_id(item) not in ids:
                found.append(item)
        return found

    dock, pages = split_state(state)
    left = [page for page in map(section, pages) if page]
    return {"buttonBar": section(dock), "iconLists": left, "ignored": []}


def fit_to_phone(target: Any, current: Any, apps: Mapping[str, Any]) -> RestoreTarget:
    """``target`` without what the phone no longer has, plus what it will not let go of.

    ``current`` is the layout on the phone now and ``apps`` the apps installed now.
    """
    here = {item_id(item): item for item in iter_items(current) if not is_folder(item)}
    names = {
        item_id(item): str(item["displayName"])
        for item in iter_items(target)
        if isinstance(item, Mapping) and not is_folder(item) and item.get("displayName")
    }
    skipped: list[str] = []
    optional: dict[str, str] = {}

    def fit(item: Any) -> Any | None:
        ident, kind = item_id(item), item_kind(item)
        if ident in here:
            return deepcopy(item)
        if kind == "app":
            gone = ident not in apps
        elif kind == "widget":
            elements = item.get("elements")
            if elements:
                left = [e for e in elements if not _owner_missing(e, apps)]
                if left and len(left) < len(elements):
                    return {**deepcopy(item), "elements": deepcopy(left)}
                gone = not left
            else:
                gone = _owner_missing(item, apps)
        else:
            gone = False
            optional[ident] = _name(item, apps, names)
        if gone:
            skipped.append(_name(item, apps, names))
            return None
        return deepcopy(item)

    def section(items: list[Any]) -> list[Any]:
        found = []
        for item in items:
            if is_folder(item):
                inner = [page for page in map(section, folder_pages(item)) if page]
                fitted = {**deepcopy(item), "iconLists": inner} if inner else None
            else:
                fitted = fit(item)
            if fitted is not None:
                found.append(fitted)
        return found

    dock, pages = split_state(target)
    new_dock = section(dock)
    # The phone does not keep empty pages.
    new_pages = [page for page in map(section, pages) if page]

    placed = {item_id(x) for x in iter_items([new_dock, *new_pages]) if not is_folder(x)}
    kept: list[str] = []
    for ident, item in here.items():
        if ident in placed or item_kind(item) not in _PHONE_OWNED:
            continue
        kept.append(_name(item, apps, names))
        full = not new_pages or page_usage(new_pages[-1]) >= PAGE_CELLS
        if full and len(new_pages) < MAX_PAGES:
            new_pages.append([])
        room = next((p for p in reversed(new_pages) if page_usage(p) < PAGE_CELLS), None)
        if room is not None:
            room.append(deepcopy(item))
    state = {"buttonBar": new_dock, "iconLists": new_pages, "ignored": []}
    return RestoreTarget(
        state,
        optional=tuple(optional),
        uncertain=tuple(dict.fromkeys(optional.values())),
        skipped=tuple(dict.fromkeys(skipped)),
        kept=tuple(dict.fromkeys(kept)),
    )
