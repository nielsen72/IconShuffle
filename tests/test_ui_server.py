"""The browser UI's HTTP API, run against fake phones. Nothing talks to a device."""

from __future__ import annotations

import asyncio
import json
import time
from copy import deepcopy

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx2")

from starlette.testclient import TestClient

import samples
from fakes import FakeSpringBoard
from ios_homescreen.device import DeviceError
from ios_homescreen.snapshots import make_backup
from ios_homescreen.state import load_plist, same_layout, save_plist, visible_apps
from ios_homescreen.transport import TransportError
from ios_homescreen.ui.app import create_app
from ios_homescreen.ui.session import MemoryIcons, Session, Settings
from ios_homescreen.workflow import Timing

TOKEN = "test-token-0123456789abcdef"
PORT = 48765
ORIGIN = f"http://127.0.0.1:{PORT}"
FAST = Timing(read_timeout=2, write_timeout=1, verify_attempts=2, verify_interval=0)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def phone(**kwargs) -> FakeSpringBoard:
    return FakeSpringBoard(samples.home_screen(), samples.installed_apps(), **kwargs)


def make_session(tmp_path, device, *, demo=False, icons=None, **extra) -> Session:
    async def opener(emit):
        if isinstance(device, Exception):
            raise device
        return device

    settings = Settings(
        data_dir=tmp_path / "data",
        backup_dir=tmp_path / "data" / "backups",
        timing=FAST,
        demo=demo,
    )
    return Session(settings, opener=opener, icons=icons or MemoryIcons(), **extra)


class Api:
    """A logged-in browser: session cookie plus the token header and our Origin."""

    def __init__(self, client: TestClient):
        self.client = client
        client.cookies.set(f"ihs_{PORT}", TOKEN)
        self.headers = {"X-IHS-Token": TOKEN, "Origin": ORIGIN}

    def get(self, path, **kwargs):
        return self.client.get(path, headers={**self.headers, **kwargs.pop("headers", {})})

    def post(self, path, body=None, **kwargs):
        return self.client.post(
            path, json=body or {}, headers={**self.headers, **kwargs.pop("headers", {})}
        )

    def wait(self, timeout=10.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.get("/api/job").json()["job"]
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)
        raise AssertionError("the job did not finish")

    def read(self) -> dict:
        assert self.post("/api/read").status_code == 202
        assert self.wait()["state"] == "done"
        return self.get("/api/state").json()


@pytest.fixture
def make_api(tmp_path):
    clients = []

    def build(device=None, **kwargs):
        session = make_session(tmp_path, device if device is not None else phone(), **kwargs)
        client = TestClient(create_app(session, token=TOKEN, port=PORT), base_url=ORIGIN)
        client.__enter__()
        clients.append(client)
        api = Api(client)
        api.session = session
        return api

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def layout_of(view: dict) -> dict:
    return {"dock": view["dock"], "pages": [{"items": p["items"]} for p in view["pages"]]}


def find(items, ident):
    return next(item for item in items if item["id"] == ident)


# ------------------------------------------------------------------ security


def test_the_page_needs_the_token_once_then_a_cookie(make_api):
    api = make_api()
    client = api.client
    client.cookies.clear()

    assert client.get("/").status_code == 403
    assert client.get("/?token=wrong").status_code == 403
    entry = client.get(f"/?token={TOKEN}", follow_redirects=False)

    assert entry.status_code == 303
    assert entry.headers["location"] == "/"
    cookie = entry.headers["set-cookie"]
    assert f"ihs_{PORT}={TOKEN}" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie
    page = client.get("/")
    assert page.status_code == 200
    assert f'<meta name="ihs-token" content="{TOKEN}"' in page.text
    assert "script-src 'self' 'sha256-" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY"


def test_api_calls_need_the_cookie_and_the_token_header(make_api):
    api = make_api()

    assert api.get("/api/state").status_code == 200
    no_header = api.client.get("/api/state")
    assert (no_header.status_code, no_header.json()["code"]) == (403, "no_token")
    api.client.cookies.clear()
    no_cookie = api.get("/api/state")
    assert (no_cookie.status_code, no_cookie.json()["code"]) == (403, "no_session")


@pytest.mark.parametrize("host", ["evil.example", f"evil.example:{PORT}", "127.0.0.1:1"])
def test_foreign_host_names_are_refused(make_api, host):
    # DNS rebinding: a foreign name that resolves to 127.0.0.1 must not reach the API.
    api = make_api()

    response = api.get("/api/state", headers={"Host": host})

    assert (response.status_code, response.json()["code"]) == (403, "unknown_host")


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_requests_from_other_sites_are_refused(make_api, site):
    api = make_api()

    for response in (
        api.get("/api/state", headers={"Sec-Fetch-Site": site}),
        api.get("/api/icons/com.apple.Maps", headers={"Sec-Fetch-Site": site}),
        api.client.get("/", headers={"Sec-Fetch-Site": site}),
    ):
        assert response.status_code == 403


@pytest.mark.parametrize("origin", [None, "http://evil.example", f"http://localhost:{PORT + 1}"])
def test_state_changes_need_our_own_origin(make_api, origin):
    api = make_api()
    headers = {"X-IHS-Token": TOKEN}
    if origin:
        headers["Origin"] = origin

    response = api.client.post("/api/read", json={}, headers=headers)

    assert (response.status_code, response.json()["code"]) == (403, "bad_origin")
    assert api.session.job is None


def test_icons_need_the_cookie_but_not_the_header(make_api):
    icons = MemoryIcons()
    icons.put("com.apple.Maps", PNG)
    api = make_api(icons=icons)

    image = api.client.get("/api/icons/com.apple.Maps")
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.headers["cross-origin-resource-policy"] == "same-origin"
    again = api.client.get(
        "/api/icons/com.apple.Maps", headers={"If-None-Match": image.headers["etag"]}
    )
    assert again.status_code == 304
    api.client.cookies.clear()
    assert api.client.get("/api/icons/com.apple.Maps").status_code == 403


