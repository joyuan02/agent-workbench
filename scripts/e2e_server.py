"""Dedicated API/worker pair for browser tests; never writes the user's workspace database."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
runtime = ROOT / ".runtime"
runtime.mkdir(exist_ok=True)
data_root = Path(os.environ.get("WORKBENCH_E2E_DATA", runtime)).resolve()
if not data_root.is_relative_to(runtime.resolve()):
    raise RuntimeError("Test data must remain under .runtime")
data_root.mkdir(parents=True, exist_ok=True)
from e2e_network_guard import install  # noqa: E402

install(data_root)
os.environ["WORKBENCH_DATABASE_URL"] = f"sqlite:///{data_root / 'e2e.db'}"
os.environ["WORKBENCH_ARTIFACT_DIR"] = str(data_root / "e2e-artifacts")
os.environ["WORKBENCH_API_TOKEN"] = ""
os.environ["WORKBENCH_MODEL_API_KEY"] = ""
os.environ["WORKBENCH_MODEL_NAME"] = ""
os.environ["WORKBENCH_CREDENTIAL_KEY"] = ""
os.environ["WORKBENCH_CREDENTIAL_KEY_FILE"] = str(data_root / "e2e-channel.key")

from e2e_model import start_model  # noqa: E402

from workbench.config import Settings  # noqa: E402
from workbench.db import Database  # noqa: E402
from workbench.seed import seed_workspace  # noqa: E402

model_server = start_model()
database = Database(Settings().resolved_database_url())
database.migrate()
seed_workspace(database)
database.close()
flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
with (data_root / "e2e-worker.log").open("a", encoding="utf-8") as log:
    worker = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "e2e_worker.py")],
        cwd=ROOT,
        env=os.environ.copy(),
        stdout=log,
        stderr=log,
        creationflags=flags,
    )
    try:
        import uvicorn

        from workbench.main import app

        # Verify a staged build without replacing the live frontend/dist directory.
        frontend_override = os.environ.get("WORKBENCH_E2E_FRONTEND")
        if frontend_override:
            from fastapi.staticfiles import StaticFiles

            frontend = Path(frontend_override).resolve()
            if not frontend.is_relative_to(runtime.resolve()) or not frontend.is_dir():
                raise RuntimeError("Staged test frontend must exist under .runtime")
            app.router.routes[:] = [
                route for route in app.router.routes if getattr(route, "name", None) != "frontend"
            ]
            app.mount("/", StaticFiles(directory=frontend, html=True), name="frontend")
        uvicorn.run(app, host="127.0.0.1", port=8001, log_level="warning")
    finally:
        model_server.shutdown()
        model_server.server_close()
        if os.name == "nt":
            subprocess.run(
                ["taskkill.exe", "/PID", str(worker.pid), "/T", "/F"],
                capture_output=True,
                creationflags=flags,
                check=False,
            )
        else:
            worker.terminate()
        try:
            worker.wait(timeout=10)
        except subprocess.TimeoutExpired:
            worker.kill()
