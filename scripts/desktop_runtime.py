"""Run the desktop API and worker under one parent-owned loopback listener."""

import argparse
import asyncio
import json
import logging
import os
import re
import socket
import sys
from pathlib import Path
from threading import Thread

import uvicorn
from sqlalchemy.engine import URL

ROOT = Path(__file__).resolve().parents[1]
LOOPBACK = "127.0.0.1"
ATTACHMENT_FILE = "attachment-settings.json"
ATTACHMENT_OPTIONS = {
    "attachment_parser_python",
    "attachment_model_dir",
    "attachment_docker_cli",
    "attachment_doc_image",
    "attachment_office_image",
}
ATTACHMENT_PATHS = {"attachment_parser_python", "attachment_model_dir", "attachment_docker_cli"}


def read_attachment_settings(profile: Path) -> dict[str, str]:
    from workbench.config import ATTACHMENT_IMAGE_DIGEST_PATTERN

    path = profile / ATTACHMENT_FILE
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"{ATTACHMENT_FILE} must be a regular local file")
    if not path.exists():
        return {}
    if not path.is_file():
        raise ValueError(f"{ATTACHMENT_FILE} must be a regular local file")
    with path.open("rb") as stream:
        encoded = stream.read(16 * 1024 + 1)
    if len(encoded) > 16 * 1024:
        raise ValueError(f"{ATTACHMENT_FILE} exceeds 16 KiB")
    try:
        values = json.loads(encoded.decode("utf-8-sig"))
    except (UnicodeError, ValueError) as exc:
        raise ValueError(f"{ATTACHMENT_FILE} must be a UTF-8 JSON object") from exc
    if not isinstance(values, dict) or values.keys() - ATTACHMENT_OPTIONS:
        raise ValueError(f"{ATTACHMENT_FILE} contains unsupported settings")
    for name, value in values.items():
        if not isinstance(value, str) or not value.strip() or len(value) > 4096:
            raise ValueError(f"{ATTACHMENT_FILE}: {name} must be a non-empty string")
        if name not in ATTACHMENT_PATHS:
            if not re.fullmatch(ATTACHMENT_IMAGE_DIGEST_PATTERN, value):
                raise ValueError(f"{ATTACHMENT_FILE}: {name} requires a pinned SHA-256 digest")
        else:
            candidate = Path(value)
            if not candidate.is_absolute() or candidate.anchor.startswith("\\\\"):
                raise ValueError(f"{ATTACHMENT_FILE}: {name} requires an absolute local path")
            candidate = candidate.resolve()
            if candidate.anchor.startswith("\\\\"):
                raise ValueError(f"{ATTACHMENT_FILE}: {name} requires an absolute local path")
            if name == "attachment_model_dir":
                valid = candidate.is_dir()
            else:
                valid = candidate.is_file() and (
                    os.name != "nt" or candidate.suffix.lower() == ".exe"
                )
            if not valid:
                raise ValueError(
                    f"{ATTACHMENT_FILE}: {name} does not resolve to the required file or directory"
                )
            values[name] = str(candidate)
    return {f"WORKBENCH_{name.upper()}": value for name, value in values.items()}


def configure_profile(profile: Path, port: int, api_token: str, bridge_token: str) -> None:
    for name in tuple(os.environ):
        if name.upper().startswith("WORKBENCH_"):
            del os.environ[name]
    os.environ.update(
        WORKBENCH_DESKTOP_PORT=str(port),
        WORKBENCH_API_TOKEN=api_token,
        WORKBENCH_DESKTOP_BRIDGE_TOKEN=bridge_token,
        WORKBENCH_DATABASE_URL=URL.create(
            "sqlite", database=str(profile / "workbench.db")
        ).render_as_string(hide_password=False),
        WORKBENCH_ARTIFACT_DIR=str(profile / "artifacts"),
        WORKBENCH_CREDENTIAL_KEY_FILE=str(profile / "secrets" / "channel.key"),
    )


