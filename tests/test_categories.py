"""Suggested folders: what an app is for, which apps are touched, and the new layout."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ios_homescreen.categories import (
    CATEGORIES,
    categorize,
    group_into_folders,
    suggest_folders,
)

STATIC = Path(__file__).resolve().parents[1] / "src" / "ios_homescreen" / "ui" / "static"


def app(ident: str, name: str | None = None) -> dict:
    return {"type": "app", "id": ident, "name": name or ident, "cells": 1}


def folder(ident: str, name: str, *pages) -> dict:
    return {"type": "folder", "id": ident, "name": name, "cells": 1, "pages": list(pages)}


def view(*pages, dock=()) -> dict:
    return {"dock": list(dock), "pages": [{"items": list(page)} for page in pages]}


def ids(items) -> list[str]:
    return [item["id"] for item in items]


@pytest.mark.parametrize(
    ("ident", "name", "declared", "expected"),
    [
        ("com.apple.calculator", "Lommeregner", None, "utilities"),
        ("com.apple.camera", "Kamera", "public.app-category.photography", None),
        ("dk.x", "MobilePay", None, "finance"),
        ("dk.x", "e-Boks", None, "official"),
        ("dk.x", "McDonald’s", None, "food"),  # noqa: RUF001
        ("dk.x", "DR", None, "news"),
        ("dk.x", "Dr Driving", None, None),
        ("x", "Duolingo Sprog", None, "education"),
        ("x", "Spotify", "public.app-category.games", "entertainment"),
        ("x", "Qwerty", "public.app-category.puzzle-games", "games"),
        ("x", "Qwerty", "public.app-category.lifestyle", None),
        ("x", "Vestjysk Bank", None, "finance"),
        ("x", "Landbobanken Privatbank", None, "finance"),
        ("x", "Qwerty", None, None),
    ],
)
def test_categorize(ident, name, declared, expected):
    meta = {"name": name} | ({"category": declared} if declared else {})
    assert categorize(ident, meta) == expected


def test_only_loose_apps_are_suggested():
    layout = view(
        [
            app("a", "Netflix"),
            {"type": "widget", "id": "w", "name": "Spotify"},
            {"type": "webclip", "id": "c", "name": "YouTube"},
            folder("f", "Ting", [app("b", "Spotify")]),
        ],
        [app("d", "Viaplay")],
        dock=[app("e", "YouTube")],
    )

    found = suggest_folders(layout, {})

    assert [(x["id"], x["category"]) for x in found] == [
        ("a", "entertainment"),
        ("d", "entertainment"),
    ]


def test_a_single_app_gets_no_folder_unless_one_is_there():
    page = [app("a", "Netflix"), app("b", "Wolt")]
    names = {"entertainment": "Underholdning", "food": "Mad"}

    alone = suggest_folders(view(page), {}, names=names)
    joined = suggest_folders(view([*page, folder("f", "mad ", [app("c")])]), {}, names=names)

    assert [x["category"] for x in alone] == [None, None]
    assert [x["category"] for x in joined] == [None, "food"]


def test_the_first_page_can_be_left_alone():
    layout = view([app("a", "Netflix")], [app("b", "Viaplay"), app("c", "Spotify")])
    assert [x["id"] for x in suggest_folders(layout, {}, keep_first_page=True)] == ["b", "c"]


def test_grouping_puts_the_folder_where_its_first_app_was_and_loses_nothing():
    layout = view([app("a"), app("b"), app("c")], [app("d"), app("e")], dock=[app("z")])

    result = group_into_folders(layout, [{"name": " Spil ", "apps": ["b", "d", "z", "nope"]}])

    first, second = (page["items"] for page in result["pages"])
    assert [x["type"] for x in first] == ["app", "folder", "app"]
    assert first[1]["name"] == "Spil"
    assert [ids(page) for page in first[1]["pages"]] == [["b", "d"]]
    assert ids(second) == ["e"]
    assert result["dock"] == layout["dock"]


def test_grouping_uses_the_folder_that_is_there_and_flows_onto_new_folder_pages():
    inside = [app(f"old{i}") for i in range(8)]
    page = [folder("f", "Spil", inside), *(app(f"new{i}") for i in range(12))]
    layout = view(page)
    before = json.dumps(layout)

    result = group_into_folders(layout, [{"name": "spil", "apps": [f"new{i}" for i in range(12)]}])

    [only] = result["pages"][0]["items"]
    assert (only["id"], only["name"]) == ("f", "Spil")
    assert [len(p) for p in only["pages"]] == [9, 9, 2]
    assert ids(x for p in only["pages"] for x in p) == ids([*inside, *page[1:]])
    assert json.dumps(layout) == before


def test_pages_left_empty_go_and_two_groups_with_one_name_share_a_folder():
    layout = view([app("a")], [app("b")])
    groups = [{"name": "X", "apps": ["a"]}, {"name": "x", "apps": ["b"]}, {"name": " ", "apps": []}]

    result = group_into_folders(layout, groups)

    [page] = result["pages"]
    assert [ids(p) for p in page["items"][0]["pages"]] == [["a", "b"]]


def test_the_editor_and_its_texts_know_the_same_categories():
    script = (STATIC / "js" / "folders.js").read_text(encoding="utf-8")
    listed = re.search(r"CATEGORIES = \[(.*?)\]", script, re.S).group(1)
    assert tuple(re.findall(r'"(\w+)"', listed)) == CATEGORIES
    english = json.loads((STATIC / "i18n" / "en.json").read_text(encoding="utf-8"))
    assert {k for k in english if k.startswith("category.")} == {
        f"category.{c}" for c in CATEGORIES
    }