def test_only_images_are_served_as_icons(make_api):
    icons = MemoryIcons()
    icons.put("com.example.html", b"<html><script>alert(1)</script>")
    icons.put("com.example.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    api = make_api(icons=icons)

    assert api.get("/api/icons/com.example.html").status_code == 404
    # SVG only comes from the generated demo icons, never from a phone.
    assert api.get("/api/icons/com.example.svg").status_code == 404
    assert api.get("/api/icons/..%2F..%2Fetc%2Fpasswd").status_code == 404


def test_api_responses_are_not_cached_and_not_embeddable(make_api):
    response = make_api().get("/api/state")

    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "access-control-allow-origin" not in response.headers


def test_the_server_listens_on_localhost_only():
    from ios_homescreen.ui import _listen

    sock = _listen(0)
    try:
        assert sock.getsockname()[0] == "127.0.0.1"
    finally:
        sock.close()


# ------------------------------------------------------------------ reading


def test_read_gives_the_view_the_apps_and_saves_the_read(make_api, tmp_path):
    device = phone()
    api = make_api(device)

    state = api.read()

    view = state["read"]["view"]
    assert view["dock"][0]["id"] == "com.apple.mobilephone"
    assert len(view["pages"]) == 2
    tips = {"id": "com.apple.tips", "name": "tips", "type": "System", "offloaded": False}
    (listed,) = [app for app in state["read"]["apps"] if app["id"] == "com.apple.tips"]
    assert {key: listed[key] for key in tips} == tips
    assert state["device"]["name"] == "Test iPhone"
    assert state["connection"]["kind"] == "demo" or state["connection"]["label"]
    assert state["error"] is None
    saved = sorted((tmp_path / "data" / "pulls").glob("pull-*.plist"))
    assert len(saved) == 1
    assert load_plist(saved[0])["state"] == samples.home_screen()
    assert device.closed


def test_icons_are_fetched_after_a_read(make_api):
    class WithPng(FakeSpringBoard):
        async def icons(self, identifiers):
            return {ident: PNG if ident == "com.apple.Maps" else None for ident in identifiers}

    api = make_api(WithPng(samples.home_screen(), samples.installed_apps()))
    api.read()
    deadline = time.monotonic() + 5
    while api.get("/api/icons").json()["pending"] and time.monotonic() < deadline:
        time.sleep(0.02)

    assert "com.apple.Maps" in api.get("/api/icons").json()["available"]
    assert api.get("/api/icons/com.apple.Maps").content == PNG


def test_hidden_system_services_are_not_shown_or_fetched(make_api):
    installed = samples.installed_apps()
    installed["com.apple.AirDropUI"] = {"name": "AirDropUI", "type": "System", "hidden": True}

    class Asked(FakeSpringBoard):
        def __init__(self, *args):
            super().__init__(*args)
            self.asked = []

        async def icons(self, identifiers):
            self.asked.extend(identifiers)
            return await super().icons(identifiers)

    device = Asked(samples.home_screen(), installed)
    api = make_api(device)

    state = api.read()
    deadline = time.monotonic() + 5
    while api.get("/api/icons").json()["pending"] and time.monotonic() < deadline:
        time.sleep(0.02)

    assert "com.apple.AirDropUI" not in {app["id"] for app in state["read"]["apps"]}
    assert "com.apple.AirDropUI" not in {app["id"] for app in state["read"]["view"]["library"]}
    assert "com.apple.AirDropUI" not in device.asked
    assert "com.apple.tips" in device.asked


def test_a_missing_phone_becomes_a_friendly_state(make_api):
    api = make_api(TransportError("no iPhone found over USB", code="no_usb_device"))

    api.post("/api/read")
    job = api.wait()
    state = api.get("/api/state").json()

    assert job["state"] == "failed"
    assert state["read"] is None
    assert state["error"]["code"] == "no_usb_device"
    assert state["error"]["title"] == "No iPhone found over USB"
    assert any("Trust This Computer" in step for step in state["error"]["steps"])
    assert "Traceback" not in json.dumps(state)


def test_only_one_job_at_a_time(make_api):
    class Slow(FakeSpringBoard):
        async def read_state(self):
            await asyncio.sleep(0.3)
            return await super().read_state()

    api = make_api(Slow(samples.home_screen(), samples.installed_apps()))

    assert api.post("/api/read").status_code == 202
    busy = api.post("/api/read")
    assert (busy.status_code, busy.json()["code"]) == (409, "busy")
    api.wait()


def test_job_events_stream_as_ndjson(make_api):
    api = make_api()
    api.read()

    response = api.get("/api/job/events?since=0")
    lines = [json.loads(line) for line in response.text.splitlines()]

    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert [line["seq"] for line in lines[:-1]] == list(range(1, len(lines)))
    assert lines[0]["event"]["code"] == "reading"
    assert lines[-1]["done"] is True
    assert lines[-1]["job"]["state"] == "done"


# ------------------------------------------------------------------ planning


def test_plan_lists_changes_and_problems_with_codes(make_api):
    api = make_api()
    view = api.read()["read"]["view"]
    layout = layout_of(view)
    camera = layout["dock"].pop()
    layout["pages"][1]["items"].append(camera)

    result = api.post("/api/plan", {"layout": layout}).json()

    assert result["ok"]
    assert result["dirty"]
    assert [(c["kind"], c["id"]) for c in result["changes"]] == [("moved", "com.apple.camera")]
    assert result["changes"][0]["to"] == {"section": "page", "page": 2, "index": 10}

    layout["dock"] += [camera, view["pages"][0]["items"][1]]
    issues = api.post("/api/plan", {"layout": layout}).json()["issues"]
    codes = [issue["code"] for issue in issues]
    assert "dock_full" in codes
    assert "duplicate_item" in codes


def test_unchanged_layout_is_not_dirty(make_api):
    api = make_api()
    view = api.read()["read"]["view"]

    result = api.post("/api/plan", {"layout": layout_of(view)}).json()

    assert result == {
        "ok": True,
        "issues": [],
        "changes": [],
        "summary": result["summary"],
        "dirty": False,
    }


def test_sort_orders_pages_by_name_and_keeps_dock_widgets_and_folders(make_api):
    api = make_api()
    layout = layout_of(api.read()["read"]["view"])

    result = api.post("/api/sort", {"layout": layout}).json()["layout"]

    assert result["dock"] == layout["dock"]
    names = [
        item["name"]
        for page in result["pages"]
        for item in page["items"]
        if item["type"] != "widget"
    ]
    assert names == sorted(names, key=str.casefold)
    folders = {
        item["name"]: item["pages"]
        for page in result["pages"]
        for item in page["items"]
        if item["type"] == "folder"
    }
    before = {
        item["name"]: item["pages"]
        for page in layout["pages"]
        for item in page["items"]
        if item["type"] == "folder"
    }
    assert folders == before


def test_suggested_folders_make_a_layout_that_can_be_applied(make_api):
    api = make_api()
    layout = layout_of(api.read()["read"]["view"])
    apps = api.post("/api/folders/suggest", {"layout": layout, "names": {}}).json()["apps"]
    groups = [{"name": "Alle", "apps": [x["id"] for x in apps]}]

    result = api.post("/api/folders", {"layout": layout, "groups": groups}).json()["layout"]
    plan = api.post("/api/plan", {"layout": result}).json()

    assert apps
    assert plan["ok"]
    assert {c["kind"] for c in plan["changes"]}.isdisjoint({"to_library", "removed"})
    assert api.post("/api/folders", {"layout": layout, "groups": "x"}).status_code >= 400


def _library_app(api, kind="User"):
    data = api.read()["read"]
    shown = visible_apps(api.session.read["state"])
    return next(a["id"] for a in data["apps"] if a["type"] == kind and a["id"] not in shown)


def test_deleting_an_app_takes_it_off_the_phone_and_leaves_the_layout(make_api):
    device = phone()
    device._installed["com.example.gone"] = {"name": "Gone", "type": "User"}
    api = make_api(device)
    ident = _library_app(api)
    before = api.get("/api/state").json()["read"]["view"]

    assert api.post("/api/apps/delete", {"id": ident}).status_code == 202
    assert api.wait()["state"] == "done"

    after = api.get("/api/state").json()["read"]
    assert device.uninstalled == [ident]
    assert ident not in {a["id"] for a in after["apps"]}
    assert after["view"]["pages"] == before["pages"]
    assert device.writes == []


def test_an_app_on_the_home_screen_can_be_deleted_and_its_icon_goes(make_api):
    device = phone()
    api = make_api(device)
    api.read()
    apps = {a["id"]: a for a in api.get("/api/state").json()["read"]["apps"]}
    ident = next(
        i for i in sorted(visible_apps(api.session.read["state"])) if apps[i]["type"] == "User"
    )

    assert api.post("/api/apps/delete", {"id": ident}).status_code == 202
    assert api.wait()["state"] == "done"

    assert device.uninstalled == [ident]
    assert ident not in visible_apps(api.session.read["state"])
    assert ident not in {a["id"] for a in api.get("/api/state").json()["read"]["apps"]}
    assert device.writes == []


def test_only_apps_the_user_installed_can_be_deleted(make_api):
    device = phone()
    device._installed["com.apple.builtin"] = {"name": "Built in", "type": "System"}
    api = make_api(device)
    assert api.post("/api/apps/delete", {"id": "x"}).status_code >= 400
    api.read()

    for ident in ("com.apple.builtin", "not.installed", ""):
        assert api.post("/api/apps/delete", {"id": ident}).status_code >= 400
    assert device.uninstalled == []


def test_a_refused_delete_is_an_error_and_the_app_stays_listed(make_api):
    device = phone()
    device._installed["com.example.kept"] = {"name": "Kept", "type": "User"}
    device.uninstall_error = DeviceError("the iPhone refused", code="uninstall_refused")
    api = make_api(device)
    ident = _library_app(api)

    api.post("/api/apps/delete", {"id": ident})
    job = api.wait()

    assert job["state"] == "failed"
    assert "refused" in job["error"]["detail"]
    assert ident in {a["id"] for a in api.get("/api/state").json()["read"]["apps"]}


def test_removing_a_widget_needs_the_users_confirmation(make_api):
    api = make_api()
    layout = layout_of(api.read()["read"]["view"])
    layout["pages"][1]["items"] = [
        i for i in layout["pages"][1]["items"] if i["id"] != samples.LIGHTS_A
    ]

    refused = api.post("/api/plan", {"layout": layout}).json()
    allowed = api.post("/api/plan", {"layout": layout, "remove": [samples.LIGHTS_A]}).json()

    assert [i["code"] for i in refused["issues"]] == ["removal_not_allowed"]
    assert refused["issues"][0]["details"] == {"ids": [samples.LIGHTS_A]}
    assert allowed["ok"]
    assert allowed["summary"]["removed"] == [samples.LIGHTS_A]
    assert [c["kind"] for c in allowed["changes"]] == ["removed"]


def test_web_clips_cannot_be_removed_from_the_ui_either(make_api):
    api = make_api()
    layout = layout_of(api.read()["read"]["view"])
    layout["pages"][0]["items"] = [
        i for i in layout["pages"][0]["items"] if i["id"] != samples.STATUS_CLIP
    ]

    result = api.post("/api/plan", {"layout": layout, "remove": [samples.STATUS_CLIP]}).json()

    assert [i["code"] for i in result["issues"]] == ["not_removable"]
    assert result["issues"][0]["details"]["name"] == "Status"


def test_empty_pages_are_dropped_and_issues_keep_the_editors_page_numbers(make_api):
    api = make_api()
    view = api.read()["read"]["view"]
    layout = layout_of(view)
    layout["pages"].insert(1, {"items": []})  # editor page 2 is empty
    extra = [
        {"type": "app", "id": a["id"]}
        for a in view["library"]
        if a["id"].startswith("com.example.app")
    ][:7]
    layout["pages"][2]["items"] += extra  # editor page 3: 18 + 7 = 25 cells

    result = api.post("/api/plan", {"layout": layout}).json()

    (issue,) = result["issues"]
    assert issue["code"] == "page_full"
    assert issue["location"]["page"] == 3


def test_bad_requests_are_rejected_cleanly(make_api):
    api = make_api()
    api.read()

    assert api.post("/api/plan", {"layout": "nope"}).status_code == 400
    raw = api.client.post(
        "/api/plan",
        content=b"{not json",
        headers={**api.headers, "content-type": "application/json"},
    )
    assert raw.status_code == 400
    form = api.client.post("/api/plan", data={"a": "b"}, headers=api.headers)
    assert form.status_code == 400


# ------------------------------------------------------------------ applying


def edited(view: dict) -> tuple[dict, dict]:
    """A realistic edit: a new folder, an app to the App Library, one from it, a move."""
    layout = layout_of(deepcopy(view))
    page1 = layout["pages"][0]["items"]
    maps = find(page1, "com.apple.Maps")
    clock = find(page1, "com.apple.mobiletimer")
    page1[page1.index(maps)] = {
        "type": "folder",
        "id": "new-folder-1",
        "name": "Getting around",
        "pages": [[maps, clock]],
    }
    page1.remove(clock)
    page1.remove(find(page1, "com.apple.mobilenotes"))  # to the App Library
    library = view["library"][0]
    layout["pages"][1]["items"].append({"type": "app", "id": library["id"], "name": "x"})
    layout["dock"].reverse()
    return layout, library


def test_an_edit_applies_verifies_and_becomes_the_new_baseline(make_api, tmp_path):
    device = phone()
    api = make_api(device)
    view = api.read()["read"]["view"]
    layout, library = edited(view)

    check = api.post("/api/plan", {"layout": layout}).json()
    assert check["ok"]
    kinds = {c["kind"] for c in check["changes"]}
    assert {"folder_created", "moved", "to_library", "added", "reordered"} <= kinds
    assert check["summary"]["to_library"] == ["com.apple.mobilenotes"]
    assert check["summary"]["to_home_screen"] == [library["id"]]

    assert api.post("/api/apply", {"layout": layout}).status_code == 202
    job = api.wait()

    assert job["state"] == "done"
    assert job["result"]["status"] == "applied"
    assert job["result"]["backup_name"].startswith("backup-")
    codes = [e["code"] for e in job["events"]]
    assert codes[0] == "reading"
    assert "verified" in codes
    written = device.writes[-1]
    assert "com.apple.mobilenotes" in written["ignored"]
    folder = next(i for i in written["iconLists"][0] if i.get("displayName") == "Getting around")
    assert folder["listType"] == "folder"
    assert folder["displayName"] == "Getting around"
    # The phone now has the new layout and the UI starts from it.
    new_view = api.get("/api/state").json()["read"]["view"]
    assert api.post("/api/plan", {"layout": layout_of(new_view)}).json()["dirty"] is False
    assert [i["id"] for i in new_view["dock"]] == [i["id"] for i in layout["dock"]]
    assert not (tmp_path / "data" / "plans").exists()
    (backup,) = api.get("/api/backups").json()["backups"]
    assert backup["device"]["name"] == "Test iPhone"
    # A layout exported now names the pull the editor made after the write.
    toml = api.post("/api/export", {"layout": layout_of(new_view)}).json()["toml"]
    newest = max(p.name for p in (tmp_path / "data" / "pulls").glob("pull-*.plist"))
    assert f'[pull]\nsnapshot = "{newest}"' in toml


def test_a_write_the_phone_ignores_is_rolled_back(make_api):
    device = phone(ignore_writes=True)
    api = make_api(device)
    layout, _ = edited(api.read()["read"]["view"])

    api.post("/api/apply", {"layout": layout})
    job = api.wait()

    assert job["result"]["status"] == "rolled-back"
    assert job["result"]["rollback_verified"] is True
    assert same_layout(asyncio.run(device.read_state()), samples.home_screen())


def test_apply_refuses_when_the_phone_changed_since_the_read(make_api):
    device = phone()
    api = make_api(device)
    layout, _ = edited(api.read()["read"]["view"])
    device._state[1].reverse()  # someone rearranged page 1 on the phone

    api.post("/api/apply", {"layout": layout})
    refused = api.wait()
    api.post("/api/apply", {"layout": layout, "force": True})
    forced = api.wait()

    assert refused["state"] == "failed"
    assert refused["error"]["code"] == "layout_changed"
    assert forced["result"]["status"] == "applied"


NEW = "com.example.new"


def _install_on_page_2(device) -> None:
    device._installed[NEW] = {"name": "NewApp", "type": "User"}
    device._state[2].append(samples.app(NEW, "NewApp"))


def _apply(api, layout, **extra) -> dict:
    assert api.post("/api/apply", {"layout": layout, **extra}).status_code == 202
    return api.wait()


def test_a_refused_apply_lists_what_applying_anyway_would_change(make_api):
    device = phone()
    api = make_api(device)
    view = api.read()["read"]["view"]
    layout, _ = edited(view)
    _install_on_page_2(device)

    refused = _apply(api, layout, base=view["fingerprint"])
    again = _apply(api, layout, base=view["fingerprint"])

    gone = {c["id"] for c in refused["error"]["changes"] if c["kind"] == "to_library"}
    assert NEW in gone
    assert again["error"]["code"] == "layout_changed"
    assert device.writes == []


def test_applying_anyway_covers_only_the_changes_that_were_shown(make_api):
    device = phone()
    api = make_api(device)
    view = api.read()["read"]["view"]
    layout, _ = edited(view)
    device._state[1].reverse()
    _apply(api, layout, base=view["fingerprint"])
    _install_on_page_2(device)  # after the person saw the list

    refused = _apply(api, layout, base=view["fingerprint"], force=True)
    forced = _apply(api, layout, base=view["fingerprint"], force=True)

    assert refused["error"]["code"] == "layout_changed"
    assert NEW in {c.get("id") for c in refused["error"]["changes"]}
    assert forced["result"]["status"] == "applied"


@pytest.mark.parametrize("phone_changed", [True, False])
def test_deleting_an_app_does_not_hide_changes_made_on_the_phone(make_api, phone_changed):
    device = phone()
    device._installed["com.example.gone"] = {"name": "Gone", "type": "User"}
    api = make_api(device)
    view = api.read()["read"]["view"]
    layout, _ = edited(view)
    if phone_changed:
        _install_on_page_2(device)
    api.post("/api/apps/delete", {"id": "com.example.gone"})
    assert api.wait()["state"] == "done"

    job = _apply(api, layout, base=view["fingerprint"])

    if phone_changed:
        assert job["error"]["code"] == "layout_changed"
        assert device.writes == []
    else:
        assert job["result"]["status"] == "applied"


def test_apply_refuses_another_iphone(make_api):
    device = phone()
    api = make_api(device)
    layout, _ = edited(api.read()["read"]["view"])
    device.info["udid"] = "OTHER"

    job = _apply(api, layout, force=True)

    assert job["error"]["code"] == "device_changed"
    assert device.writes == []


def test_apply_with_problems_is_refused_before_anything_runs(make_api):
    device = phone()
    api = make_api(device)
    view = api.read()["read"]["view"]
    layout = layout_of(view)
    layout["dock"].append(view["library"][0])
    reads_before = device.reads

    response = api.post("/api/apply", {"layout": layout})

    assert response.status_code == 422
    assert response.json()["issues"][0]["code"] == "dock_full"
    assert device.reads == reads_before
    assert device.writes == []


def test_nothing_can_be_planned_before_a_read(make_api):
    api = make_api()

    response = api.post("/api/plan", {"layout": {"dock": [], "pages": []}})

    assert (response.status_code, response.json()["code"]) == (409, "no_read")


# ------------------------------------------------------------------ files and backups


def test_export_and_import_round_trip(make_api):
    api = make_api()
    view = api.read()["read"]["view"]
    layout, _ = edited(view)

    toml = api.post("/api/export", {"layout": layout}).json()["toml"]
    imported = api.post("/api/import", {"toml": toml}).json()

    assert toml.startswith("# iconshuffle layout")
    assert 'name = "Getting around"' in toml
    assert imported["removed"] == []
    again = api.post("/api/plan", {"layout": layout_of_pages(imported["view"])}).json()
    first = api.post("/api/plan", {"layout": layout}).json()
    assert again["summary"] == first["summary"]
    # Existing folders keep their ids, so the change list does not see them as new.
    utilities = find(imported["view"]["pages"][0]["items"], "folder-1")
    assert utilities["name"] == "Utilities"


def layout_of_pages(view: dict) -> dict:
    return {"dock": view["dock"], "pages": [{"items": p["items"]} for p in view["pages"]]}


def test_import_reports_problems_and_removals(make_api):
    api = make_api()
    api.read()

    bad = api.post("/api/import", {"toml": '[[pages]]\nitems = ["Nope"]\n'})
    broken = api.post("/api/import", {"toml": "[dock\n"})
    export = api.post("/api/export", {"layout": layout_of(api.session.view)}).json()["toml"]
    without_widget = export.replace(f'{{ type = "widget", id = "{samples.LIGHTS_A}" }},', "")
    removed = api.post("/api/import", {"toml": without_widget}).json()["removed"]

    assert bad.status_code == 422
    assert bad.json()["issues"][0]["code"] == "unknown_app"
    assert broken.json()["issues"][0]["code"] == "invalid_toml"
    assert removed == [{"id": samples.LIGHTS_A, "name": "Lights widget"}]


def test_backups_are_listed_and_restored(make_api):
    device = phone()
    api = make_api(device)
    layout, _ = edited(api.read()["read"]["view"])
    api.post("/api/apply", {"layout": layout})
    api.wait()

    (backup,) = api.get("/api/backups").json()["backups"]
    assert backup["summary"] == {"dock": 4, "pages": 2, "items": 33}
    assert api.post("/api/backups/restore", {"name": backup["name"]}).status_code == 202
    job = api.wait()

    assert job["result"]["status"] == "applied"
    assert same_layout(asyncio.run(device.read_state()), samples.home_screen())


def _saved_backup(tmp_path, state=None, info=None) -> str:
    name = "backup-20261201-100000-000000.plist"
    backup = make_backup(state or samples.home_screen(), device=info or phone().info)
    save_plist(tmp_path / "data" / "backups" / name, backup)
    return name


def _preview(api, name) -> dict:
    assert api.post("/api/backups/preview", {"name": name}).status_code == 202
    return api.wait()["result"]


def test_a_restore_is_previewed_without_writing(make_api, tmp_path):
    device = phone(strict=True)
    _install_on_page_2(device)
    api = make_api(device)
    api.read()

    preview = _preview(api, _saved_backup(tmp_path))

    assert [(c["kind"], c["id"]) for c in preview["changes"]] == [("to_library", NEW)]
    assert preview["other_device"] is None
    assert device.writes == []


def test_a_restore_stops_when_the_phone_changed_since_the_preview(make_api, tmp_path):
    device = phone()
    device._state[1].reverse()
    api = make_api(device)
    api.read()
    name = _saved_backup(tmp_path)
    expected = _preview(api, name)["expected"]
    _install_on_page_2(device)

    api.post("/api/backups/restore", {"name": name, "expected": expected})

    assert api.wait()["error"]["code"] == "restore_changed"
    assert device.writes == []


def test_a_backup_of_another_iphone_needs_a_yes(make_api, tmp_path):
    device = phone()
    device._state[1].reverse()
    api = make_api(device)
    api.read()
    name = _saved_backup(tmp_path, info={"name": "Old iPhone", "udid": "OTHER"})

    preview = _preview(api, name)
    api.post("/api/backups/restore", {"name": name})
    refused = api.wait()
    writes = len(device.writes)
    api.post("/api/backups/restore", {"name": name, "other_device": True})

    assert preview["other_device"]["name"] == "Old iPhone"
    assert refused["error"]["code"] == "device_changed"
    assert writes == 0
    assert api.wait()["result"]["status"] == "applied"


@pytest.mark.parametrize("name", ["../x.plist", "/etc/passwd", ".hidden.plist", "nope.plist", ""])
def test_restore_only_takes_backups_from_the_backup_directory(make_api, name):
    api = make_api()
    api.read()

    response = api.post("/api/backups/restore", {"name": name})

    assert response.status_code == 400
    assert api.session.job.kind == "read"


# ------------------------------------------------------------------ Wi-Fi


def test_the_editor_looks_longer_when_the_phone_does_not_answer_at_first(tmp_path):
    from fakes import FakeWifiBackend
    from ios_homescreen.transport import RemoteRecord, Transport

    class Sleepy(FakeWifiBackend):
        async def wifi(self, udid, discovery_timeout):
            if not any(call[0] == "wifi" for call in self.calls):
                self.calls.append(("wifi", udid, discovery_timeout))
                raise TransportError("the iPhone did not answer", code="not_advertising")
            return await super().wifi(udid, discovery_timeout)

    backend = Sleepy([RemoteRecord("UDID-1", tmp_path / "remote_UDID-1.plist", True)])
    session = Session(
        Settings(data_dir=tmp_path, backup_dir=tmp_path / "b", transport=Transport(wifi=True)),
        backend=backend,
    )
    events = []

    device = asyncio.run(session._connect(events.append))

    assert [call[2] for call in backend.calls] == [5.0, 12.0]
    assert "retrying" in [event.code for event in events]
    assert device.transport == "wifi"


def test_usb_failures_are_not_retried(tmp_path):
    from fakes import FakeWifiBackend
    from ios_homescreen.transport import Transport

    class Unplugged(FakeWifiBackend):
        async def usb(self, udid, pair_timeout):
            self.calls.append(("usb", udid))
            raise TransportError("no iPhone found over USB", code="no_usb_device")

    backend = Unplugged()
    session = Session(
        Settings(data_dir=tmp_path, backup_dir=tmp_path / "b", transport=Transport()),
        backend=backend,
    )

    with pytest.raises(TransportError):
        asyncio.run(session._connect(lambda event: None))
    assert backend.calls == [("usb", None)]


# ------------------------------------------------------------------ wallpaper


def settled(api) -> dict:
    """The icon state once the background fetch after a read is over."""
    deadline = time.monotonic() + 5
    while api.get("/api/icons").json()["pending"] and time.monotonic() < deadline:
        time.sleep(0.02)
    return api.get("/api/icons").json()


def test_the_wallpaper_is_fetched_after_a_read_and_served_like_an_icon(make_api):
    api = make_api(phone(wallpaper=PNG))
    assert api.get("/api/state").json()["icons"]["wallpaper"] is None

    api.read()
    version = settled(api)["wallpaper"]

    assert version
    assert api.get("/api/state").json()["icons"]["wallpaper"] == version
    # An <img> sends the cookie but cannot send the token header.
    response = api.client.get(f"/api/wallpaper?v={version}")
    assert response.status_code == 200
    assert response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert "no-store" not in response.headers["cache-control"]
    again = api.client.get("/api/wallpaper", headers={"if-none-match": response.headers["etag"]})
    assert again.status_code == 304
    api.client.cookies.clear()
    assert api.client.get("/api/wallpaper").status_code == 403


@pytest.mark.parametrize("answer", [None, OSError("no wallpaper"), b"not an image", b"<svg/>"])
def test_without_a_usable_wallpaper_the_flat_colour_stays(make_api, answer):
    api = make_api(phone(wallpaper=answer))
    api.read()

    icons = settled(api)

    assert icons["wallpaper"] is None
    assert api.get("/api/wallpaper").status_code == 404
    # A failed wallpaper does not stop the icons.
    assert "com.apple.Maps" in icons["available"]


def test_the_wallpaper_is_cached_per_iphone_for_the_next_start(tmp_path):
    def start(device):
        async def opener(emit):
            return device

        settings = Settings(
            data_dir=tmp_path / "data",
            backup_dir=tmp_path / "data" / "backups",
            timing=FAST,
            cache_root=tmp_path / "cache",
        )
        client = TestClient(
            create_app(Session(settings, opener=opener), token=TOKEN, port=PORT), base_url=ORIGIN
        )
        client.__enter__()
        return client, Api(client)

    client, first = start(phone(wallpaper=PNG))
    first.read()
    settled(first)
    client.__exit__(None, None, None)
    cached = tmp_path / "cache" / "wallpapers" / "00008120-000A1B2C3D4E5F60.png"
    assert cached.read_bytes() == PNG

    client, second = start(phone(wallpaper=OSError("not this time")))
    second.read()
    try:
        assert settled(second)["wallpaper"]
        assert second.client.get("/api/wallpaper").content == PNG
    finally:
        client.__exit__(None, None, None)


def test_the_demo_has_a_drawn_wallpaper_of_its_own(make_api):
    from ios_homescreen.ui.demo import DemoDevice

    api = make_api(DemoDevice(delay=0), demo=True)
    api.read()
    settled(api)

    response = api.client.get("/api/wallpaper")
    assert response.headers["content-type"] == "image/svg+xml"
    assert response.content.startswith(b"<svg")
    assert b"<image" not in response.content


# ------------------------------------------------------------------ showcase

SHOWCASE = f"""
[showcase]
library = ["tips", "com.apple.stocks"]

[dock]
items = ["Phone", "Safari"]

[[pages]]
items = [
  {{ type = "widget", id = "{samples.LIGHTS_A}" }},
  "Calendar",
  "Maps",
  {{ type = "folder", name = "Studio", items = ["Notes", "Clock"] }},
]
"""


@pytest.fixture
def showcase(tmp_path):
    """A showcase editor on a fake phone: ``(api, device, layout_file)``."""
    clients = []

    def build(text=SHOWCASE, device=None):
        device = device or phone()
        layout = tmp_path / "showcase.toml"
        layout.write_text(text)

        async def opener(emit):
            return device

        settings = Settings(
            data_dir=tmp_path / "data",
            backup_dir=tmp_path / "data" / "backups",
            timing=FAST,
            showcase=layout,
        )
        session = Session(settings, opener=opener, icons=MemoryIcons())
        client = TestClient(create_app(session, token=TOKEN, port=PORT), base_url=ORIGIN)
        client.__enter__()
        clients.append(client)
        api = Api(client)
        api.session = session
        return api, device, layout

    yield build
    for client in clients:
        client.__exit__(None, None, None)


def test_showcase_shows_the_file_and_only_the_listed_apps(showcase):
    api, _, _ = showcase()

    state = api.read()

    view = state["read"]["view"]
    assert state["showcase"] is True
    assert [i["id"] for i in view["dock"]] == ["com.apple.mobilephone", "com.apple.mobilesafari"]
    assert [i.get("name") for i in view["pages"][0]["items"]] == [
        "Lights",
        "Calendar",
        "Maps",
        "Studio",
    ]
    assert {app["id"] for app in view["library"]} == {"com.apple.tips", "com.apple.stocks"}
    # The widget's app gives it a name and an icon but stays out of the App Library.
    assert "com.example.lights" not in {app["id"] for app in state["read"]["apps"]}
    assert state["device"]["name"] == "iPhone 15"
    text = json.dumps(state)
    for private in ("Test iPhone", "com.apple.Health", "com.example.app01", samples.STATUS_CLIP):
        assert private not in text
    settled(api)
    available = set(api.get("/api/icons").json()["available"])
    assert "com.apple.Health" not in available
    assert {"com.apple.Maps", "com.example.lights", "com.apple.tips"} <= available


def test_showcase_never_writes(showcase, tmp_path):
    api, device, _ = showcase()
    view = api.read()["read"]["view"]
    view["dock"].reverse()

    applied = api.post("/api/apply", {"layout": layout_of(view)})
    restored = api.post("/api/backups/restore", {"name": "latest"})

    assert (applied.status_code, applied.json()["code"]) == (403, "showcase")
    assert (restored.status_code, restored.json()["code"]) == (403, "showcase")
    assert api.get("/api/backups").json()["backups"] == []
    # Editing and checking still work, against the showcase layout.
    assert api.post("/api/plan", {"layout": layout_of(view)}).json()["dirty"] is True
    assert device.writes == []
    assert not (tmp_path / "data").exists()


def test_the_showcase_device_refuses_a_write_on_its_own():
    from ios_homescreen.device import DeviceError
    from ios_homescreen.ui.showcase import ReadOnlyDevice

    device = phone()
    wrapped = ReadOnlyDevice(device)

    with pytest.raises(DeviceError) as error:
        asyncio.run(wrapped.write_state({"buttonBar": [], "iconLists": [], "ignored": []}))
    with pytest.raises(DeviceError):
        asyncio.run(wrapped.set_wifi_connections(True))

    assert error.value.code == "showcase"
    assert device.writes == []
    assert wrapped.info["name"] == "iPhone 15"
    assert asyncio.run(wrapped.read_state()) == samples.home_screen()


def test_a_showcase_file_with_problems_is_explained(showcase):
    api, _, _ = showcase(SHOWCASE.replace('"tips"', '"Nope"'))

    api.post("/api/read")
    job = api.wait()
    state = api.get("/api/state").json()

    assert job["state"] == "failed"
    assert state["error"]["title"] == "The layout has problems"
    assert "unknown app 'Nope'" in state["error"]["detail"]


def test_the_showcase_file_is_read_again_on_every_read(showcase):
    api, _, layout = showcase()
    api.read()

    layout.write_text(SHOWCASE.replace('items = ["Phone", "Safari"]', 'items = ["Safari"]'))
    view = api.read()["read"]["view"]

    assert [i["id"] for i in view["dock"]] == ["com.apple.mobilesafari"]


def test_a_phone_that_sends_no_wallpaper_is_not_asked_again(make_api):
    # iOS 27 drops the request over Wi-Fi; asking on every read only costs time.
    device = phone(wallpaper=OSError("ConnectionTerminatedError"))
    api = make_api(device)

    api.read()
    settled(api)
    api.read()
    icons = settled(api)

    assert device.wallpaper_calls == 1
    assert icons["wallpaper"] is None
    assert "com.apple.Maps" in icons["available"]


JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16

BEFORE = f"""
[dock]
items = ["Phone", "Safari"]

[[pages]]
items = [
  {{ type = "widget", id = "{samples.LIGHTS_B}" }},
  "Calendar",
  "Health",
  {{ type = "folder", name = "Studio", items = ["Notes", "Clock"] }},
]
"""


def test_a_showcase_wallpaper_is_the_phone_background(showcase, tmp_path):
    (tmp_path / "wall.jpg").write_bytes(JPEG)
    text = SHOWCASE.replace("[showcase]\n", '[showcase]\nwallpaper = "wall.jpg"\n')
    api, device, _ = showcase(text, phone(wallpaper=PNG))

    api.read()
    icons = settled(api)

    assert icons["wallpaper"]
    assert api.client.get("/api/wallpaper").content == JPEG
    assert device.wallpaper_calls == 0


def test_a_showcase_before_layout_fills_the_change_list(showcase, tmp_path):
    (tmp_path / "before.toml").write_text(BEFORE)
    text = SHOWCASE.replace("[showcase]\n", '[showcase]\nbefore = "before.toml"\n')
    api, device, _ = showcase(text)

    state = api.read()
    check = api.post("/api/plan", {"layout": layout_of(state["read"]["draft"])}).json()

    # The read is the before layout; the editor starts from the shown one.
    before = [i.get("name") for i in state["read"]["view"]["pages"][0]["items"]]
    shown = [i.get("name") for i in state["read"]["draft"]["pages"][0]["items"]]
    assert before == ["Lights", "Calendar", "Health", "Studio"]
    assert shown == ["Lights", "Calendar", "Maps", "Studio"]
    # The folder keeps its id, so it is not listed as deleted and created again.
    assert state["read"]["draft"]["pages"][0]["items"][3]["id"] == "folder-1"
    assert check["ok"] is True
    assert check["dirty"] is True
    changes = {(c["kind"], c["id"]) for c in check["changes"]}
    assert changes == {
        ("added", samples.LIGHTS_A),
        ("removed", samples.LIGHTS_B),
        ("added", "com.apple.Maps"),
        ("to_library", "com.apple.Health"),
    }
    assert "com.apple.Health" in {app["id"] for app in state["read"]["apps"]}
    assert device.writes == []


@pytest.mark.parametrize("showcase_mode", [False, True])
def test_a_wifi_read_that_fails_after_the_retry_leaves_the_reason(tmp_path, showcase_mode):
    # Both looks at the network fail: the state must carry the friendly error for the page.
    from fakes import FakeWifiBackend
    from ios_homescreen.transport import RemoteRecord, Transport

    backend = FakeWifiBackend(
        [RemoteRecord("UDID-1", tmp_path / "remote_UDID-1.plist", True)], answering=False
    )
    layout = tmp_path / "showcase.toml"
    layout.write_text(SHOWCASE)
    session = Session(
        Settings(
            data_dir=tmp_path / "data",
            backup_dir=tmp_path / "data" / "backups",
            timing=FAST,
            transport=Transport(wifi=True),
            showcase=layout if showcase_mode else None,
        ),
        backend=backend,
        icons=MemoryIcons(),
    )
    client = TestClient(create_app(session, token=TOKEN, port=PORT), base_url=ORIGIN)
    with client:
        api = Api(client)
        api.post("/api/read")
        job = api.wait()
        state = api.get("/api/state").json()

    assert [call[0] for call in backend.calls] == ["wifi", "wifi"]
    assert job["state"] == "failed"
    assert job["error"]["code"] == "not_advertising"
    assert state["read"] is None
    assert state["error"]["code"] == "not_advertising"
    assert state["error"]["title"] == "The iPhone did not answer on the network"
    assert state["error"]["steps"]


# ------------------------------------------------------------------ Apple Devices (Windows)


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (None, 200, None),
        ("apple_devices_missing", 404, "apple_devices_missing"),
        ("apple_devices_failed", 500, "apple_devices_failed"),
        ("not_windows", 400, "not_windows"),
    ],
)
def test_start_apple_devices(make_api, monkeypatch, error, status, code):
    from ios_homescreen import apple_devices

    started = []

    def fake_start():
        started.append(True)
        if error:
            raise apple_devices.AppleDevicesError("x", code=error)

    monkeypatch.setattr(apple_devices, "start", fake_start)
    api = make_api()

    answer = api.post("/api/apple-devices/start")

    assert answer.status_code == status
    assert started == [True]
    if code:
        assert answer.json()["code"] == code
    else:
        assert answer.json() == {"started": True}


