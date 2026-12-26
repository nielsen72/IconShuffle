from __future__ import annotations

import json

import pytest

import samples
from ios_homescreen.export import export_layout
from ios_homescreen.model import describe, to_document
from ios_homescreen.planner import LayoutError, plan_layout
from ios_homescreen.report import app_places
from ios_homescreen.state import same_layout


def _find(items, item_id):
    return next(item for item in items if item["id"] == item_id)


def test_describe_is_plain_json_with_kinds_sizes_and_the_app_library():
    read = samples.read_snapshot()
    read["device"] = {"name": "Test iPhone", "ios_version": "26.0"}

    view = json.loads(json.dumps(describe(read)))

    assert [item["id"] for item in view["dock"]][:2] == [
        "com.apple.mobilephone",
        "com.apple.mobilesafari",
    ]
    assert [page["cells"] for page in view["pages"]] == [20, 18]
    assert view["limits"] == {
        "dock_items": 4,
        "page_cells": 24,
        "widget_cells": {"small": 4, "medium": 8, "large": 16, "extraLarge": 16},
    }
    page1, page2 = view["pages"][0]["items"], view["pages"][1]["items"]
    weather = _find(page1, samples.WEATHER_WIDGET)
    assert (weather["type"], weather["size"], weather["cells"]) == ("widget", "medium", 8)
    webapp = _find(page1, samples.WEBAPP_PAGE)
    assert webapp["type"] == "webapp"
    assert webapp["app"] == "com.apple.mobilesafari"
    assert _find(page2, samples.STACK)["stack"] is True
    assert _find(page2, samples.OFFLOADED)["offloaded"] is True
    folders = [item for page in view["pages"] for item in page["items"] if item["type"] == "folder"]
    assert [(f["id"], f["name"], len(f["pages"])) for f in folders] == [
        ("folder-1", "Utilities", 1),
        ("folder-2", "Media", 2),
    ]
    assert len(view["library"]) == 31
    assert view["device"] == {"name": "Test iPhone", "ios_version": "26.0"}


def test_describe_then_to_document_plans_back_to_the_same_layout():
    read = samples.read_snapshot()

    document = to_document(json.loads(json.dumps(describe(read))))
    plan = plan_layout(document, read)

    assert same_layout(plan.payload, read["state"])


def test_an_edited_view_becomes_a_valid_plan():
    read = samples.read_snapshot()
    view = describe(read)
    camera = view["dock"].pop()
    view["pages"][1]["items"].append(camera)
    view["dock"].append(view["library"][0])  # bring an App Library app to the dock

    plan = plan_layout(to_document(view), read)

    assert plan.to_home_screen == (view["library"][0]["id"],)
    assert plan.payload["iconLists"][1][-1]["bundleIdentifier"] == "com.apple.camera"


def test_problems_come_back_with_codes_and_locations():
    read = samples.read_snapshot()
    view = describe(read)
    view["dock"].append(view["library"][0])  # five dock items
    view["pages"][0]["items"].append({"type": "widget", "id": "NOT-THERE"})
    view["pages"][1]["items"].append(view["dock"][0])  # Phone twice

    with pytest.raises(LayoutError) as error:
        plan_layout(to_document(view), read)

    issues = error.value.to_dict()["issues"]
    json.dumps(issues)
    assert [issue["code"] for issue in issues] == ["dock_full", "unknown_item", "duplicate_item"]
    assert issues[0]["details"] == {"count": 5, "capacity": 4}
    assert issues[1]["location"] == {"section": "page", "page": 1, "item": 14}
    assert issues[2]["details"]["id"] == "com.apple.mobilephone"
    assert str(error.value).startswith("3 problems in the layout:")


def test_page_capacity_issue_carries_the_numbers():
    read = samples.read_snapshot()
    view = describe(read)
    view["pages"][1]["items"].extend(view["library"][:7])  # 18 + 7 = 25 cells

    with pytest.raises(LayoutError) as error:
        plan_layout(to_document(view), read)

    (issue,) = error.value.issues
    assert issue.code == "page_full"
    assert issue.location.page == 2
    assert issue.details == {"cells": 25, "capacity": 24}


