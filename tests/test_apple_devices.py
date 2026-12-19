import subprocess
from types import SimpleNamespace

import pytest

from ios_homescreen import apple_devices
from ios_homescreen.apple_devices import AppleDevicesError, start


def runner(returncode=0, stderr="", raises=None):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if raises:
            raise raises
        return SimpleNamespace(returncode=returncode, stdout="", stderr=stderr)

    run.calls = calls
    return run


def test_start_asks_windows_to_open_the_apple_devices_package():
    run = runner()

    start(run, platform="win32")

    ((args, kwargs),) = run.calls
    assert args[0] == "powershell.exe"
    assert "Get-AppxPackage -Name AppleInc.AppleDevices" in args[-1]
    assert "shell:AppsFolder" in args[-1]
    # No console window flashes up over the desktop app.
    assert kwargs["creationflags"] == apple_devices.CREATE_NO_WINDOW


def test_start_says_when_apple_devices_is_not_installed():
    with pytest.raises(AppleDevicesError) as caught:
        start(runner(returncode=apple_devices.NOT_INSTALLED), platform="win32")
    assert caught.value.code == "apple_devices_missing"


@pytest.mark.parametrize(
    "run",
    [
        runner(returncode=1, stderr="Access is denied."),
        runner(raises=subprocess.TimeoutExpired("powershell.exe", 20)),
        runner(raises=FileNotFoundError("powershell.exe")),
    ],
)
def test_start_reports_any_other_failure(run):
    with pytest.raises(AppleDevicesError) as caught:
        start(run, platform="win32")
    assert caught.value.code == "apple_devices_failed"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_start_runs_nothing_outside_windows(platform):
    run = runner()
    with pytest.raises(AppleDevicesError) as caught:
        start(run, platform=platform)
    assert caught.value.code == "not_windows"
    assert run.calls == []
