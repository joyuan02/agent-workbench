"""Local development lifecycle. Uses explicit executables; never builds shell commands."""

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ROOT / ".runtime"
PID_FILE = RUNTIME / "processes.json"
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
FRONTEND = ROOT / "frontend"
sys.path.insert(0, str(ROOT / "backend"))


def execute(arguments, cwd=ROOT):
    environment = os.environ.copy()
    environment["PYTHONUTF8"] = "1"
    node = find_node(required=False)
    if node:
        environment["PATH"] = str(Path(node).parent) + os.pathsep + environment.get("PATH", "")
    subprocess.run([str(value) for value in arguments], cwd=cwd, env=environment, check=True)


def find_node(required=True):
    candidate = shutil.which("node")
    if not candidate and os.name == "nt":
        path = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "nodejs/node.exe"
        candidate = str(path) if path.is_file() else None
    if required and not candidate:
        raise RuntimeError("Node.js 22.12+ is required to build or change the interface.")
    return candidate


def npm_command():
    node = find_node()
    local_cli = Path(node).parent / "node_modules/npm/bin/npm-cli.js"
    if local_cli.is_file():
        return [node, str(local_cli)]
    npm = shutil.which("npm")
    if npm and Path(npm).suffix != ".cmd":
        return [node, str(Path(npm).resolve())]
    raise RuntimeError("Cannot locate npm. Install a standard Node.js distribution.")


def build_frontend():
    node = find_node()
    execute([node, FRONTEND / "node_modules/typescript/bin/tsc", "-b"], FRONTEND)
    execute([node, FRONTEND / "node_modules/vite/bin/vite.js", "build"], FRONTEND)


def setup():
    if not PYTHON.exists():
        execute([sys.executable, "-m", "venv", ROOT / ".venv"])
    execute([PYTHON, "-m", "pip", "install", "-r", ROOT / "requirements.lock"])
    if find_node(required=False):
        execute([*npm_command(), "ci"], FRONTEND)
        build_frontend()
    elif not (FRONTEND / "dist/index.html").is_file():
        raise RuntimeError("No built interface found. Install Node.js and run setup again.")
    print("Setup complete. Run this script with start.")


def health():
    try:
        from workbench.config import Settings

        token = Settings().api_token.get_secret_value()
        request = urllib.request.Request("http://127.0.0.1:8000/api/health")
        if token:
            request.add_header("Authorization", f"Bearer {token}")
        # Local health checks must never be sent through an environment proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=1) as response:
            return json.load(response)
    except (OSError, ValueError, ImportError, urllib.error.HTTPError):
        return None


def port_in_use(port):
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def start():
    if not PYTHON.exists():
        raise RuntimeError("Run setup first.")
    if port_in_use(8000):
        current = health()
        from workbench.runtime.protocol import EXECUTION_PROTOCOL

        if (
            current
            and current.get("execution_protocol") == EXECUTION_PROTOCOL
            and current.get("active_workers", 0) > 0
            and not current.get("incompatible_workers")
        ):
            print("A workbench is already serving http://127.0.0.1:8000")
            return
        if current:
            raise RuntimeError(
                "Workbench needs a coordinated restart: run stop, then start, to load the current API/Worker."
            )
        raise RuntimeError("Port 8000 is occupied by another service.")
    if not (FRONTEND / "dist/index.html").is_file():
        build_frontend()
    RUNTIME.mkdir(exist_ok=True)
    # Finish migrations once before starting independent long-lived processes.
    execute([PYTHON, ROOT / "scripts/initialize.py"])
    if (RUNTIME / "engineering-service/config.json").is_file():
        try:
            execute([PYTHON, ROOT / "scripts/engineering.py", "start"])
        except (RuntimeError, subprocess.CalledProcessError):
            print("工程环境尚未就绪；平台继续启动，请在运行时检查执行环境。")
    processes = {}
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    for name, arguments in {
        "api": [
            "-m",
            "uvicorn",
            "workbench.main:app",
            "--app-dir",
            str(ROOT / "backend"),
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ],
        "worker": [str(ROOT / "scripts/worker.py"), "--managed-workbench-service"],
    }.items():
        with (RUNTIME / f"{name}.log").open("a", encoding="utf-8") as log:
            process = subprocess.Popen(
                [str(PYTHON), "-X", "utf8", *arguments],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=flags,
                start_new_session=os.name != "nt",
            )
        processes[name] = process.pid
    PID_FILE.write_text(json.dumps({**processes, "project": str(ROOT)}, indent=2), encoding="utf-8")
    for _ in range(40):
        current = health()
        from workbench.runtime.protocol import EXECUTION_PROTOCOL

        if (
            current
            and current.get("execution_protocol") == EXECUTION_PROTOCOL
            and current.get("active_workers", 0) > 0
            and not current.get("incompatible_workers")
        ):
            print("Workbench: http://127.0.0.1:8000")
            print(f"Processes: API {processes['api']}, Worker {processes['worker']}")
            print("Logs: .runtime/api.log and .runtime/worker.log")
            return
        time.sleep(0.25)
    raise RuntimeError("API did not become ready; inspect .runtime/api.log")


