"""Show every field the iPhone sends about its installed apps (read-only).

A one-off check: does Installation Proxy, asked for all attributes, say when an app
was last used, or how much space it takes? Nothing is written to the phone.

    uv run python tools/app_fields.py           # over USB
    uv run python tools/app_fields.py --wifi    # over Wi-Fi

It prints which fields exist, how many apps have each, and an example value for the
ones that look like a date, a time or a size. With --save FILE it also writes every
field of every app to FILE as JSON, which stays on this computer.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from ios_homescreen import api
from ios_homescreen.transport import Transport

HINTS = ("date", "time", "used", "usage", "launch", "last", "access", "disk", "size")


def interesting(key: str, value: Any) -> bool:
    return isinstance(value, dt.datetime) or any(hint in key.lower() for hint in HINTS)


def short(value: Any) -> str:
    if isinstance(value, bytes):
        return f"<{len(value)} bytes>"
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wifi", action="store_true", help="connect over Wi-Fi")
    parser.add_argument("--save", type=Path, help="also write every field to this JSON file")
    args = parser.parse_args()

    device = await api.connect(Transport(wifi=args.wifi))
    try:
        from pymobiledevice3.services.installation_proxy import InstallationProxyService

        service = InstallationProxyService(lockdown=device.lockdown)
        await service.connect()
        try:
            found = await service.lookup({"ApplicationType": "Any", "ShowPlaceholders": True})
        finally:
            await service.close()
    finally:
        await device.close()

    apps = {ident: dict(meta) for ident, meta in found.items()}
    users = {ident: meta for ident, meta in apps.items() if meta.get("ApplicationType") == "User"}
    counts = Counter(key for meta in apps.values() for key in meta)
    print(f"{len(apps)} apps ({len(users)} that you installed), {len(counts)} different fields.\n")

    print("Fields that may hold a date, a time or a size:")
    hits = 0
    for key in sorted(counts):
        example = next(
            (meta[key] for meta in (*users.values(), *apps.values()) if key in meta), None
        )
        if interesting(key, example):
            hits += 1
            print(f"  {key}  ({counts[key]} apps)  e.g. {short(example)}")
    if not hits:
        print("  none")

    print("\nAll fields:")
    print("  " + ", ".join(sorted(counts)))

    if args.save:
        args.save.write_text(json.dumps(apps, indent=2, default=str), encoding="utf-8")
        print(f"\nEvery field of every app is in {args.save}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
