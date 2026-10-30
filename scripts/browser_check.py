"""Run browser checks against isolated data and stop only the process tree we own."""

import os
import signal
import subprocess
import sys
import time
import urllib.request
from uuid import uuid4

from manage import FRONTEND, PYTHON, ROOT, execute, find_node, port_in_use


def main():
    if port_in_use(8001) or port_in_use(8002):
        raise RuntimeError("Browser test ports 8001/8002 are in use; stop the test server first")
    directory = (ROOT / ".runtime" / f"browser-{uuid4()}").resolve()
    if not directory.is_relative_to((ROOT / ".runtime").resolve()):
        raise RuntimeError("Invalid test data directory")
    directory.mkdir(parents=True)
    environment = {**os.environ, "WORKBENCH_E2E_DATA": str(directory), "PYTHONUTF8": "1"}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with (directory / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            [str(PYTHON), "-X", "utf8", str(ROOT / "scripts/e2e_server.py")],
            cwd=ROOT,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=flags,
            start_new_session=os.name != "nt",
        )
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError(f"Test server exited; inspect {directory / 'server.log'}")
                try:
                    with opener.open("http://127.0.0.1:8001/api/health", timeout=0.3):
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError("Test server did not become ready")
            execute(
                [
                    find_node(),
                    FRONTEND / "node_modules/@playwright/test/cli.js",
                    "test",
                    *sys.argv[1:],
                ],
                FRONTEND,
            )
        finally:
            if server.poll() is None:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/PID", str(server.pid), "/T", "/F"],
                        capture_output=True,
                        creationflags=flags,
                        check=False,
                    )
                else:
                    os.killpg(server.pid, signal.SIGTERM)
                server.wait(timeout=10)


if __name__ == "__main__":
    main()
