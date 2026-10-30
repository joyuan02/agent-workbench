"""Real Windows API checks use only newly-created, short-lived sleep trees."""

import ctypes
import os
import subprocess
import sys
import time

import pytest

from workbench.attachments.process_limits import (
    ACTIVE_PROCESS_LIMIT,
    MEMORY_LIMIT_BYTES,
    UnconfiguredProcessLimits,
    WindowsProcessLimits,
    parser_spawn_options,
)
from workbench.errors import DomainError


def _running(api, pid):
    handle = api.OpenProcess(0x1000, False, pid)
    if not handle:
        assert ctypes.get_last_error() == 87  # The process no longer exists.
        return False
    try:
        code = ctypes.c_uint32()
        assert api.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259
    finally:
        api.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object native API")
def test_windows_job_limits_and_close_clean_the_real_venv_descendant_tree(tmp_path):
    limits = WindowsProcessLimits()
    process = None
    members = []
    try:
        marker = tmp_path / "descendant.pid"
        code = (
            "import subprocess,sys,time,pathlib; "
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
            "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); time.sleep(30)"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", code, str(marker)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **parser_spawn_options(),
        )
        limits.attach(process.pid)
        # The initial suspended launcher cannot run even its first Python line.
        assert not marker.exists()
        limits.resume(process.pid)
        for _ in range(100):
            if marker.is_file():
                break
            time.sleep(0.05)
        assert marker.is_file()
        descendant = int(marker.read_text())
        members = limits.process_ids()
        assert process.pid in members and descendant in members
        assert 2 <= len(members) <= ACTIVE_PROCESS_LIMIT
        description = limits.describe()
        assert description == {
            "backend": "windows-job-object",
            "native_memory_hard_limit": True,
            "memory_limit_bytes": MEMORY_LIMIT_BYTES,
            "active_process_limit": ACTIVE_PROCESS_LIMIT,
            "kill_on_close": True,
        }
        print({**description, "observed_tree_processes": len(members)})
    finally:
        limits.close()
        limits.close()  # Cleanup is safe after normal completion or cancellation.
        if process:
            process.wait(timeout=5)
    for _ in range(100):
        remaining = [pid for pid in members if _running(limits._api, pid)]
        if not remaining:
            break
        time.sleep(0.05)
    assert not remaining


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Object native API")
def test_finished_process_cannot_be_claimed_as_memory_limited():
    process = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=0x08000000,
    )
    process.wait(timeout=5)
    limits = WindowsProcessLimits()
    try:
        with pytest.raises(DomainError) as error:
            limits.attach(process.pid)
        assert error.value.code.startswith("attachment_process_limits_")
        with pytest.raises(DomainError, match="资源硬限未生效"):
            limits.describe()
    finally:
        limits.close()


def test_unconfigured_platform_does_not_claim_native_memory_enforcement():
    limits = UnconfiguredProcessLimits()
    limits.attach(1)
    limits.resume(1)
    assert limits.describe()["native_memory_hard_limit"] is False
    assert limits.describe()["memory_limit_bytes"] is None
    limits.close()
