"""What the browser UI works on: the last read, device jobs, icons, planning.

One :class:`Session` lives as long as the server. It never keeps a connection open
between operations: every job (read, apply, restore) connects, works and closes, like
the CLI does. Only one job runs at a time. The wallpaper and the icons are fetched after
a read on the same connection, in the background, and any job that needs the phone
cancels that first.

Nothing here prints; progress goes into the job's event list as
:meth:`~ios_homescreen.events.Event.to_dict` dicts, which the server streams.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import secrets
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any

from .. import api, appstore
from ..appstore import StoreCache
from ..categories import classify, group_into_folders, suggest_folders
from ..events import ERROR, WARNING, Event
from ..icons import IconCache, WallpaperCache
from ..model import describe, describe_changes, match_folders, to_document
from ..paths import cache_dir
from ..planner import LayoutError, Plan, load_layout, plan_layout
from ..snapshots import device_of
from ..sort import sort_view
from ..state import (
    PAGE_CELLS,
    StateError,
    fingerprint,
    is_folder,
    is_hidden_app,
    item_kind,
    iter_items,
    same_layout,
)
from ..storage import find_backup, list_backups, save_pull
from ..transport import Backend, Transport, TransportError
from ..workflow import Timing, WorkflowError
from . import showcase
from .errors import friendly

log = logging.getLogger(__name__)

ICON_BATCH = 16
WIFI_RETRY_CODES = frozenset({"not_advertising", "timeout"})
WIFI_RETRY_DISCOVERY = 12.0
# Codes that mean "not over this transport" rather than "something is wrong with it".
USB_ABSENT_CODES = frozenset({"no_usb_device", "usbmuxd_unreachable"})
WIFI_ABSENT_CODES = frozenset({"not_advertising", "timeout", "no_pair_record"})
MAX_BACKUPS = 100

Opener = Callable[[Callable[[Event], None]], Awaitable[Any]]


class Busy(RuntimeError):
    """Another job is using the phone."""

    code = "busy"


class LayoutProblems(ValueError):
    """The layout cannot be planned; ``issues`` are planner issue dicts."""

    code = "layout_invalid"

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        super().__init__("; ".join(str(issue.get("message")) for issue in issues))
        self.issues = issues


class ShowcaseOnly(RuntimeError):
    """Showcase mode never writes to the phone."""

    code = showcase.SHOWCASE_CODE


class LayoutChanged(WorkflowError):
    """The phone changed since the read the edits were made on. ``changes`` is what
    writing the edits would do to the phone as it is now."""

    def __init__(self, message: str, changes: list[dict[str, Any]]) -> None:
        super().__init__(message, code="layout_changed")
        self.changes = changes


class NoRead(RuntimeError):
    """Nothing has been read from the phone yet."""

    code = "no_read"


class MemoryIcons:
    """Icon store that only lives in memory (demo mode)."""

    def __init__(self) -> None:
        self._data: dict[str, bytes] = {}

    def get(self, identifier: str) -> bytes | None:
        return self._data.get(identifier)

    def put(self, identifier: str, data: bytes) -> None:
        self._data[identifier] = data

    def ids(self) -> set[str]:
        return set(self._data)


class DiskIcons(IconCache):
    """:class:`IconCache` that can also list what it holds."""

    def ids(self) -> set[str]:
        if not self.directory.is_dir():
            return set()
        return {path.stem for path in self.directory.glob("*.png")}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Job:
    """One device operation and its progress events."""

    def __init__(self, kind: str) -> None:
        self.id = secrets.token_hex(6)
        self.kind = kind
        self.state = "running"
        self.events: list[dict[str, Any]] = []
        self.result: dict[str, Any] | None = None
        self.error: dict[str, Any] | None = None
        self.started = _now()
        self.finished: str | None = None
        self.task: asyncio.Task[Any] | None = None
        self._wake = asyncio.Event()

    @property
    def running(self) -> bool:
        return self.state == "running"

    def emit(self, event: Event) -> None:
        self.events.append(event.to_dict())
        self._notify()

    def _notify(self) -> None:
        wake, self._wake = self._wake, asyncio.Event()
        wake.set()

    def finish(self, state: str) -> None:
        self.state = state
        self.finished = _now()
        self._notify()

    def waiter(self) -> asyncio.Event:
        """Set at the next event or at the end of the job. Take it before reading
        ``events``, then wait on it: nothing that happens in between is missed."""
        return self._wake

    def to_dict(self, since: int = 0) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "state": self.state,
            "events": self.events[since:],
            "event_count": len(self.events),
            "result": self.result,
            "error": self.error,
            "started": self.started,
            "finished": self.finished,
        }


@dataclass
class Settings:
    data_dir: Path
    backup_dir: Path
    timing: Timing = field(default_factory=Timing)
    transport: Transport | None = None
    demo: bool = False
    cache_root: Path | None = None
    showcase: Path | None = None
    """``editor --showcase``: show this layout file, read-only (see :mod:`.showcase`)."""
    """Root of the icon cache; ``None`` uses the XDG cache directory."""
    auto: bool = False
    """Try USB first, then Wi-Fi: the desktop app, where nobody picks a transport."""


def _kind(ident: str, meta: Mapping[str, Any]) -> dict[str, str]:
    """The app's type for the App Library list, and where it came from."""
    kind, source = classify(ident, meta)
    return {"kind": kind, "kind_source": source} if kind and source else {}


