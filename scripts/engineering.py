"""Lifecycle for the owned local engineering service; no global Docker cleanup."""

import argparse
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / ".runtime/engineering-service"
PYTHON = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def health():
    try:
        config = json.loads((DIRECTORY / "config.json").read_text(encoding="utf-8"))
        token = (DIRECTORY / "service.token").read_text(encoding="utf-8").strip()
        req = Request(
            f"http://127.0.0.1:{config.get('port', 8091)}/health",
            headers={"Authorization": "Bearer " + token},
        )
        with build_opener(ProxyHandler({})).open(req, timeout=2) as response:
            return json.load(response)
    except (OSError, ValueError):
        return None


def start():
    if not (DIRECTORY / "config.json").is_file():
        return False
    status = health()
    if status:
        if status.get("isolation_ready") is not True:
            raise RuntimeError("工程服务隔离尚未就绪，请检查 Docker 和执行日志")
        return True
    with (DIRECTORY / "gateway.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                str(PYTHON),
                "-X",
                "utf8",
                str(ROOT / "scripts/engineering_service.py"),
                "--managed-workbench-engineering-service",
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )
    (DIRECTORY / "process.json").write_text(
        json.dumps({"pid": process.pid, "project": str(ROOT)}), encoding="utf-8"
    )
    for _ in range(100):
        status = health()
        if status:
            if not status.get("isolation_ready"):
                raise RuntimeError("工程服务实际隔离探测未通过，未开放执行")
            return True
        if process.poll() is not None:
            break
        time.sleep(0.3)
    raise RuntimeError("工程执行服务未就绪，请检查 .runtime/engineering-service/gateway.log")


def stop():
    path = DIRECTORY / "process.json"
    if not path.exists():
        return
    record = json.loads(path.read_text(encoding="utf-8"))
    assert Path(record["project"]).resolve() == ROOT
    pid = int(record["pid"])
    try:
        config = json.loads((DIRECTORY / "config.json").read_text(encoding="utf-8"))
        token = (DIRECTORY / "service.token").read_text(encoding="utf-8").strip()
        request = Request(
            f"http://127.0.0.1:{config.get('port', 8091)}/control/stop",
            data=b"{}",
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
        )
        with build_opener(ProxyHandler({})).open(request, timeout=15) as response:
            json.load(response)
    except (OSError, ValueError):
        pass
    config = json.loads((DIRECTORY / "config.json").read_text(encoding="utf-8"))
    if config.get("launcher") == "wsl":
        if config.get("distribution") != "MAC-Engineering":
            raise RuntimeError("Linux 执行环境身份不匹配")
        subprocess.run(
            [
                "wsl.exe",
                "--distribution",
                "MAC-Engineering",
                "--user",
                "root",
                "--exec",
                "/usr/bin/python3",
                "/opt/mac-workbench/scripts/engineering_stop_linux.py",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    if os.name == "nt":
        query = f'(Get-CimInstance Win32_Process -Filter "ProcessId = {pid}").CommandLine'
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
        if not result.stdout.strip():
            path.unlink()
            return
        if (
            "--managed-workbench-engineering-service" not in result.stdout
            or "engineering_service.py" not in result.stdout
            or str(ROOT).casefold() not in result.stdout.casefold()
        ):
            raise RuntimeError("拒绝停止不属于本项目的进程")
        subprocess.run(
            ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=False,
        )
    else:
        import signal

        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status"])
    action = parser.parse_args().action
    if action == "status":
        print(json.dumps(health() or {"status": "offline"}, ensure_ascii=False))
    else:
        globals()[action]()


if __name__ == "__main__":
    main()