def watch_parent(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
    # A daemon thread is required for redirected Windows stdin. Waiting for it as
    # an executor task could prevent a failed API startup from exiting.
    try:
        for line in sys.stdin:
            if line.strip() == "shutdown":
                break
    except (OSError, ValueError):
        pass
    try:
        loop.call_soon_threadsafe(stop.set)
    except RuntimeError:
        pass  # The runtime itself may already have shut down.


async def run(listener: socket.socket) -> None:
    from workbench.main import app
    from workbench.runtime.models import WorkerHeartbeat
    from workbench.worker import Worker

    # The Settings instance now owns these tokens. Keep them out of any
    # subprocess environment inherited during the running desktop session.
    os.environ.pop("WORKBENCH_API_TOKEN", None)
    os.environ.pop("WORKBENCH_DESKTOP_BRIDGE_TOKEN", None)
    os.environ.pop("WORKBENCH_MODEL_API_KEY", None)

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=LOOPBACK,
            port=listener.getsockname()[1],
            http="h11",
            ws="none",
            lifespan="on",
            log_config=None,
            access_log=False,
            proxy_headers=False,
            timeout_graceful_shutdown=5,
        )
    )
    stop = asyncio.Event()
    Thread(target=watch_parent, args=(asyncio.get_running_loop(), stop), daemon=True).start()
    api_task = asyncio.create_task(server.serve(sockets=[listener]))
    stop_task = asyncio.create_task(stop.wait())
    try:
        while not server.started and not api_task.done():
            await asyncio.wait({api_task}, timeout=0.05)
        if api_task.done():
            await api_task
            raise RuntimeError("Desktop API stopped during startup")
        if stop.is_set():
            return

        database, settings = app.state.database, app.state.settings
        ready = asyncio.Event()
        worker = Worker(database, settings)
        worker_task = asyncio.create_task(worker.run_forever(ready=ready))
        ready_task = asyncio.create_task(ready.wait())
        try:
            await asyncio.wait(
                {api_task, worker_task, stop_task, ready_task},
                return_when=asyncio.FIRST_COMPLETED,
            )
            if ready.is_set() and not any(
                task.done() for task in (api_task, worker_task, stop_task)
            ):
                print(json.dumps({"event": "ready", "port": server.config.port}), flush=True)
                await asyncio.wait(
                    {api_task, worker_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
                )
            if worker_task.done():
                await worker_task
                raise RuntimeError("Desktop worker stopped unexpectedly")
            if api_task.done():
                await api_task
        finally:
            worker_task.cancel()
            ready_task.cancel()
            await asyncio.gather(worker_task, ready_task, return_exceptions=True)
            with database.transaction() as session:
                heartbeat = session.get(WorkerHeartbeat, worker.owner)
                if heartbeat is not None:
                    session.delete(heartbeat)
    finally:
        stop_task.cancel()
        server.should_exit = True
        await asyncio.gather(stop_task, api_task, return_exceptions=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", "--profile", dest="data_dir", type=Path, required=True)
    parser.add_argument("--import-from", type=Path)
    arguments = parser.parse_args()
    api_token = os.environ.get("WORKBENCH_DESKTOP_TOKEN", "")
    bridge_token = os.environ.get("WORKBENCH_DESKTOP_BRIDGE_TOKEN", "")
    if len(api_token) < 32 or len(bridge_token) < 32 or api_token == bridge_token:
        parser.error("Distinct desktop session and bridge credentials are required")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "backend"))
    from workbench.desktop_import import import_profile, read_configured_model

    profile = arguments.data_dir.resolve()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind((LOOPBACK, 0))
        listener.listen(socket.SOMAXCONN)
        configure_profile(profile, listener.getsockname()[1], api_token, bridge_token)
        if arguments.import_from is not None:
            import_profile(arguments.import_from.resolve(), profile)
        profile.mkdir(parents=True, exist_ok=True)
        os.environ.update(read_attachment_settings(profile))
        os.environ.update(read_configured_model(profile))
        asyncio.run(run(listener))


if __name__ == "__main__":
    main()