def test_start_apple_devices_needs_the_token(make_api, monkeypatch):
    from ios_homescreen import apple_devices

    monkeypatch.setattr(apple_devices, "start", lambda: pytest.fail("started without the token"))
    api = make_api()

    answer = api.client.post("/api/apple-devices/start", json={})

    assert answer.status_code == 403


# ------------------------------------------------------------------ App Store types


async def _no_wait(seconds):
    return None


def _store_answers(genres):
    import urllib.parse

    sent = []

    def fetch(url):
        ids = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["bundleId"][0].split(",")
        sent.append(ids)
        return {
            "results": [{"bundleId": i, "primaryGenreId": genres[i]} for i in ids if i in genres]
        }

    return fetch, sent


def _wait_store(api, timeout=10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = api.get("/api/state").json()
        if not state["appstore"]["running"]:
            return state
        time.sleep(0.02)
    raise AssertionError("the App Store lookups did not finish")


def test_app_store_lookups_are_off_until_the_person_says_yes(make_api, tmp_path):
    fetch, sent = _store_answers({"com.example.app01": 6014})
    api = make_api(store_fetch=fetch, store_sleep=_no_wait)

    state = api.read()

    assert state["appstore"]["enabled"] is None
    assert sent == []
    apps = {app["id"]: app for app in state["read"]["apps"]}
    assert apps["com.apple.calculator"]["kind"] == "utilities"
    assert apps["com.apple.calculator"]["kind_source"] == "guess"
    assert "kind" not in apps["com.example.app01"]


def test_saying_yes_looks_up_installed_apps_and_shows_their_type(make_api, tmp_path):
    fetch, sent = _store_answers({"com.example.app01": 6014, "com.example.app02": 6015})
    api = make_api(store_fetch=fetch, store_sleep=_no_wait)
    api.read()

    answer = api.post("/api/appstore", {"enabled": True, "country": "DK"})
    assert answer.status_code == 200
    assert answer.json()["appstore"]["enabled"] is True
    state = _wait_store(api)

    asked = {ident for batch in sent for ident in batch}
    assert asked
    assert all(not ident.startswith("com.apple.") for ident in asked)
    assert state["appstore"]["country"] == "dk"
    assert state["appstore"]["done"] == state["appstore"]["total"] == len(asked)
    apps = {app["id"]: app for app in state["read"]["apps"]}
    assert apps["com.example.app01"] == {
        **apps["com.example.app01"],
        "kind": "games",
        "kind_source": "appstore",
    }
    assert apps["com.example.app02"]["kind"] == "finance"
    saved = json.loads((tmp_path / "data" / "appstore.json").read_text())
    assert saved["enabled"] is True
    assert saved["genres"]["dk"]["com.example.app01"] == 6014

    # A new read asks nothing again: every answer is kept.
    sent.clear()
    api.read()
    _wait_store(api)
    assert sent == []


def test_saying_no_is_remembered_and_nothing_is_sent(make_api, tmp_path):
    fetch, sent = _store_answers({})
    api = make_api(store_fetch=fetch, store_sleep=_no_wait)
    api.read()

    assert api.post("/api/appstore", {"enabled": False}).json()["appstore"]["enabled"] is False
    api.read()

    assert sent == []
    saved = json.loads((tmp_path / "data" / "appstore.json").read_text())
    assert saved["enabled"] is False


def test_a_store_that_does_not_answer_is_reported_and_types_are_guessed(make_api):
    def fetch(url):
        raise OSError("network is down")

    api = make_api(store_fetch=fetch, store_sleep=_no_wait)
    api.read()
    api.post("/api/appstore", {"enabled": True})
    state = _wait_store(api)

    assert "network is down" in state["appstore"]["error"]
    apps = {app["id"]: app for app in state["read"]["apps"]}
    assert apps["com.apple.calculator"]["kind_source"] == "guess"


def test_demo_mode_never_looks_up_app_types(make_api):
    api = make_api(demo=True)
    api.read()
    assert api.get("/api/state").json()["appstore"] is None
    assert api.post("/api/appstore", {"enabled": True}).status_code >= 400
