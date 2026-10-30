"""Stop only the verified dedicated Linux service, not the distribution or VM."""

import json
import os
import signal
import time
from pathlib import Path


def main():
    path = Path("/var/lib/mac-engineering/sessions/gateway.pid")
    if not path.exists():
        return
    value = json.loads(path.read_text())
    pid = int(value["pid"])
    process = Path("/proc") / str(pid)
    expected = "/opt/mac-workbench/scripts/engineering_service_linux.py"
    if not process.exists():
        return
    argv = (process / "cmdline").read_bytes().split(b"\0")
    if (
        expected.encode() not in argv
        or b"--managed-workbench-engineering-service" not in argv
        or int(value["uid"]) == 0
        or process.stat().st_uid != int(value["uid"])
    ):
        raise RuntimeError("拒绝停止身份不匹配的 Linux 进程")
    os.kill(pid, signal.SIGTERM)
    for _ in range(60):
        if not process.exists() or (process / "stat").read_text().split()[2] == "Z":
            return
        time.sleep(0.25)
    if expected.encode() in (process / "cmdline").read_bytes().split(b"\0"):
        os.kill(pid, signal.SIGKILL)


if __name__ == "__main__":
    main()