def test_issues_inside_folders_point_into_the_folder():
    read = samples.read_snapshot()
    view = describe(read)
    folder = _find(view["pages"][0]["items"], "folder-1")
    folder["pages"][0].append({"type": "widget", "id": samples.WEATHER_WIDGET})

    with pytest.raises(LayoutError) as error:
        plan_layout(to_document(view), read)

    (issue,) = error.value.issues
    assert issue.code == "widget_in_folder"
    assert issue.location.to_dict() == {
        "section": "page",
        "page": 1,
        "item": 10,
        "folder": "Utilities",
        "folder_page": 1,
        "folder_item": 6,
    }


# ------------------------------------------------------------------ widgets


def test_a_widget_says_which_app_it_belongs_to_and_what_it_is():
    read = samples.read_snapshot()
    read["apps"]["com.apple.weather"] = {"name": "Weather", "type": "System"}
    page1 = describe(read)["pages"][0]["items"]

    weather = _find(page1, samples.WEATHER_WIDGET)

    assert weather["stack"] is False
    assert weather["apps"] == ["com.apple.weather"]
    assert weather["widgets"] == [
        {"app": "com.apple.weather", "name": "Weather", "kind": "Forecast"}
    ]
    assert weather["selected"] == 0
    assert weather["name"] == "Weather"


def test_a_stack_lists_its_widgets_and_the_one_the_phone_shows():
    page2 = describe(samples.read_snapshot())["pages"][1]["items"]

    stack = _find(page2, samples.STACK)

    assert stack["stack"] is True
    assert (stack["size"], stack["cells"]) == ("small", 4)
    assert [(w["app"], w["name"], w["kind"]) for w in stack["widgets"]] == [
        ("com.apple.mobilecal", "Calendar", "Upnext"),
        ("com.apple.reminders", "Reminders", "List"),
    ]
    assert stack["selected"] == 1  # userSelectedElementIdentifier names the second one
    assert stack["name"] == "Calendar, Reminders"


def test_two_widgets_of_one_app_share_its_name_but_not_their_id():
    page2 = describe(samples.read_snapshot())["pages"][1]["items"]

    first, second = _find(page2, samples.LIGHTS_A), _find(page2, samples.LIGHTS_B)

    assert (
        first["widgets"]
        == second["widgets"]
        == [{"app": "com.example.lights", "name": "Lights", "kind": "Scene"}]
    )
    assert first["id"] != second["id"]


def test_without_a_container_id_the_widget_belongs_to_the_app_its_extension_is_in():
    read = {
        "state": [
            [],
            [
                {
                    "elementType": "widget",
                    "bundleIdentifier": "com.example.lights.widgets.extension",
                    "displayIdentifier": "W-1",
                    "widgetIdentifier": "WidgetKitExtension",
                    "gridSize": "medium",
                }
            ],
        ],
        "apps": {"com.example.lights": {"name": "Lights", "type": "User"}},
    }

    (widget,) = describe(read)["pages"][0]["items"]

    assert widget["widgets"] == [{"app": "com.example.lights", "name": "Lights", "kind": ""}]


@pytest.mark.parametrize(
    ("identifier", "app", "kind"),
    [
        ("com.apple.weather.forecast", "Weather", "Forecast"),
        ("UpNextWidget", "Calendar", "Up Next"),
        ("up-next", "Calendar", "Up Next"),
        ("SceneWidget", "Lights", "Scene"),
        ("com.apple.weather.Weather", "Weather", ""),
        ("WidgetKitExtension", "Lights", ""),
        ("3F2A9C11-0000-4000-8000-000000000001", "Lights", ""),
        ("", "Lights", ""),
        (None, "Lights", ""),
    ],
)
def test_widget_kinds_are_readable_or_left_out(identifier, app, kind):
    from ios_homescreen.model import widget_kind

    assert widget_kind(identifier, app) == kind


