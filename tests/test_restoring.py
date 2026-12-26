"""Restoring a backup to a phone whose apps and web clips changed since."""

from __future__ import annotations

import asyncio

import samples
from fakes import FakeSpringBoard
from ios_homescreen import api
from ios_homescreen.restoring import fit_to_phone
from ios_homescreen.state import item_id, iter_items, same_layout
from ios_homescreen.workflow import Timing

FAST = Timing(read_timeout=2, write_timeout=1, verify_attempts=2, verify_interval=0)
LIGHTS = "com.example.lights"


def _phone(state=None, apps=None) -> FakeSpringBoard:
    return FakeSpringBoard(
        state or samples.home_screen(), apps or samples.installed_apps(), strict=True
    )


def _ids(state) -> set[str]:
    return {x.get("displayIdentifier") for x in iter_items(state)}


def _restore(device, tmp_path):
    return asyncio.run(api.restore(device, samples.home_screen(), backup_dir=tmp_path, timing=FAST))


def _without(state, *ids):
    return [[x for x in s if x.get("displayIdentifier") not in ids] for s in state]


def test_a_backup_from_before_an_app_was_deleted_can_be_restored(tmp_path):
    apps = samples.installed_apps()
    del apps[LIGHTS]
    now = _without(samples.home_screen(), LIGHTS, samples.LIGHTS_A, samples.LIGHTS_B)
    now[1].reverse()
    device = _phone(now, apps)

    result = _restore(device, tmp_path)

    assert result.status == "applied"
    (skipped,) = [e for e in result.events if e.code == "restore_skipped"]
    assert skipped.data["names"] == ["Lights"]
    assert not _ids(device._state) & {LIGHTS, samples.LIGHTS_A, samples.LIGHTS_B}


def test_a_web_clip_newer_than_the_backup_stays(tmp_path):
    clip = samples.webclip("A" * 32, "New clip", "https://new.example.com/")
    now = samples.home_screen()
    now[1].insert(0, clip)
    device = _phone(now)

    result = _restore(device, tmp_path)

    assert result.status == "applied"
    assert [e.data["names"] for e in result.events if e.code == "restore_kept"] == [["New clip"]]
    assert item_id(device._state[-1][-1]) == "A" * 32


def test_a_web_clip_deleted_on_the_phone_does_not_fail_the_restore(tmp_path):
    now = _without(samples.home_screen(), samples.STATUS_CLIP)
    now[1].reverse()
    device = _phone(now)

    result = _restore(device, tmp_path)

    assert result.status == "applied"
    assert samples.STATUS_CLIP in _ids(device.writes[0])  # tried: the read may not show it
    assert [e.data["names"] for e in result.events if e.code == "restore_skipped"] == [["Status"]]


def test_a_layout_that_does_not_match_is_still_rolled_back(tmp_path):
    now = _without(samples.home_screen(), samples.STATUS_CLIP)
    now[1].reverse()
    device = _phone(now)
    device.ignore_writes = True

    assert _restore(device, tmp_path).status == "rolled-back"


def test_folders_and_pages_left_empty_go():
    gone = samples.app("com.example.gone", "Gone")
    backup = [[], [samples.app("com.apple.Maps", "Maps")], [samples.folder("Old", [gone])]]
    now = [[], [samples.app("com.apple.Maps", "Maps")]]

    fitted = fit_to_phone(backup, now, samples.installed_apps())

    assert fitted.skipped == ("Gone",)
    assert same_layout(fitted.state, now)


def test_a_stack_keeps_the_widgets_of_apps_that_are_left():
    def element(owner):
        return {"uniqueIdentifier": owner, "containerBundleIdentifier": owner}

    stack = samples.widget_stack(
        "S", "small", [element("com.example.gone"), element(LIGHTS)], selected="x"
    )

    fitted = fit_to_phone([[], [stack]], [[], []], samples.installed_apps())

    assert [e["uniqueIdentifier"] for e in fitted.state["iconLists"][0][0]["elements"]] == [LIGHTS]


def test_apples_widgets_are_kept_when_their_app_is_not_listed():
    batteries = samples.widget(
        "B", "small", container="com.apple.Batteries", extension="com.apple.B.w", kind="b"
    )

    fitted = fit_to_phone([[], [batteries]], [[], []], samples.installed_apps())

    assert fitted.skipped == ()
