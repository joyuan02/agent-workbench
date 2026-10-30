"""Start isolated API/Worker/model and Playwright in the same network environment."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]


def main():
    runtime = ROOT / ".runtime" / f"browser-{time.time_ns()}"
    runtime.mkdir(parents=True)
    environment = {**os.environ, "WORKBENCH_E2E_DATA": str(runtime)}
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise RuntimeError("npm is required for browser tests")
    subprocess.run(
        [sys.executable, "-c", "import workbench.worker"],
        cwd=ROOT,
        env={**environment, "PYTHONPATH": str(ROOT / "backend")},
        check=True,
    )
    with (runtime / "server.log").open("w") as log:
        server = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "e2e_server.py")],
            cwd=ROOT,
            env=environment,
            stdout=log,
            stderr=log,
        )
        try:
            opener = build_opener(ProxyHandler({}))
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(f"Test server exited; inspect {runtime / 'server.log'}")
                try:
                    with opener.open("http://127.0.0.1:8001/api/health", timeout=1) as response:
                        import json

                        if (
                            response.status == 200
                            and json.load(response).get("active_workers", 0) > 0
                        ):
                            break
                except OSError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("Test server did not become ready")
            completed = subprocess.run(
                [npm, "run", "test:e2e", "--", *sys.argv[1:]],
                cwd=ROOT / "frontend",
                env=environment,
                check=False,
            )
            return completed.returncode
        finally:
            server.terminate()
            try:
                server.wait(timeout=20)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    raise SystemExit(main())
