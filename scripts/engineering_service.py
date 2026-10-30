"""Managed independent execution service; never loads the platform .env."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main():
    import os
    import subprocess

    import uvicorn

    from workbench.sandbox_gateway.main import GatewaySettings, create_gateway

    path = ROOT / ".runtime/engineering-service/config.json"
    values = json.loads(path.read_text(encoding="utf-8"))
    if values.get("launcher") == "wsl":
        if values.get("distribution") != "MAC-Engineering":
            raise RuntimeError("独立 Linux 环境身份不匹配")
        result = subprocess.run(
            [
                "wsl.exe",
                "--distribution",
                values["distribution"],
                "--user",
                "root",
                "--exec",
                "/opt/mac-service-venv/bin/python",
                "-u",
                "/opt/mac-workbench/scripts/engineering_service_linux.py",
                "--managed-workbench-engineering-service",
            ],
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
        raise SystemExit(result.returncode)
    token_path = ROOT / ".runtime/engineering-service/service.token"
    values["token"] = token_path.read_text(encoding="utf-8").strip()
    config = GatewaySettings(**values)
    uvicorn.run(create_gateway(config), host=config.host, port=config.port, workers=1)


if __name__ == "__main__":
    main()
