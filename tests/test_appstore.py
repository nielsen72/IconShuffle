"""App Store genres: what is sent, what is kept, and how the editor shows the types."""

from __future__ import annotations

import asyncio
import json
import urllib.parse

import pytest

from ios_homescreen import appstore
from ios_homescreen.appstore import StoreCache, country_code, fill, lookup, wanted
from ios_homescreen.categories import categorize, classify


class FakeStore:
    """The iTunes Lookup API: answers the bundle ids it knows, records every URL."""

    def __init__(self, genres: dict[str, int], *, one_at_a_time: bool = False) -> None:
        self.genres = genres
        self.one_at_a_time = one_at_a_time
        self.urls: list[str] = []

    def __call__(self, url: str) -> dict:
        self.urls.append(url)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        ids = query["bundleId"][0].split(",")
        if self.one_at_a_time and len(ids) > 1:
            return {"resultCount": 0, "results": []}
        results = [
            {"bundleId": ident, "primaryGenreId": self.genres[ident], "trackName": "x"}
            for ident in ids
            if ident in self.genres
        ]
        return {"resultCount": len(results), "results": results}

    def sent(self) -> list[dict[str, list[str]]]:
        return [urllib.parse.parse_qs(urllib.parse.urlsplit(url).query) for url in self.urls]


def run(coro):
    return asyncio.run(coro)


async def no_sleep(seconds: float) -> None:
    no_sleep.calls.append(seconds)


no_sleep.calls = []


@pytest.fixture(autouse=True)
def _reset_sleep():
    no_sleep.calls.clear()


def test_country_code_takes_two_letters_or_falls_back_to_us():
    assert country_code("DK") == "dk"
    assert country_code(" se ") == "se"
    assert country_code("dnk") == "us"
    assert country_code(None) == "us"
    assert country_code("d1") == "us"


def test_only_apps_the_person_installed_are_looked_up():
    apps = {
        "com.example.game": {"name": "Game", "type": "User"},
        "com.apple.mobilenotes": {"name": "Notes", "type": "System"},
        "com.apple.store.Jolly": {"name": "Apple Store", "type": "User"},
        "com.example.helper": {"name": "Helper", "type": "Hidden"},
        "broken": "not a mapping",
    }
    assert wanted(apps) == ["com.example.game"]


def test_lookup_sends_only_bundle_ids_and_the_country():
    store = FakeStore({"com.example.a": 6014})
    assert lookup(["com.example.a", "com.example.b"], "dk", store) == {"com.example.a": 6014}
    (url,) = store.urls
    assert url.startswith("https://itunes.apple.com/lookup?")
    assert store.sent() == [
        {"bundleId": ["com.example.a,com.example.b"], "country": ["dk"], "entity": ["software"]}
    ]


def test_lookup_ignores_odd_answers():
    def fetch(url):
        return {"results": [None, {"bundleId": 3}, {"bundleId": "a", "primaryGenreId": "x"}]}

    assert lookup(["a"], "dk", fetch) == {}


def test_the_cache_survives_a_restart_and_keeps_misses(tmp_path):
    path = tmp_path / "appstore.json"
    cache = StoreCache(path)
    assert cache.enabled is None
    cache.enabled = True
    cache.country = "dk"
    cache.put("com.example.a", 6014)
    cache.put("com.example.private", None)
    cache.save()

    again = StoreCache(path)
    assert again.enabled is True
    assert again.genre("com.example.a") == 6014
    assert again.known("com.example.private")
    assert again.genre("com.example.private") is None
    again.country = "se"
    assert not again.known("com.example.a")


def test_a_broken_cache_file_starts_over(tmp_path):
    path = tmp_path / "appstore.json"
    path.write_text("{not json", encoding="utf-8")
    cache = StoreCache(path)
    assert cache.enabled is None
    assert cache.genres == {}


def test_fill_asks_in_batches_with_a_pause_and_saves_each_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(appstore, "BATCH", 2)
    ids = [f"com.example.app{n}" for n in range(5)]
    store = FakeStore(dict.fromkeys(ids[:4], 6014))
    cache = StoreCache(tmp_path / "appstore.json")
    cache.put(ids[0], 6014)  # already known: not asked again
    steps = []

    run(fill(cache, ids, fetch=store, progress=lambda d, t: steps.append((d, t)), sleep=no_sleep))

    assert len(store.urls) == 2
    assert no_sleep.calls == [appstore.PAUSE]
    assert steps == [(0, 4), (2, 4), (4, 4)]
    saved = json.loads((tmp_path / "appstore.json").read_text())
    assert saved["genres"]["us"] == {
        **dict.fromkeys(ids[:4], 6014),
        ids[4]: None,
    }


def test_fill_asks_one_at_a_time_when_a_batch_finds_nothing(tmp_path):
    ids = ["com.example.a", "com.example.b"]
    store = FakeStore({"com.example.a": 6015}, one_at_a_time=True)
    cache = StoreCache(tmp_path / "appstore.json")

    run(fill(cache, ids, fetch=store, sleep=no_sleep))

    assert [q["bundleId"] for q in store.sent()] == [
        ["com.example.a,com.example.b"],
        ["com.example.a"],
        ["com.example.b"],
    ]
    assert cache.genre("com.example.a") == 6015
    assert cache.known("com.example.b")
    assert cache.genre("com.example.b") is None


def test_the_store_genre_decides_unless_the_app_is_known_by_hand():
    assert classify("com.example.x", {"name": "Zqx", "store_genre": 6014}) == ("games", "appstore")
    assert classify("com.example.x", {"name": "Zqx"}) == (None, None)
    # Apple's apps and well-known names are checked by hand and win.
    assert classify("com.apple.calculator", {"name": "Calc", "store_genre": 6014})[1] == "guess"
    # Lifestyle says too little; the guess from the name is kept.
    assert classify("com.example.x", {"name": "Zqx", "store_genre": 6012}) == (None, None)
    assert categorize("com.example.x", {"name": "Zqx", "store_genre": 6015}) == "finance"


def test_every_store_genre_maps_to_a_known_type():
    from ios_homescreen.categories import _STORE_GENRES, CATEGORIES

    assert set(_STORE_GENRES.values()) <= set(CATEGORIES)
