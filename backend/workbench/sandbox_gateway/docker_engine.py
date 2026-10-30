"""Local Docker Linux boundary, independent of the document conversion service.

Only pinned locally installed images, read-only explicit input mounts and bounded
tmpfs are used. No daemon socket, platform directory or personal home is exposed.
"""

import asyncio
import hashlib
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from workbench.attachments.docker_support import local_daemon, resolve_docker_cli
from workbench.common import fingerprint
from workbench.errors import DomainError

from .engine import SandboxEngine


class DockerSandboxEngine(SandboxEngine):
    def __init__(self, root, image, cli=None, profiles=None, memory_mb=2048, pids=128):
        super().__init__(root, profiles=profiles, memory_mb=memory_mb, pids=pids)
        self.image = image
        self.cli = resolve_docker_cli(cli)
        self.isolation = "docker-linux"
        self.protected_inputs = True
        self.containers = {}
        self.environments = {}
        self.config_dir = self.root / "docker-client"
        self.config_dir.mkdir(exist_ok=True)
        self.limits = SimpleNamespace(memory_mb=memory_mb, pids=pids)
        self.profile_hash = fingerprint(
            {
                "profiles": self.profiles,
                "image": image,
                "runner_sha256": hashlib.sha256(
                    Path(__file__).with_name("runner.py").read_bytes()
                ).hexdigest(),
            }
        )

    def prefix(self):
        if not self.cli or not re.fullmatch(
            r"(?:[a-zA-Z0-9._:/-]+@)?sha256:[0-9a-f]{64}", self.image
        ):
            raise DomainError(
                "sandbox_image", "工程执行需要本机 Docker 及固定 SHA256 镜像；未回退宿主命令", 503
            )
        return [self.cli, "--config", str(self.config_dir), "--host", local_daemon()]

    def argv(self, workspace, command, *, network=False, environment=None):
        workspace = Path(workspace).resolve()
        if not workspace.is_relative_to(self.root) or "," in str(workspace):
            raise DomainError("sandbox_mount", "输入挂载必须在执行服务专用目录内且不含逗号")
        runner = Path(__file__).with_name("runner.py").resolve()
        if "," in str(runner):
            raise DomainError("sandbox_mount", "监督器路径不支持逗号")
        name = "mac-engineering-" + uuid4().hex
        self.environments[name] = dict(environment or {})
        args = [
            *self.prefix(),
            "run",
            "--rm",
            "--pull",
            "never",
            "--log-driver",
            "none",
            "--name",
            name,
            "--network",
            "bridge" if network else "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            "10001:10001",
            "--pids-limit",
            str(self.limits.pids),
            "--memory",
            f"{self.limits.memory_mb}m",
            "--memory-swap",
            f"{self.limits.memory_mb}m",
            "--cpus",
            "1",
            "--ulimit",
            "fsize=67108864:67108864",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m,mode=1777",
            "--tmpfs",
            "/workspace:rw,nosuid,size=64m,mode=1777",
            "--mount",
            f"type=bind,source={workspace},target=/input,readonly",
            "--mount",
            f"type=bind,source={runner},target=/runner.py,readonly",
            "--workdir",
            "/workspace",
            "--env",
            "HOME=/tmp/home",
            "--env",
            "LANG=C.UTF-8",
        ]
        if (workspace / "inputs").is_dir():
            args += [
                "--mount",
                f"type=bind,source={workspace / 'inputs'},target=/workspace/inputs,readonly",
                "--env",
                "WORKBENCH_READONLY_INPUTS=1",
            ]
        for key in self.environments[name]:
            if not key.isidentifier() or key.startswith(("LD_", "DYLD_", "DOCKER_")):
                raise DomainError("sandbox_environment", "执行环境变量配置不受支持")
            args += ["--env", key]
        return [*args, "--interactive", "--entrypoint", command[0], self.image, *command[1:]]

    async def spawn(self, command, launch, operation_id):
        name = command[command.index("--name") + 1]
        if operation_id in self.containers:
            raise DomainError("sandbox_operation_conflict", "操作标识已在其他执行中使用", 409)
        self.containers[operation_id] = name
        environment = {
            k: v
            for k, v in os.environ.items()
            if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "COMSPEC", "PATHEXT"}
        }
        environment.update(self.environments.pop(name, {}))
        flags = {"creationflags": 0x08000000} if os.name == "nt" else {"start_new_session": True}
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
            **flags,
        )
        return process, None

    async def command(self, *args, **kwargs):
        operation_id = args[1] if len(args) > 1 else kwargs["operation_id"]
        try:
            return await super().command(*args, **kwargs)
        finally:
            name = self.containers.pop(operation_id, None)
            if name:
                await self.remove_container(name)

    async def remove_container(self, name):
        if not re.fullmatch(r"mac-engineering-[a-f0-9]{32}", name):
            raise DomainError("sandbox_container", "拒绝清理非本服务创建的容器")
        flags = {"creationflags": 0x08000000} if os.name == "nt" else {}
        process = await asyncio.create_subprocess_exec(
            *self.prefix(),
            "rm",
            "--force",
            name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            **flags,
        )
        try:
            await asyncio.wait_for(process.communicate(), 8)
        except TimeoutError:
            process.kill()
            await process.wait()
            return False
        return process.returncode == 0

    async def cancel(self, operation_id):
        if operation_id in self.operation_sessions:
            self.cancel_requests.add(operation_id)
        name = self.containers.get(operation_id)
        if not name:
            return {"stop_confirmed": False, "message": "当前实例未持有此操作容器，请核对保存回执"}
        stopped = await self.remove_container(name)
        process = self.processes.get(operation_id)
        if process and process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()
                await process.wait()
        return {"stop_confirmed": stopped}

    async def probe(self):
        from tempfile import TemporaryDirectory

        probe = """import json,os,pathlib,socket
p=pathlib.Path('/sys/fs/cgroup'); blocked=False; readonly=False
try: socket.create_connection(('1.1.1.1',443),timeout=.2).close()
except OSError: blocked=True
try: pathlib.Path('/should-not-write').write_text('probe')
except OSError: readonly=True
print(json.dumps({'uid':os.geteuid(),'memory':int((p/'memory.max').read_text()),'pids':int((p/'pids.max').read_text()),'cpu':(p/'cpu.max').read_text().strip(),'network_blocked':blocked,'root_readonly':readonly}))
"""
        process = None
        name = None
        try:
            with TemporaryDirectory(dir=self.root) as directory:
                command = self.argv(Path(directory), ["/usr/bin/python3", "-c", probe])
                name = command[command.index("--name") + 1]
                process, _ = await self.spawn(command, self.root / "probe.json", "probe")
                output, _ = await asyncio.wait_for(process.communicate(), 20)
                data = json.loads(output)
                self.ready = (
                    process.returncode == 0
                    and data["uid"] == 10001
                    and data["memory"] == self.limits.memory_mb * 1024 * 1024
                    and data["pids"] == self.limits.pids
                    and data["cpu"] == "100000 100000"
                    and data["network_blocked"]
                    and data["root_readonly"]
                )
                self.probe_evidence = data
        except (OSError, ValueError, KeyError, DomainError, TimeoutError):
            self.ready = False
        finally:
            if process and process.returncode is None:
                process.kill()
                await process.wait()
            if name:
                await self.remove_container(name)
            self.containers.pop("probe", None)
        self.reason = (
            "已实测 Linux 容器、非特权账号、只读根目录、禁网及 CPU/内存/进程上限"
            if self.ready
            else "Docker Linux 隔离及资源探测未通过，拒绝执行，不回退宿主命令"
        )
        return self.ready

    def workspace_hash(self, identity, files):
        inputs = []
        root = self.session(identity) / "files"
        if (root / "inputs").exists():
            for path in sorted((root / "inputs").rglob("*")):
                if path.is_file() and not path.is_symlink():
                    with path.open("rb") as stream:
                        sha = hashlib.file_digest(stream, "sha256").hexdigest()
                    inputs.append({"path": path.relative_to(root).as_posix(), "hash": sha})
        return fingerprint({"files": files, "readonly_inputs": inputs})

    def health(self):
        return {
            **super().health(),
            "isolation": self.isolation,
            "image": self.image,
            "probe": getattr(self, "probe_evidence", {}),
            "file_limits": {
                "binary_input_bytes": 50 * 1024 * 1024,
                "total_input_bytes": 100 * 1024 * 1024,
                "readonly_inputs": True,
                "single_bytes": 1024 * 1024,
                "export_bytes": 8 * 1024 * 1024,
                "export_files": 500,
            },
        }
