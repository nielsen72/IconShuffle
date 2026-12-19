"""App Store genres for installed apps, from Apple's public iTunes Lookup API.

Off until the person turns it on in the editor. Only bundle ids of apps they installed
are sent (``com.apple.*`` and system apps never are), to ``itunes.apple.com`` with the
country of the store to ask; no account, no device id, nothing else. Each answer is kept
in ``appstore.json`` in the data directory, so an app is looked up once per country.

The API allows about 20 requests a minute, so ids go in batches with a pause between them.
"""

from __future__ import annotations

import asyncio
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

URL = "https://itunes.apple.com/lookup"
FILE = "appstore.json"
BATCH = 50
PAUSE = 3.2
TIMEOUT = 15.0
_COUNTRY = re.compile(r"^[a-z]{2}$")

Fetch = Callable[[str], Mapping[str, Any]]
Progress = Callable[[int, int], None]


def country_code(value: Any) -> str:
    """A two-letter store country such as ``dk``; ``us`` when ``value`` is not one."""
    text = str(value or "").strip().lower()
    return text if _COUNTRY.match(text) else "us"


def wanted(apps: Mapping[str, Any]) -> list[str]:
    """The ids worth asking about: apps a person installed, not Apple's."""
    return sorted(
        ident
        for ident, meta in apps.items()
        if isinstance(meta, Mapping)
        and meta.get("type") == "User"
        and not ident.startswith("com.apple.")
    )


def fetch_json(url: str) -> Mapping[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": "IconShuffle"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
        return json.loads(answer.read().decode("utf-8"))


def lookup(ids: Iterable[str], country: str, fetch: Fetch = fetch_json) -> dict[str, int]:
    """``{bundle id: primaryGenreId}`` for the ids the store knows; one request."""
    query = urllib.parse.urlencode(
        {"bundleId": ",".join(ids), "country": country_code(country), "entity": "software"}
    )
    found: dict[str, int] = {}
    for result in fetch(f"{URL}?{query}").get("results", []) or []:
        if not isinstance(result, Mapping):
            continue
        ident, genre = result.get("bundleId"), result.get("primaryGenreId")
        if isinstance(ident, str) and isinstance(genre, int):
            found[ident] = genre
    return found


class StoreCache:
    """``appstore.json``: whether lookups are on, and every answer so far.

    ``enabled`` is ``None`` until the person has been asked. A genre of ``None`` means
    the store did not know the app (a private or removed app), so it is not asked again.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        data: dict[str, Any] = {}
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            pass
        enabled = data.get("enabled")
        self.enabled: bool | None = enabled if isinstance(enabled, bool) else None
        self.country = country_code(data.get("country"))
        genres = data.get("genres")
        self.genres: dict[str, dict[str, int | None]] = {
            str(country): {
                str(ident): genre if isinstance(genre, int) else None
                for ident, genre in answers.items()
            }
            for country, answers in (genres.items() if isinstance(genres, dict) else [])
            if isinstance(answers, dict)
        }

    def known(self, ident: str) -> bool:
        return ident in self.genres.get(self.country, {})

    def genre(self, ident: str) -> int | None:
        return self.genres.get(self.country, {}).get(ident)

    def put(self, ident: str, genre: int | None) -> None:
        self.genres.setdefault(self.country, {})[ident] = genre

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"enabled": self.enabled, "country": self.country, "genres": self.genres}
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        temp.replace(self.path)


async def fill(
    cache: StoreCache,
    ids: Iterable[str],
    *,
    fetch: Fetch = fetch_json,
    progress: Progress = lambda done, total: None,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> None:
    """Look up the ids the cache does not know yet, saving after every request.

    A batch that finds nothing at all is asked again one id at a time, in case the store
    does not take several bundle ids in one request.
    """
    todo = [ident for ident in ids if not cache.known(ident)]
    total = len(todo)
    progress(0, total)
    done = 0
    first = True
    for start in range(0, total, BATCH):
        chunk = todo[start : start + BATCH]
        if not first:
            await sleep(PAUSE)
        first = False
        found = await asyncio.to_thread(lookup, chunk, cache.country, fetch)
        if not found and len(chunk) > 1:
            for number, ident in enumerate(chunk, 1):
                await sleep(PAUSE)
                found.update(await asyncio.to_thread(lookup, [ident], cache.country, fetch))
                progress(done + number, total)
        for ident in chunk:
            cache.put(ident, found.get(ident))
        cache.save()
        done += len(chunk)
        progress(done, total)
