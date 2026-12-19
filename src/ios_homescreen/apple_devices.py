"""Start Apple Devices on Windows, so that Apple Mobile Device Service runs.

The Microsoft Store version of Apple Devices carries Apple Mobile Device Service inside its
package. Windows starts that service with the app and may stop it again when the app has
been closed for a while, so IconShuffle can lose the phone over USB until the app is opened.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import Any

PACKAGE = "AppleInc.AppleDevices"
# The app is started by its package's app id, which PowerShell reads from the manifest.
# Exit code 3: the package is not installed.
SCRIPT = (
    f"$p = Get-AppxPackage -Name {PACKAGE} | Select-Object -First 1; "
    "if (-not $p) { exit 3 }; "
    "$app = (Get-AppxPackageManifest $p).Package.Applications.Application | "
    "Select-Object -First 1; "
    "Start-Process ('shell:AppsFolder\\' + $p.PackageFamilyName + '!' + $app.Id)"
)
NOT_INSTALLED = 3
CREATE_NO_WINDOW = 0x08000000
TIMEOUT = 20.0


class AppleDevicesError(RuntimeError):
    """Apple Devices could not be started. ``code`` is ``not_windows``,
    ``apple_devices_missing`` or ``apple_devices_failed``."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def start(run: Callable[..., Any] = subprocess.run, platform: str = sys.platform) -> None:
    """Open Apple Devices. Returns once Windows has been asked to start it."""
    if platform != "win32":
        raise AppleDevicesError("Apple Devices only runs on Windows", code="not_windows")
    try:
        done = run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SCRIPT],
            capture_output=True,
            text=True,
            timeout=TIMEOUT,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AppleDevicesError(
            f"could not start Apple Devices: {exc}", code="apple_devices_failed"
        ) from exc
    if done.returncode == NOT_INSTALLED:
        raise AppleDevicesError("Apple Devices is not installed", code="apple_devices_missing")
    if done.returncode != 0:
        reason = (done.stderr or done.stdout or "").strip() or f"exit code {done.returncode}"
        raise AppleDevicesError(
            f"could not start Apple Devices: {reason}", code="apple_devices_failed"
        )
