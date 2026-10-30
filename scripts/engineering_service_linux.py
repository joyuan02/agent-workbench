"""Dedicated WSL service: prepare its delegated cgroup, then drop root forever."""

import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))


def main():
    import uvicorn

    from workbench.sandbox_gateway.main import GatewaySettings, create_gateway

    config_path = Path("/var/lib/mac-engineering/service-config.json")
    values = json.loads(config_path.read_text())
    root = Path(values["root"]).resolve()
    group = Path(values["cgroup_root"]).resolve()
    if (
        root != Path("/var/lib/mac-engineering/sessions")
        or group.parent != Path("/sys/fs/cgroup")
        or not group.name.startswith("mac-engineering-")
    ):
        raise RuntimeError("独立服务目录或委派范围无效")
    if os.geteuid() == 0:
        try:
            account = pwd.getpwnam("mac-engineer")
        except KeyError:
            candidate = 10002
            while candidate < 10030:
                try:
                    pwd.getpwuid(candidate)
                    candidate += 1
                except KeyError:
                    break
            if candidate >= 10030:
                raise RuntimeError("没有可用的专用普通用户编号") from None
            subprocess.run(
                [
                    "/usr/sbin/useradd",
                    "--uid",
                    str(candidate),
                    "--no-create-home",
                    "--home-dir",
                    "/nonexistent",
                    "--shell",
                    "/usr/sbin/nologin",
                    "mac-engineer",
                ],
                check=True,
            )
            account = pwd.getpwnam("mac-engineer")
        uid, gid = account.pw_uid, account.pw_gid
        parent = group.parent
        available = set((parent / "cgroup.controllers").read_text().split())
        if not {"cpu", "memory", "pids"}.issubset(available):
            raise RuntimeError("Linux 内核未提供所需资源控制器")
        (parent / "cgroup.subtree_control").write_text("+cpu +memory +pids")
        group.mkdir(exist_ok=True)
        (group / "cgroup.subtree_control").write_text("+cpu +memory +pids")
        for path in [
            group,
            group / "cgroup.procs",
            group / "cgroup.subtree_control",
            group / "cgroup.threads",
        ]:
            if path.exists():
                os.chown(path, uid, gid)
        service_group = group / "service"
        service_group.mkdir(exist_ok=True)
        (service_group / "cgroup.procs").write_text(str(os.getpid()))
        root.mkdir(parents=True, exist_ok=True)
        os.chown(root, uid, gid)
        root.chmod(0o700)
        os.setgroups([])
        os.setgid(gid)
        os.setuid(uid)
    os.umask(0o077)
    if os.geteuid() == 0:
        raise RuntimeError("拒绝以 root 运行工程服务")
    (root / "gateway.pid").write_text(
        json.dumps(
            {"pid": os.getpid(), "source": str(Path(__file__).resolve()), "uid": os.geteuid()}
        )
    )
    config = GatewaySettings(**values)
    uvicorn.run(create_gateway(config), host=config.host, port=config.port, workers=1)


if __name__ == "__main__":
    main()