def owned_command(pid, role):
    if os.name == "nt":
        command = f'[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); (Get-CimInstance Win32_Process -Filter "ProcessId = {int(pid)}").CommandLine'
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        value = result.stdout
    else:
        result = subprocess.run(
            ["ps", "-p", str(int(pid)), "-o", "command="], capture_output=True, text=True
        )
        value = result.stdout
    normalized = value.replace("\\", "/").lower()
    root = str(ROOT).replace("\\", "/").lower()
    marker = "workbench.main:app" if role == "api" else "scripts/worker.py"
    return root in normalized and marker in normalized


def discover_services():
    if os.name != "nt":
        return []
    # Only Python services carrying this exact project path and role markers.
    root = str(ROOT).replace("\\", "/").lower().replace("'", "''")
    query = (
        "[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false); "
        f"$project='{root}'; "
        "@(Get-CimInstance Win32_Process | Where-Object { "
        "$_.Name -in @('python.exe','pythonw.exe') -and $_.CommandLine -and "
        "$_.CommandLine.Replace('\\','/').ToLowerInvariant().Contains($project) -and "
        "($_.CommandLine.Replace('\\','/') -match 'workbench[.]main:app|scripts/worker[.]py') "
        "} | ForEach-Object { @{pid=$_.ProcessId; parent=$_.ParentProcessId; "
        "role=$(if($_.CommandLine -match 'workbench[.]main:app'){'api'}else{'worker'}); "
        "managed=$_.CommandLine.Contains('--managed-workbench-service'); "
        "port8000=($_.CommandLine -match '--port[ =]+8000(?:\\s|$)')} }) "
        "| ConvertTo-Json -Compress"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=True,
    )
    data = json.loads(result.stdout or "[]")
    if not isinstance(data, list):
        data = [data]
    record = json.loads(PID_FILE.read_text(encoding="utf-8")) if PID_FILE.exists() else {}
    if record and Path(record.get("project", "")).resolve() != ROOT:
        raise RuntimeError("Process record belongs to another workspace.")
    owned = {int(record[key]) for key in ("api", "worker") if record.get(key)}
    owned.update(
        int(item["pid"])
        for item in data
        if item.get("managed") or (item["role"] == "api" and item.get("port8000"))
    )
    while True:
        descendants = {int(item["pid"]) for item in data if int(item["parent"]) in owned}
        if descendants.issubset(owned):
            break
        owned.update(descendants)
    return [item for item in data if int(item["pid"]) in owned]


def stop():
    record = (
        json.loads(PID_FILE.read_text(encoding="utf-8"))
        if PID_FILE.exists()
        else {"project": str(ROOT)}
    )
    if Path(record["project"]).resolve() != ROOT:
        raise RuntimeError("Process record belongs to another workspace.")
    discovered = discover_services()
    ids = {int(item["pid"]) for item in discovered}
    services = [item for item in discovered if int(item["parent"]) not in ids]
    for role in ("worker", "api"):
        pid = record.get(role)
        if pid and int(pid) not in ids and owned_command(pid, role):
            services.append({"pid": int(pid), "role": role})
    for role in ("worker", "api"):
        for item in (value for value in services if value["role"] == role):
            pid = item["pid"]
            if not owned_command(pid, role):
                continue
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=15,
                        check=True,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                    )
                else:
                    os.killpg(int(pid), signal.SIGTERM)
                print(f"Stopped {role} process tree ({pid})")
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        remaining = discover_services()
        if not remaining and not port_in_use(8000):
            break
        time.sleep(0.25)
    else:
        raise RuntimeError(
            "Service process or port 8000 remains; process record retained. No other service was stopped."
        )
    PID_FILE.unlink(missing_ok=True)
    if (RUNTIME / "engineering-service/config.json").is_file():
        execute([PYTHON, ROOT / "scripts/engineering.py", "stop"])
    print("Verified service trees stopped and port 8000 free.")


def check():
    execute([PYTHON, "-m", "ruff", "check", "backend", "scripts"])
    execute([PYTHON, "-m", "ruff", "format", "--check", "backend", "scripts"])
    execute([PYTHON, "-m", "pytest", "-q"])
    build_frontend()


def main():
    parser = argparse.ArgumentParser(description="Agent Workbench local tools")
    parser.add_argument("command", choices=("setup", "start", "stop", "status", "check", "build"))
    args = parser.parse_args()
    actions = {
        "setup": setup,
        "start": start,
        "stop": stop,
        "check": check,
        "build": build_frontend,
        "status": lambda: print(json.dumps(health() or {"status": "offline"}, indent=2)),
    }
    try:
        actions[args.command]()
    except (RuntimeError, subprocess.CalledProcessError, OSError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