def _special_ids(state: Any, kinds: Iterable[str]) -> list[str]:
    wanted = set(kinds)
    found = []
    for item in iter_items(state):
        if is_folder(item) or item_kind(item) not in wanted:
            continue
        ident = item.get("displayIdentifier") if isinstance(item, Mapping) else None
        if isinstance(ident, str) and ident:
            found.append(ident)
    return found


def _view_items(view: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    """Every item of a :func:`describe` view, folder contents included."""
    for item in [*view.get("dock", []), *(i for p in view.get("pages", []) for i in p["items"])]:
        yield item
        if item.get("type") == "folder":
            for page in item.get("pages", []):
                yield from page


def _image_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.lstrip().startswith(b"<svg"):
        return "image/svg+xml"
    return None


def _strip_empty_pages(layout: Mapping[str, Any]) -> tuple[dict[str, Any], list[int]]:
    """Drop empty pages (SpringBoard does not keep them) and remember the numbering."""
    pages = layout.get("pages", [])
    pages = pages if isinstance(pages, list) else []
    kept, numbers = [], []
    for number, page in enumerate(pages, 1):
        items = page.get("items", []) if isinstance(page, Mapping) else page
        if items:
            kept.append(page)
            numbers.append(number)
    return {"dock": layout.get("dock", []) or [], "pages": kept}, numbers


class Session:
    def __init__(
        self,
        settings: Settings,
        *,
        opener: Opener | None = None,
        backend: Backend | None = None,
        icons: Any = None,
        store_fetch: appstore.Fetch | None = None,
        store_sleep: Callable[[float], Awaitable[Any]] | None = None,
    ) -> None:
        self.settings = settings
        self._opener = opener
        self._backend = backend
        self._fixed_icons = icons
        self.icons: Any = icons or MemoryIcons()
        self.read: dict[str, Any] | None = None
        self.view: dict[str, Any] | None = None
        self.bases: set[str] = set()
        """Fingerprints of the reads whose edits can be written on top of ``read``: its own,
        and earlier ones that differ only by what this session did itself (a deleted app)."""
        self._reads = 0
        self.read_file: Path | None = None
        self.read_at: str | None = None
        self.device_info: dict[str, Any] | None = None
        self.last_error: dict[str, Any] | None = None
        self.job: Job | None = None
        self.icon_task: asyncio.Task[Any] | None = None
        self.icons_pending = False
        self.wallpaper: bytes | None = None
        self._wallpapers: WallpaperCache | None = None
        self._no_wallpaper: set[str] = set()
        """Devices that did not send a wallpaper this session; they are not asked again."""
        self._own_wallpaper = False
        self.draft_view: dict[str, Any] | None = None
        self._wifi_used = False
        self._backup_details: dict[tuple[str, int, int], Any] = {}
        # App Store genres (opt-in): not in demo or showcase mode, which show made-up apps.
        self.store: StoreCache | None = (
            None
            if settings.demo or settings.showcase is not None
            else StoreCache(settings.data_dir / appstore.FILE)
        )
        self._store_fetch = store_fetch or appstore.fetch_json
        self._store_sleep = store_sleep or asyncio.sleep
        self.store_task: asyncio.Task[Any] | None = None
        self.store_progress: dict[str, Any] = {"done": 0, "total": 0, "error": None}

    # ------------------------------------------------------------------ connection

    def connection(self) -> dict[str, Any]:
        transport = self.settings.transport
        if self.settings.demo or (transport is None and not self.settings.auto):
            return {"kind": "demo", "label": "Demo"}
        wifi = self._wifi_used if self.settings.auto else bool(transport and transport.wifi)
        if wifi:
            return {"kind": "wifi", "label": "Wi-Fi"}
        return {"kind": "usb", "label": "USB"}

    async def _connect(self, emit: Callable[[Event], None]) -> Any:
        if self._opener is not None:
            device = await self._opener(emit)
        elif self.settings.auto:
            device = await self._open_any(emit)
        else:
            device = await self._open(self.settings.transport or Transport(), emit)
        if self.settings.showcase is not None:
            device = showcase.ReadOnlyDevice(device)
        info = dict(device.info)
        self.device_info = {
            key: info.get(key) for key in ("name", "model", "ios_version") if info.get(key)
        }
        return device

    async def _open(self, transport: Transport, emit: Callable[[Event], None]) -> Any:
        try:
            return await api.connect(transport, on_event=emit, backend=self._backend)
        except TransportError as exc:
            if not transport.wifi or exc.code not in WIFI_RETRY_CODES:
                raise
        # A phone that was idle can take a while to answer Bonjour: look once more,
        # for longer, before giving up.
        emit(
            Event(
                "retrying",
                "The iPhone did not answer yet; looking a little longer...",
                level=WARNING,
            )
        )
        longer = replace(
            transport, discovery_timeout=max(WIFI_RETRY_DISCOVERY, transport.discovery_timeout * 2)
        )
        return await api.connect(longer, on_event=emit, backend=self._backend)

    async def _open_any(self, emit: Callable[[Event], None]) -> Any:
        """USB when a cable is in, otherwise Wi-Fi."""
        usb = self.settings.transport or Transport()
        try:
            device = await self._open(replace(usb, wifi=False), emit)
            self._wifi_used = False
            return device
        except TransportError as exc:
            if exc.code not in USB_ABSENT_CODES:
                raise
        emit(Event("trying_wifi", "No iPhone over USB; looking on the network..."))
        try:
            device = await self._open(replace(usb, wifi=True), emit)
        except TransportError as exc:
            if exc.code not in WIFI_ABSENT_CODES:
                raise
            raise TransportError(
                "no iPhone found over USB or on the network", code="no_device"
            ) from exc
        self._wifi_used = True
        return device

    async def _release_icons(self) -> None:
        """Stop a background icon fetch so a job can use the phone."""
        task = self.icon_task
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(BaseException):
                await task

    # ------------------------------------------------------------------ jobs

    def _start(self, kind: str, work: Callable[[Job], Awaitable[dict[str, Any]]]) -> Job:
        if self.job is not None and self.job.running:
            raise Busy(f"the phone is busy ({self.job.kind} is running)")
        job = Job(kind)
        self.job = job
        job.task = asyncio.create_task(self._run(job, work))
        return job

    async def _run(self, job: Job, work: Callable[[Job], Awaitable[dict[str, Any]]]) -> None:
        try:
            job.result = await work(job)
        except asyncio.CancelledError:
            job.error = {
                "code": "cancelled",
                "title": "Stopped",
                "steps": ["The server stopped before the operation finished."],
                "detail": "",
            }
            job.finish("failed")
            raise
        except Exception as exc:
            expected = (api.DeviceError, TransportError, api.WorkflowError, LayoutError, StateError)
            if not isinstance(exc, expected):
                log.exception("%s failed", job.kind)
            job.error = friendly(exc)
            if isinstance(exc, LayoutChanged):
                job.error["changes"] = exc.changes
            if job.kind == "read":
                self.last_error = job.error
            code = job.error["code"]
            job.emit(Event("failed", job.error["title"], level=ERROR, data={"code": code}))
            job.finish("failed")
        else:
            job.finish("done")

    def start_read(self) -> Job:
        return self._start("read", self._read_job)

    async def _read_job(self, job: Job) -> dict[str, Any]:
        if self.store_task is not None and not self.store_task.done():
            self.store_task.cancel()
        await self._release_icons()
        device = await self._connect(job.emit)
        handed_over = False
        try:
            job.emit(Event("reading", "Reading the home screen (read-only)...", 1, 2))
            snapshot = await api.read_device(device)
            if self.settings.showcase is not None:
                # The file is read again every time, so edits to it show on the next read.
                path = self.settings.showcase
                loaded = showcase.load(path)
                shown = showcase.snapshot(snapshot, loaded)
                self._keep_read(shown, save=False)
                self.draft_view = showcase.draft_view(shown, self.view or {})
                if loaded.wallpaper is not None:
                    self.wallpaper = loaded.wallpaper
                self._own_wallpaper = loaded.wallpaper is not None
                job.emit(
                    Event(
                        "showcase",
                        f"Showing {path.name}; nothing is written.",
                        2,
                        2,
                        data={"path": path},
                    )
                )
                name = path.name
            else:
                saved = self._keep_read(snapshot)
                assert saved is not None
                job.emit(Event("read_saved", f"Saved as {saved.name}.", 2, 2, data={"path": saved}))
                name = saved.name
            handed_over = self._fetch_extras(device)
            self.start_store_lookups()
        finally:
            if not handed_over:
                await device.close()
        return {"read": name}

    def _keep_read(
        self, snapshot: dict[str, Any], *, save: bool = True, own_change: bool = False
    ) -> Path | None:
        """Make ``snapshot`` the current read. ``own_change``: it differs from the last one
        only by what this session did, so edits made on the last one still apply."""
        saved = save_pull(snapshot, self.settings.data_dir) if save else None
        view = describe(snapshot)
        if self.view is not None:
            # Edits made on the last read name folders by its ids: keep them.
            self._reads += 1
            match_folders(self.view, view, prefix=f"read{self._reads}")
        now = view["fingerprint"]
        self.bases = {now, *(self.bases if own_change or now in self.bases else ())}
        self.read = snapshot
        self.view = view
        self.read_file = saved
        self.read_at = _now()
        self.last_error = None
        if self._fixed_icons is None:
            udid = (snapshot.get("device") or {}).get("udid")
            root = self.settings.cache_root or cache_dir()
            store = DiskIcons.for_device(udid, root)
            self.icons = DiskIcons(store.directory)
            self._wallpapers = WallpaperCache.for_device(udid, root)
            if self.wallpaper is None:
                # Shown until the phone sends the current one, right after the read.
                self.wallpaper = self._wallpapers.get()
        return saved

    def _device_key(self) -> str:
        return str(((self.read or {}).get("device") or {}).get("udid") or "unknown")

    def _wanted_icons(self) -> list[str]:
        if self.read is None:
            return []
        have = self.icons.ids()
        state = self.read["state"]
        apps = self.read.get("apps", {}) or {}
        visible = sorted(ident for ident, meta in apps.items() if not is_hidden_app(meta))
        owners = [
            widget["app"]
            for item in _view_items(self.view or {})
            if item.get("type") == "widget"
            for widget in item.get("widgets", [])
            if widget.get("app") in apps
        ]
        wanted = [*visible, *owners, *_special_ids(state, {"webapp", "webclip"})]
        return [ident for ident in dict.fromkeys(wanted) if ident not in have]

    def _fetch_extras(self, device: Any) -> bool:
        """Fetch the wallpaper and missing icons in the background on ``device``; it is
        closed afterwards. Returns False (and leaves ``device`` to the caller) when the
        device offers neither."""
        wanted = self._wanted_icons() if hasattr(device, "icons") else []
        wallpaper = (
            hasattr(device, "wallpaper")
            and not self._own_wallpaper
            and self._device_key() not in self._no_wallpaper
        )
        if not wanted and not wallpaper:
            return False
        self.icons_pending = True
        self.icon_task = asyncio.create_task(self._extras_job(device, wanted, wallpaper))
        return True

    async def _extras_job(self, device: Any, wanted: list[str], wallpaper: bool) -> None:
        try:
            if wallpaper:
                try:
                    data = await api.fetch_wallpaper(device, self._wallpapers)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    # Cosmetic too: the cached wallpaper or the flat colour stays. iOS 27
                    # drops this request over Wi-Fi; do not ask that phone again.
                    log.info("fetching the wallpaper failed: %s", exc)
                    self._no_wallpaper.add(self._device_key())
                else:
                    if data and _image_type(data):
                        self.wallpaper = data
                    else:
                        self._no_wallpaper.add(self._device_key())
            for start in range(0, len(wanted), ICON_BATCH):
                await api.fetch_icons(device, wanted[start : start + ICON_BATCH], self.icons)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # Icons are cosmetic: the UI draws a placeholder for the rest.
            log.info("fetching icons stopped: %s", exc)
        finally:
            self.icons_pending = False
            await device.close()

    def plan(
        self, layout: Mapping[str, Any], remove: Iterable[str] = ()
    ) -> tuple[Plan | None, list[dict[str, Any]]]:
        """Plan a UI layout. Removing widgets needs their ids in ``remove`` (the user
        confirmed it), like ``push --allow-removal``."""
        if self.read is None:
            raise NoRead("read the phone first")
        trimmed, numbers = _strip_empty_pages(layout)
        try:
            plan = plan_layout(to_document(trimmed), self.read, allow_removal=True)
        except LayoutError as error:
            issues = []
            for issue in error.issues:
                data = issue.to_dict()
                page = data["location"].get("page")
                if isinstance(page, int) and 0 < page <= len(numbers):
                    data["location"]["page"] = numbers[page - 1]
                issues.append(data)
            return None, issues
        unconfirmed = sorted(set(plan.removed) - set(remove))
        if unconfirmed and self.settings.showcase is None:
            return None, [
                {
                    "code": "removal_not_allowed",
                    "message": "removing widgets, web clips or web apps needs confirmation: "
                    + ", ".join(unconfirmed),
                    "location": {"section": "layout"},
                    "details": {"ids": unconfirmed},
                }
            ]
        return plan, []

    def check(self, layout: Mapping[str, Any], remove: Iterable[str] = ()) -> dict[str, Any]:
        """Live validation for the editor: issues, changes and the plan summary."""
        plan, issues = self.plan(layout, remove)
        assert self.view is not None
        assert self.read is not None
        changes = describe_changes(self.view, layout)
        summary = None
        same = False
        if plan is not None:
            summary = {k: v for k, v in plan.summary().items() if k != "changes"}
            same = same_layout(plan.payload, self.read["state"])
        return {
            "ok": not issues,
            "issues": issues,
            "changes": changes,
            "summary": summary,
            "dirty": bool(changes) and not same,
        }

    def sort(self, layout: Mapping[str, Any]) -> dict[str, Any]:
        """The posted view-layout with every page A-Z by name.

        Draft math only: the dock, folder contents and widgets keep their places;
        /api/apply still owns the write to the phone.
        """
        return sort_view(layout)

    def suggest_folders(
        self, layout: Mapping[str, Any], names: Mapping[str, str], *, keep_first_page: bool
    ) -> list[dict[str, Any]]:
        """The posted view-layout's loose apps, each with a suggested category."""
        if self.read is None:
            raise NoRead("read the phone first")
        return suggest_folders(
            layout, self._apps_with_store(), names=names, keep_first_page=keep_first_page
        )

    # ------------------------------------------------------------------ App Store genres

    def _apps_with_store(self) -> dict[str, Any]:
        """The read's apps, each with ``store_genre`` when lookups are on and it is known."""
        apps = (self.read or {}).get("apps", {}) or {}
        store = self.store
        if store is None or not store.enabled:
            return dict(apps)
        return {
            ident: {**meta, "store_genre": store.genre(ident)}
            if isinstance(meta, Mapping) and store.genre(ident) is not None
            else meta
            for ident, meta in apps.items()
        }

    def store_state(self) -> dict[str, Any] | None:
        if self.store is None:
            return None
        running = self.store_task is not None and not self.store_task.done()
        return {
            "enabled": self.store.enabled,
            "country": self.store.country,
            "running": running,
            **self.store_progress,
        }

    def set_store(self, enabled: bool, country: Any = None) -> dict[str, Any] | None:
        """Turn App Store lookups on or off; on starts looking up what is not known yet."""
        if self.store is None:
            raise ValueError("App Store types are not used in demo or showcase mode")
        self.store.enabled = bool(enabled)
        if country is not None:
            self.store.country = appstore.country_code(country)
        self.store.save()
        if enabled:
            self.start_store_lookups()
        elif self.store_task is not None and not self.store_task.done():
            self.store_task.cancel()
        return self.store_state()

    def start_store_lookups(self) -> None:
        store = self.store
        if store is None or not store.enabled or self.read is None:
            return
        if self.store_task is not None and not self.store_task.done():
            return
        ids = appstore.wanted(self.read.get("apps", {}) or {})

        def progress(done: int, total: int) -> None:
            self.store_progress = {"done": done, "total": total, "error": None}

        async def run() -> None:
            try:
                await appstore.fill(
                    store, ids, fetch=self._store_fetch, progress=progress, sleep=self._store_sleep
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # network trouble: keep what was found, say so
                log.warning("App Store lookup failed: %s", exc)
                self.store_progress = {**self.store_progress, "error": str(exc)}

        self.store_progress = {"done": 0, "total": 0, "error": None}
        self.store_task = asyncio.get_running_loop().create_task(run())

    def group_folders(
        self, layout: Mapping[str, Any], groups: Iterable[Mapping[str, Any]]
    ) -> dict[str, Any]:
        """The posted view-layout with the groups made into folders. Draft math only."""
        return group_into_folders(layout, groups)

    def start_apply(
        self,
        layout: Mapping[str, Any],
        remove: Iterable[str] = (),
        *,
        force: bool = False,
        base: str | None = None,
    ) -> Job:
        """Write the edits. ``base`` is the fingerprint of the read they were made on.

        When the phone changed since, the job fails with ``layout_changed`` and the list of
        what the edits would do to it now. ``force`` says the person saw that list; it does
        not cover changes made on the phone after it.
        """
        self._refuse_in_showcase()
        plan, issues = self.plan(layout, remove)
        if plan is None:
            raise LayoutProblems(issues)

        def changed() -> LayoutChanged:
            return LayoutChanged(
                "the phone's layout changed since the read these edits were made on; nothing "
                "was written",
                describe_changes(self.view or {}, layout),
            )

        async def work(job: Job) -> dict[str, Any]:
            if base is not None and base not in self.bases and not force:
                raise changed()
            try:
                return await self._write_job(
                    job, "apply", lambda device, common: api.push(device, plan, **common)
                )
            except WorkflowError as exc:
                if exc.code != "layout_changed":
                    raise
                raise changed() from exc

        return self._start("apply", work)

    def _refuse_in_showcase(self) -> None:
        if self.settings.showcase is not None:
            raise ShowcaseOnly("showcase mode never writes to the phone")

    def start_uninstall(self, ident: str) -> Job:
        """Delete one app from the phone. Only apps a person installed; one on the home
        screen goes too, and the phone closes the gap it leaves."""
        self._refuse_in_showcase()
        if self.read is None:
            raise NoRead("read the phone first")
        meta = (self.read.get("apps", {}) or {}).get(ident)
        if not isinstance(meta, Mapping) or meta.get("type") != "User" or is_hidden_app(meta):
            raise ValueError("that app cannot be deleted from here")
        name = str(meta.get("name", ident))

        async def work(job: Job) -> dict[str, Any]:
            return await self._uninstall_job(job, ident, name)

        return self._start("uninstall", work)

    async def _uninstall_job(self, job: Job, ident: str, name: str) -> dict[str, Any]:
        await self._release_icons()
        device = await self._connect(job.emit)
        handed_over = False
        try:
            self._check_same_phone(device)
            # Changes made on the phone since the last read must not pass for this delete's.
            before = fingerprint(await device.read_state())
            job.emit(Event("uninstalling", f"Deleting {name}...", data={"name": name}))
            failure: Exception | None = None
            try:
                await device.uninstall(ident)
            except Exception as exc:
                failure = exc  # the app may be gone all the same; the app list tells
            job.emit(Event("rereading", "Reading the home screen again..."))
            try:
                snapshot = await api.read_device(device)
            except Exception:
                if failure is not None:
                    raise failure from None
                raise
            self._keep_read(snapshot, own_change=before in self.bases)
            if ident in snapshot["apps"]:
                raise failure or api.DeviceError(f"{name} is still installed")
            handed_over = self._fetch_extras(device)
        finally:
            if not handed_over:
                await device.close()
        return {"deleted": ident}

    def _check_same_phone(self, device: Any) -> None:
        udid = ((self.read or {}).get("device") or {}).get("udid")
        if udid != device.info.get("udid"):
            raise api.DeviceError("a different iPhone is connected", code="device_changed")

    @staticmethod
    def _other_device(path: Path, device: Any) -> dict[str, str] | None:
        """The iPhone the backup was made on, when that is not ``device``."""
        recorded = device_of(path)
        wanted, actual = recorded.get("udid"), device.info.get("udid")
        return recorded if wanted and actual and wanted != actual else None

    def start_restore_preview(self, name: str) -> Job:
        """What restoring a backup would change on the phone as it is now. Writes nothing."""
        self._refuse_in_showcase()
        path = self.backup_path(name)
        target = api.load_backup(path)

        async def work(job: Job) -> dict[str, Any]:
            await self._release_icons()
            device = await self._connect(job.emit)
            handed_over = False
            try:
                job.emit(Event("reading", "Reading the home screen (read-only)..."))
                current = await device.read_state()
                apps = await device.installed_apps()
                other = self._other_device(path, device)
                handed_over = self.read is not None and self._fetch_extras(device)
            finally:
                if not handed_over:
                    await device.close()
            fitted = api.fit_to_phone(target, current, apps)
            before = describe({"state": current, "apps": apps})
            after = describe({"state": fitted.state, "apps": apps})
            match_folders(before, after)
            return {
                "backup": path.name,
                "expected": before["fingerprint"],
                "changes": describe_changes(before, after),
                "view": {"dock": after["dock"], "pages": after["pages"]},
                "unchanged": same_layout(current, fitted.state),
                "skipped": list(fitted.skipped),
                "uncertain": list(fitted.uncertain),
                "kept": list(fitted.kept),
                "other_device": other,
            }

        return self._start("restore-preview", work)

    def start_restore(
        self, name: str, *, expected: str | None = None, other_device: bool = False
    ) -> Job:
        """Write a backup. ``expected`` is the preview's fingerprint: the phone must still
        be as it was then. ``other_device`` allows a backup made on another iPhone."""
        self._refuse_in_showcase()
        path = self.backup_path(name)
        target = api.load_backup(path)

        async def write(device: Any, common: dict[str, Any]) -> api.ApplyResult:
            if not other_device and self._other_device(path, device):
                raise api.DeviceError(
                    f"{path.name} was made on another iPhone", code="device_changed"
                )
            try:
                return await api.restore(device, target, expected=expected, **common)
            except WorkflowError as exc:
                if exc.code != "layout_changed":
                    raise
                raise WorkflowError(
                    "the phone's layout changed since the restore was previewed",
                    code="restore_changed",
                ) from exc

        async def work(job: Job) -> dict[str, Any]:
            return await self._write_job(job, "restore", write)

        return self._start("restore", work)

    async def _write_job(
        self,
        job: Job,
        kind: str,
        write: Callable[[Any, dict[str, Any]], Awaitable[api.ApplyResult]],
    ) -> dict[str, Any]:
        self._refuse_in_showcase()
        await self._release_icons()
        device = await self._connect(job.emit)
        handed_over = False
        try:
            common = {
                "backup_dir": self.settings.backup_dir,
                "timing": self.settings.timing,
                "on_event": job.emit,
            }
            if kind == "apply":
                self._check_same_phone(device)
            try:
                result = await write(device, common)
            except WorkflowError as exc:
                if kind == "apply" and exc.code == "layout_changed":
                    # Show the edits against what is on the phone now.
                    self._keep_read(await api.read_device(device))
                    handed_over = self._fetch_extras(device)
                raise
            outcome = {k: v for k, v in result.to_dict().items() if k != "events"}
            outcome["backup_name"] = result.backup.name
            job.emit(Event("rereading", "Reading the home screen again..."))
            try:
                snapshot = await api.read_device(device)
            except Exception as exc:
                outcome["reread_error"] = friendly(exc)
            else:
                self._keep_read(snapshot)
                handed_over = self._fetch_extras(device)
        finally:
            if not handed_over:
                await device.close()
        return outcome

    async def shutdown(self) -> None:
        """Let a running write finish; a half-done write is worse than a slow exit."""
        job = self.job
        if (
            job is not None
            and job.running
            and job.kind in {"apply", "restore", "uninstall"}
            and job.task
        ):
            log.warning("waiting for the running %s to finish", job.kind)
            with contextlib.suppress(BaseException):
                await asyncio.shield(job.task)
        if self.store_task is not None and not self.store_task.done():
            self.store_task.cancel()
        await self._release_icons()
        if job is not None and job.running and job.task:
            job.task.cancel()
            with contextlib.suppress(BaseException):
                await job.task

    # ------------------------------------------------------------------ views

    def state(self) -> dict[str, Any]:
        read = None
        if self.read is not None and self.view is not None:
            apps = self._apps_with_store()
            read = {
                "file": self.read_file.name if self.read_file else None,
                "at": self.read_at,
                "view": self.view,
                # Showcase with a ``before`` layout: what the editor starts from.
                "draft": self.draft_view,
                "apps": sorted(
                    (
                        {
                            "id": ident,
                            "name": str(meta.get("name", ident)),
                            "type": str(meta.get("type", "")),
                            "offloaded": bool(meta.get("offloaded")),
                            **_kind(ident, meta),
                        }
                        for ident, meta in apps.items()
                        if isinstance(meta, Mapping) and not is_hidden_app(meta)
                    ),
                    key=lambda app: (app["name"].casefold(), app["id"]),
                ),
            }
        return {
            "version": api_version(),
            "demo": self.settings.demo,
            "showcase": self.settings.showcase is not None,
            "connection": self.connection(),
            "device": self.device_info,
            "read": read,
            "error": self.last_error,
            "job": self.job.to_dict() if self.job else None,
            "icons": self.icon_state(),
            "page_cells": PAGE_CELLS,
            "appstore": self.store_state(),
        }

    def icon_state(self) -> dict[str, Any]:
        available = set(self.icons.ids())
        if self.settings.showcase is not None:
            # The cache holds every app's icon; name only those the showcase shows.
            known = set((self.read or {}).get("apps", {}) or {})
            known.update(_special_ids((self.read or {}).get("state", [[]]), {"webapp", "webclip"}))
            available &= known
        if self.read is not None:
            for item in iter_items(self.read["state"]):
                if item_kind(item) == "webclip" and _image_type(item.get("iconData") or b""):
                    available.add(str(item.get("displayIdentifier")))
        return {
            "available": sorted(available),
            "pending": self.icons_pending,
            "wallpaper": self.wallpaper_version(),
        }

    def wallpaper_version(self) -> str | None:
        """Changes when the wallpaper does; ``None`` when there is none to show."""
        found = self.wallpaper_image()
        return hashlib.sha256(found[0]).hexdigest()[:16] if found else None

    def wallpaper_image(self) -> tuple[bytes, str] | None:
        data = self.wallpaper
        kind = _image_type(data) if isinstance(data, bytes) else None
        if kind is None or (kind == "image/svg+xml" and not self.settings.demo):
            return None
        return data, kind

    def icon(self, identifier: str) -> tuple[bytes, str] | None:
        data = self.icons.get(identifier)
        if data is None and self.read is not None:
            for item in iter_items(self.read["state"]):
                if item_kind(item) == "webclip" and item.get("displayIdentifier") == identifier:
                    data = item.get("iconData")
                    break
        if not isinstance(data, bytes):
            return None
        kind = _image_type(data)
        if kind is None or (kind == "image/svg+xml" and not self.settings.demo):
            return None
        return data, kind

    # ------------------------------------------------------------------ files

    def export(self, layout: Mapping[str, Any], remove: Iterable[str] = ()) -> str:
        plan, issues = self.plan(layout, remove)
        if plan is None:
            raise LayoutProblems(issues)
        assert self.read is not None
        state = {"buttonBar": plan.payload["buttonBar"], "iconLists": plan.payload["iconLists"]}
        return api.export_layout(
            {"state": state, "apps": self.read.get("apps", {})},
            pull=self.read_file.name if self.read_file else None,
            note=f"Edited in the IconShuffle editor. {api.pull_note(self.read)}",
        )

    def import_layout(self, text: str) -> dict[str, Any]:
        """A layout file as an editor view, against the current read."""
        if self.read is None or self.view is None:
            raise NoRead("read the phone first")
        try:
            plan = plan_layout(load_layout(text), self.read, allow_removal=True)
        except LayoutError as error:
            raise LayoutProblems([issue.to_dict() for issue in error.issues]) from error
        state = {"buttonBar": plan.payload["buttonBar"], "iconLists": plan.payload["iconLists"]}
        view = describe({"state": state, "apps": self.read.get("apps", {})})
        # Folders have no ids on the phone; keep the current ids for the same folders.
        match_folders(self.view, view, prefix="imported")
        names = {}
        for item in iter_items(self.read["state"]):
            if not is_folder(item) and item_kind(item) in {"widget", "webclip", "webapp"}:
                names[item.get("displayIdentifier")] = item_label(item, self.read)
        return {
            "view": {"dock": view["dock"], "pages": view["pages"]},
            "removed": [{"id": ident, "name": names.get(ident, ident)} for ident in plan.removed],
        }

    def backup_path(self, name: str) -> Path:
        """A backup by its plain file name in the backup directory, nothing else."""
        return find_backup(self.settings.backup_dir, name, allow_paths=False)

    def backups(self) -> list[dict[str, Any]]:
        if self.settings.showcase is not None:
            return []
        return [
            backup.to_dict()
            for backup in list_backups(
                self.settings.backup_dir, limit=MAX_BACKUPS, cache=self._backup_details
            )
        ]


def item_label(item: Mapping[str, Any], read: Mapping[str, Any]) -> str:
    """Display name of a widget, web clip or web app for confirmations."""
    name = item.get("displayName")
    if isinstance(name, str) and name:
        return name
    apps = read.get("apps", {}) or {}
    owner = item.get("containerBundleIdentifier") or item.get("bundleIdentifier")
    meta = apps.get(owner) if isinstance(owner, str) else None
    if isinstance(meta, Mapping) and meta.get("name"):
        label = str(meta["name"])
        return f"{label} widget" if item_kind(item) == "widget" else f"{label} web app"
    return str(item.get("displayIdentifier", "?"))


def api_version() -> str:
    from .. import __version__

    return __version__