def test_a_second_icon_of_an_app_is_not_called_a_web_app():
    # Same shape as a Safari web app, but with the app's own bundle id (rejig-app/rejig#6).
    photos = "com.apple.mobileslideshow"
    second = {"displayIdentifier": "F7F9EBCE", "iconLists": [], "iconType": "app"}
    read = {
        "state": [
            [],
            [
                {"bundleIdentifier": photos, "displayIdentifier": photos},
                {**second, "bundleIdentifier": photos},
                {"displayIdentifier": "9E8D7C6B", "bundleIdentifier": "com.apple.mobilesafari"},
            ],
        ],
        "apps": {
            photos: {"name": "Photos", "type": "System"},
            "com.apple.mobilesafari": {"name": "Safari", "type": "System"},
        },
    }

    items = describe(read)["pages"][0]["items"]
    extra, web_app = _find(items, "F7F9EBCE"), _find(items, "9E8D7C6B")
    text = export_layout(read)

    assert (extra["type"], extra["name"], extra.get("extra_icon")) == (
        "webapp",
        "Photos (extra icon)",
        True,
    )
    assert (web_app["name"], web_app.get("extra_icon")) == ("Safari web app", None)
    assert "# extra icon (Photos)" in text
    assert "# web app (Safari)" in text
    assert plan_layout(text, read).payload["iconLists"] == read["state"][1:]


PHOTOS = "com.apple.mobileslideshow"


def _extra_icon_read(*items, **meta):
    return {
        "state": [[], [{"bundleIdentifier": "com.a", "displayIdentifier": "com.a"}, *items]],
        "apps": {
            "com.a": {"name": "A", "type": "User"},
            PHOTOS: {"name": "Photos", "type": "System", **meta},
        },
    }


SECOND = {"bundleIdentifier": PHOTOS, "displayIdentifier": "F7F9EBCE", "iconType": "app"}


def test_an_app_with_only_an_extra_icon_is_not_offered_from_the_library():
    # Adding it from there would give the app two icons.
    read = _extra_icon_read(SECOND)

    view = describe(read)

    assert view["library"] == []
    assert view["pages"][0]["items"][1]["extra_of"] == "Photos"
    assert "Only in the App Library" not in export_layout(read)
    (photos,) = [app for app in app_places(read) if app["id"] == PHOTOS]
    assert photos["name"] == "Photos"
    assert photos["where"] == {"section": "page", "page": 1, "index": 2}


def test_an_app_with_only_an_extra_icon_is_still_ignored_in_a_write():
    # Its own icon is not on the home screen; left out of `ignored`, SpringBoard adds it.
    read = _extra_icon_read(SECOND)

    plan = plan_layout(export_layout(read), read)

    assert plan.payload["ignored"] == [PHOTOS]


def test_the_own_icon_says_where_an_app_with_two_icons_is():
    own = {"bundleIdentifier": PHOTOS, "displayIdentifier": PHOTOS}

    places = app_places(_extra_icon_read(SECOND, own))

    assert [app["where"]["index"] for app in places if app["id"] == PHOTOS] == [3]


BROWSER = "com.example.browser"


def test_a_web_app_with_its_own_name_does_not_place_the_browser():
    item = {"bundleIdentifier": BROWSER, "displayIdentifier": "F7F9EBCE", "displayName": "Planner"}
    read = _extra_icon_read(item)
    read["apps"] = {"com.a": read["apps"]["com.a"], BROWSER: {"name": "Browser", "type": "User"}}

    view = describe(read)

    assert [app["id"] for app in view["library"]] == [BROWSER]
    assert "extra_of" not in view["pages"][0]["items"][1]


def test_an_apple_app_named_in_the_phones_language_is_still_an_extra_icon():
    view = describe(_extra_icon_read({**SECOND, "displayName": "Fotos"}))

    assert view["library"] == []
    assert view["pages"][0]["items"][1]["extra_of"] == "Photos"


@pytest.mark.parametrize(("name", "extra"), [("Safari", True), ("Planner", False), (None, False)])
def test_only_a_safari_item_named_safari_is_a_second_safari_icon(name, extra):
    safari = "com.apple.mobilesafari"
    item = {"bundleIdentifier": safari, "displayIdentifier": "F7F9EBCE", "iconType": "app"}
    if name:
        item["displayName"] = name
    read = {"state": [[], [item]], "apps": {safari: {"name": "Safari", "type": "System"}}}

    view = describe(read)

    assert [app["id"] for app in view["library"]] == ([] if extra else [safari])
    assert ("extra_of" in view["pages"][0]["items"][0]) is extra


def test_leaving_out_an_extra_icon_says_how_to_remove_it():
    read = _extra_icon_read(SECOND)

    with pytest.raises(LayoutError, match="Remove from Home Screen") as error:
        plan_layout('[[pages]]\nitems = ["com.a"]', read)

    assert error.value.issues[0].details["extra_icon"] is True
