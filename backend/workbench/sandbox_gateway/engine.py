"""Bubblewrap boundary and bounded subprocess I/O, kept out of the application worker."""

import asyncio
import base64
import hashlib
import json
import os
import shutil
import signal
import sys
from pathlib import Path, PurePosixPath

from workbench.errors import DomainError


def digest(value):
    return hashlib.sha256(value).hexdigest()


def safe_path(root, name):
    relative = PurePosixPath(name)
    if (
        not name
        or "\\" in name
        or relative.is_absolute()
        or ".." in relative.parts
        or any("\x00" in p for p in relative.parts)
    ):
        raise DomainError("sandbox_path", "文件路径必须位于工作区内")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or path == root.resolve():
        raise DomainError("sandbox_path", "拒绝越过工作区或符号链接边界")
    return path


def atomic_json(path, value):
    temporary = path.with_suffix(".pending")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


class SandboxEngine:
    def __init__(
        self, root, profiles=None, runtime_roots=None, cgroup_root=None, memory_mb=2048, pids=128
    ):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.profiles = profiles or {}
        self.runtime_roots = runtime_roots or []
        from workbench.common import fingerprint
        from workbench.sandbox_gateway.limits import CgroupLimits

        self.profile_hash = fingerprint(self.profiles)
        self.limits = CgroupLimits(cgroup_root, memory_mb, pids)
        self.processes = {}
        self.operation_sessions = {}
        self.cancel_requests = set()
        self.locks = {}
        self.ready = False
        self.reason = "尚未完成隔离探测"
        self.isolation = "bubblewrap"

    def session(self, identity):
        if (
            not identity
            or not all(c in "0123456789abcdef" for c in identity)
            or len(identity) != 64
        ):
            raise DomainError("sandbox_identity", "工作区标识无效")
        path = self.root / identity
        backups = list(path.glob("backup-*")) if path.is_dir() else []
        if not (path / "files").exists() and len(backups) == 1:
            os.replace(backups[0], path / "files")
        if not (path / "files").is_dir():
            raise DomainError("sandbox_session", "工作区不存在", 404)
        return path

    def lock(self, identity):
        return self.locks.setdefault(identity, asyncio.Lock())

    def argv(self, workspace, command, *, network=False, environment=None):
        binary = shutil.which("bwrap")
        if not binary or sys.platform != "linux":
            raise DomainError(
                "sandbox_unavailable", "执行服务需要 Linux bubblewrap 与可用命名空间", 503
            )
        argv = [binary, "--unshare-all", "--die-with-parent", "--clearenv"]
        if network:
            argv.append("--share-net")
        for name in ("/usr", "/bin", "/lib", "/lib64", *self.runtime_roots):
            if Path(name).exists():
                resolved = str(Path(name).resolve())
                argv += ["--ro-bind", resolved, name]
        for name in ("/etc/resolv.conf", "/etc/hosts", "/etc/ssl/certs"):
            if Path(name).exists():
                argv += ["--ro-bind", str(Path(name).resolve()), name]
        argv += [
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--size",
            "67108864",
            "--tmpfs",
            "/tmp",
            "--dir",
            "/home",
            "--dir",
            "/home/agent",
            "--setenv",
            "HOME",
            "/home/agent",
            "--setenv",
            "PATH",
            ":".join(
                [
                    *(str(Path(root) / "bin") for root in self.runtime_roots),
                    "/usr/local/bin",
                    "/usr/bin",
                    "/bin",
                ]
            ),
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--ro-bind",
            str(workspace),
            "/input",
            "--size",
            "67108864",
            "--tmpfs",
            "/workspace",
            "--ro-bind",
            str(Path(__file__).with_name("runner.py")),
            "/runner.py",
            "--chdir",
            "/workspace",
        ]
        for key, value in (environment or {}).items():
            if not key.isidentifier() or key.startswith(("LD_", "DYLD_")):
                raise DomainError("sandbox_environment", "执行器环境变量配置不受支持")
            argv += ["--setenv", key, value]
        if getattr(self, "protected_inputs", False) and (workspace / "inputs").is_dir():
            argv += [
                "--ro-bind",
                str(workspace / "inputs"),
                "/workspace/inputs",
                "--setenv",
                "WORKBENCH_READONLY_INPUTS",
                "1",
            ]
        return argv + ["--", *command]

    async def probe(self):
        from tempfile import TemporaryDirectory

        process = None
        try:
            with TemporaryDirectory(dir=self.root) as path:
                process = await asyncio.create_subprocess_exec(
                    *self.argv(Path(path), ["/usr/bin/true"]),
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _out, _err = await asyncio.wait_for(process.communicate(), 5)
                self.ready = process.returncode == 0 and self.limits.available()
        except (OSError, DomainError, TimeoutError):
            self.ready = False
        finally:
            if process and process.returncode is None:
                process.kill()
                await process.wait()
        if self.ready:
            from workbench.common import fingerprint, now

            identity = fingerprint({"resource_probe": now()})
            await self.create(identity)
            result = await self.command(
                identity, "resource-attachment-probe", ["/usr/bin/true"], timeout=5
            )
            self.ready = result.get("status") == "succeeded" and result.get("exit_code") == 0
        self.reason = (
            "已通过基础命名空间执行探测"
            if self.ready
            else "命名空间、挂载或委派cgroup资源边界不可用；拒绝执行，不回退宿主 Shell"
        )
        return self.ready

    def health(self):
        value = {
            "protocol": "workbench-sandbox/1",
            "profile_hash": self.profile_hash,
            "limits": {
                "memory_mb": self.limits.memory_mb,
                "pids": self.limits.pids,
                "workspace_mb": 64,
                "tmp_mb": 64,
            },
            "isolation_ready": self.ready,
            "reason": self.reason,
            "network_default": "disabled",
            "session_recovery": "files_and_receipts_only",
            "agent_profiles": [
                {
                    "id": key,
                    "kind": p.get("kind", "codex-cli"),
                    "network": bool(p.get("allow_network")),
                }
                for key, p in self.profiles.items()
            ],
        }
        if getattr(self, "protected_inputs", False):
            value["file_limits"] = {
                "binary_input_bytes": 50 * 1024 * 1024,
                "total_input_bytes": 100 * 1024 * 1024,
                "readonly_inputs": True,
                "single_bytes": 1024 * 1024,
                "export_bytes": 8 * 1024 * 1024,
                "export_files": 500,
            }
        if getattr(self, "agent_broker", None):
            status = self.agent_broker.status()
            value.update(
                agent_setup_available=True,
                agent_runtime_ready=getattr(self, "agent_runtime_ready", False),
                agent_authentication_configured=status["configured"],
                agent_authentication_tested=False,
            )
            for profile in value["agent_profiles"]:
                if profile["id"] == "codex":
                    profile.update(
                        ready=value["agent_runtime_ready"] and status["configured"],
                        authentication_configured=status["configured"],
                        runtime_ready=value["agent_runtime_ready"],
                    )
        return value

    async def create(self, identity):
        if not self.ready:
            raise DomainError("sandbox_unavailable", self.reason, 503)
        async with self.lock(identity):
            if len(identity) != 64 or not all(c in "0123456789abcdef" for c in identity):
                raise DomainError("sandbox_identity", "工作区标识无效")
            path = self.root / identity
            (path / "files").mkdir(parents=True, exist_ok=True)
            (path / "commands").mkdir(exist_ok=True)
            metadata = path / "session.json"
            if not metadata.exists():
                atomic_json(metadata, {"profile_hash": self.profile_hash})
        return {
            "session_id": identity,
            "isolation": self.isolation,
            "protocol": "workbench-sandbox/1",
        }

    async def files(
        self, identity, action, name=None, content=None, expected_hash=None, encoding="utf-8"
    ):
        async with self.lock(identity):
            root = self.session(identity) / "files"
            if action == "list":
                values = []
                for p in root.rglob("*"):
                    if len(values) >= 1000:
                        raise DomainError("sandbox_file_limit", "文件数量超过1000，需缩小工程范围")
                    if p.is_file() and not p.is_symlink():
                        safe_path(root, p.relative_to(root).as_posix())
                        values.append(
                            {"path": p.relative_to(root).as_posix(), "bytes": p.stat().st_size}
                        )
                return {"files": values}
            path = safe_path(root, name or "")
            if action == "write":
                if (
                    getattr(self, "protected_inputs", False)
                    and PurePosixPath(name).parts[0] == "inputs"
                ):
                    raise DomainError(
                        "sandbox_input_readonly", "inputs 为固定只读输入，请修改工作区副本", 403
                    )
                if path.exists() and expected_hash is None:
                    raise DomainError("sandbox_revision", "覆盖已有文件需要其当前哈希", 409)
                current = digest(path.read_bytes()) if path.exists() else None
                if expected_hash is not None and current != expected_hash:
                    raise DomainError("sandbox_revision", "文件已变化，拒绝过期覆盖", 409)
                encoded = (
                    base64.b64decode(content, validate=True)
                    if encoding == "base64"
                    else content.encode("utf-8")
                )
                if len(encoded) > 1024 * 1024:
                    raise DomainError("sandbox_file_limit", "单个写入文件不得超过1MiB")
                total = sum(
                    p.stat().st_size for p in root.rglob("*") if p.is_file() and not p.is_symlink()
                )
                if total + len(encoded) > 50 * 1024 * 1024:
                    raise DomainError("sandbox_file_limit", "工作区已达50MiB写入限额")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(encoded)
                return {"path": name, "hash": digest(encoded), "bytes": len(encoded)}
            if not path.is_file() or path.stat().st_size > 1024 * 1024:
                raise DomainError("sandbox_file_limit", "文件不存在或大于1MiB")
            data = path.read_bytes()
            try:
                text = data.decode("utf-8")
                return {"path": name, "hash": digest(data), "content": text, "encoding": "utf-8"}
            except UnicodeError:
                return {
                    "path": name,
                    "hash": digest(data),
                    "content": base64.b64encode(data).decode(),
                    "encoding": "base64",
                }

    def commit_export(self, identity, operation_id, result):
        if result.get("file_export_complete") is not True:
            raise DomainError("sandbox_export_incomplete", "文件导出不完整，工作区未应用部分改动")
        files = result.get("files", [])
        if not isinstance(files, list) or len(files) > 500:
            raise DomainError("sandbox_export_limit", "导出文件过多")
        parent = self.session(identity)
        staging = parent / ("export-" + operation_id)
        backup = parent / ("backup-" + operation_id)
        shutil.rmtree(staging, ignore_errors=True)
        shutil.copytree(parent / "files", staging, symlinks=True)
        returned, size, manifest = set(), 0, []
        try:
            for item in files:
                name = item["path"]
                path = safe_path(staging, name)
                data = base64.b64decode(item["data"], validate=True)
                size += len(data)
                if len(data) > 1024 * 1024 or size > 8 * 1024 * 1024 or name in returned:
                    raise DomainError("sandbox_export_limit", "导出数据大小或路径不合法")
                returned.add(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                manifest.append({"path": name, "hash": digest(data), "bytes": len(data)})
            for path in staging.rglob("*"):
                name = path.relative_to(staging).as_posix()
                excluded = any(
                    p in ("node_modules", ".git", ".venv", "__pycache__")
                    for p in path.relative_to(staging).parts
                )
                if (
                    path.is_file()
                    and name not in returned
                    and not excluded
                    and not (
                        getattr(self, "protected_inputs", False)
                        and path.relative_to(staging).parts[0] == "inputs"
                    )
                ):
                    safe_path(staging, name).unlink()
            os.replace(parent / "files", backup)
            try:
                os.replace(staging, parent / "files")
            except BaseException:
                os.replace(backup, parent / "files")
                raise
            shutil.rmtree(backup)
            return manifest
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    async def import_files(self, identity, files):
        async with self.lock(identity):
            from workbench.common import new_id
            from workbench.resources.files import decode_file

            root = self.session(identity) / "files"
            merged, conflicts = {}, []
            for path in root.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    merged[path.relative_to(root).as_posix()] = path.read_bytes()
            for file in files:
                data = decode_file(file)
                path = file["path"]
                safe_path(root, path)
                if path in merged and merged[path] != data:
                    conflicts.append(path)
                merged[path] = data
            if conflicts:
                return {
                    "status": "conflicted",
                    "conflicts": sorted(set(conflicts)),
                    "imported_paths": [],
                }
            manifest = self.commit_export(
                identity,
                new_id(),
                {
                    "file_export_complete": True,
                    "files": [
                        {"path": path, "data": base64.b64encode(data).decode()}
                        for path, data in merged.items()
                    ],
                },
            )
            return {
                "status": "imported",
                "imported_paths": [f["path"] for f in files],
                "workspace_hash": digest(json.dumps(manifest, sort_keys=True).encode()),
            }

    async def command(
        self, identity, operation_id, argv, stdin="", timeout=60, agent_profile="", model=""
    ):
        import re

        if not self.ready:
            raise DomainError("sandbox_unavailable", self.reason, 503)
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", operation_id):
            raise DomainError("sandbox_operation", "操作标识无效")
        path = self.session(identity) / "commands" / (operation_id + ".json")
        if (
            json.loads((self.session(identity) / "session.json").read_text(encoding="utf-8"))[
                "profile_hash"
            ]
            != self.profile_hash
        ):
            raise DomainError(
                "sandbox_profile_changed", "服务配置已变化，请新建运行以固定环境", 409
            )
        request_hash = digest(
            json.dumps([argv, stdin, timeout, agent_profile, model], ensure_ascii=False).encode()
        )
        async with self.lock(identity):
            if path.exists():
                old = json.loads(path.read_text(encoding="utf-8"))
                if old["request_hash"] != request_hash:
                    raise DomainError(
                        "sandbox_operation_conflict", "相同操作标识不能用于不同请求", 409
                    )
                if old["status"] == "running" and operation_id not in self.processes:
                    old.update(status="unknown", message="执行服务中断，结果需核对")
                    atomic_json(path, old)
                return old
            if self.operation_sessions.get(operation_id, identity) != identity:
                raise DomainError("sandbox_operation_conflict", "操作标识已在其他会话使用", 409)
            profile = self.profiles.get(agent_profile) if agent_profile else None
            environment = dict(profile.get("env", {})) if profile else {}
            broker_arguments = []
            if agent_profile == "codex" and getattr(self, "agent_broker", None):
                if not getattr(self, "agent_runtime_ready", False):
                    raise DomainError(
                        "agent_runtime_unavailable", "完整编码工具的内层隔离尚未通过实际探测", 409
                    )
                issued = self.agent_broker.issue(operation_id, timeout)
                environment.update(issued["environment"])
                broker_arguments = issued["arguments"]
                model = model or issued["model"]
            if agent_profile and not profile:
                raise DomainError("agent_profile", "执行服务未配置此完整Agent", 409)
            if profile and profile.get("kind", "codex-cli") == "codex-cli":
                executable = profile.get("executable", "codex")
                argv = [
                    executable,
                    "exec",
                    "--json",
                    "--ephemeral",
                    "--ignore-user-config",
                    "--skip-git-repo-check",
                    "--sandbox",
                    "workspace-write",
                    "-",
                ]
                if model:
                    argv[2:2] = ["--model", model]
                argv[2:2] = broker_arguments
            elif profile and profile.get("kind") != "command":
                raise DomainError("agent_profile", "不支持此配置类型")
            elif model:
                raise DomainError("agent_model", "普通命令不接受模型选择")
            if (
                not argv
                or len(argv) > 100
                or any(not isinstance(a, str) or "\x00" in a or len(a) > 10000 for a in argv)
            ):
                raise DomainError("sandbox_command", "命令参数无效")
            command = self.argv(
                self.session(identity) / "files",
                ["/usr/bin/python3", "/runner.py"],
                network=bool(profile and profile.get("allow_network")),
                environment=environment,
            )
            record = {
                "operation_id": operation_id,
                "request_hash": request_hash,
                "status": "running",
                "argv": argv,
                "network": bool(profile and profile.get("allow_network")),
                "profile_hash": self.profile_hash,
            }
            if broker_arguments:
                record["argv"] = [
                    arg.replace(environment["CODEX_API_KEY"], "[临时执行令牌]") for arg in argv
                ]
            atomic_json(path, record)
            self.operation_sessions[operation_id] = identity
            group, process = None, None
            launch = self.session(identity) / ("launch-" + operation_id + ".json")
            output = {"stdout": bytearray(), "stderr": bytearray()}

            async def drain(stream, name):
                while chunk := await stream.read(4096):
                    output[name].extend(chunk)
                    if sum(len(v) for v in output.values()) > 16 * 1024 * 1024:
                        raise DomainError("sandbox_output_limit", "结果超过16MiB，已停止")

            async def communicate():
                process.stdin.write(
                    json.dumps(
                        {"argv": argv, "stdin": stdin, "timeout": min(600, max(1, timeout))}
                    ).encode()
                )
                await process.stdin.drain()
                process.stdin.close()
                await asyncio.gather(
                    drain(process.stdout, "stdout"), drain(process.stderr, "stderr"), process.wait()
                )

            try:
                process, group = await self.spawn(command, launch, operation_id)
                self.processes[operation_id] = process
                if operation_id in self.cancel_requests:
                    await self.cancel(operation_id)
                    raise DomainError("sandbox_cancelled", "本次工程操作已取消")
                await asyncio.wait_for(communicate(), min(600, max(1, timeout)))
                if operation_id in self.cancel_requests:
                    raise DomainError("sandbox_cancelled", "本次工程操作已取消")
                if process.returncode != 0:
                    raise DomainError("sandbox_namespace_failed", "隔离命令未完成，未保存项目改动")
                result = json.loads(bytes(output["stdout"]))
                if type(result.get("exit_code")) is not int:
                    raise DomainError("sandbox_result", "执行回执缺少真实退出码")
                record.update(
                    {
                        k: result[k]
                        for k in ("exit_code", "stdout", "stderr", "output_limit", "excluded_files")
                    }
                )
                record["files"] = self.commit_export(identity, operation_id, result)
                record["workspace_hash"] = self.workspace_hash(identity, record["files"])
                record["status"] = (
                    "succeeded"
                    if result["exit_code"] == 0 and not result["output_limit"]
                    else "failed"
                )
            except (TimeoutError, DomainError, asyncio.CancelledError) as exc:
                await self.cancel(operation_id)
                record["status"] = (
                    "cancelled"
                    if isinstance(exc, asyncio.CancelledError)
                    or isinstance(exc, DomainError)
                    and exc.code == "sandbox_cancelled"
                    else "failed"
                )
                record["reason"] = (
                    "timeout"
                    if isinstance(exc, TimeoutError)
                    else exc.code
                    if isinstance(exc, DomainError)
                    else "cancelled"
                )
                if isinstance(exc, asyncio.CancelledError):
                    raise
            except (ValueError, TypeError, KeyError, OSError):
                await self.cancel(operation_id)
                record["status"], record["reason"] = "failed", "invalid_export"
            finally:
                if group:
                    self.limits.finish(group)
                launch.unlink(missing_ok=True)
                record.setdefault("exit_code", process.returncode if process else None)
                record.setdefault("stdout", bytes(output["stdout"]).decode("utf-8", "replace"))
                record.setdefault("stderr", bytes(output["stderr"]).decode("utf-8", "replace"))
                for secret in environment.values():
                    if len(secret) >= 6:
                        record["stdout"] = record["stdout"].replace(secret, "[已隐藏凭据]")
                        record["stderr"] = record["stderr"].replace(secret, "[已隐藏凭据]")
                if getattr(self, "agent_broker", None):
                    record.update(self.agent_broker.revoke(operation_id))
                atomic_json(path, record)
                self.processes.pop(operation_id, None)
                self.operation_sessions.pop(operation_id, None)
                self.cancel_requests.discard(operation_id)
            return record

    def workspace_hash(self, identity, files):
        if getattr(self, "protected_inputs", False):
            from workbench.common import fingerprint

            inputs = []
            root = self.session(identity) / "files"
            for path in sorted((root / "inputs").rglob("*")):
                if path.is_file() and not path.is_symlink():
                    with path.open("rb") as stream:
                        sha = hashlib.file_digest(stream, "sha256").hexdigest()
                    inputs.append({"path": path.relative_to(root).as_posix(), "hash": sha})
            return fingerprint({"files": files, "readonly_inputs": inputs})
        return digest(json.dumps(files, sort_keys=True).encode())

    def recover(self):
        """Only after the service-owner lock: stop owned orphan groups, never replay work."""
        if self.isolation == "bubblewrap" and self.limits.root:
            for group in self.limits.root.glob("workbench-*"):
                if group.is_dir() and group.parent == self.limits.root:
                    self.limits.finish(group)
        recovered = 0
        for session in self.root.iterdir():
            if (
                not session.is_dir()
                or len(session.name) != 64
                or any(c not in "0123456789abcdef" for c in session.name)
            ):
                continue
            for path in (session / "commands").glob("*.json"):
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if record.get("status") == "running":
                    record.update(
                        status="unknown", message="执行服务中断；未自动重跑，请核对已有文件和回执"
                    )
                    atomic_json(path, record)
                    recovered += 1
        self.recovered_operations = recovered

    async def spawn(self, command, launch, operation_id):
        group = self.limits.create(operation_id)
        try:
            descriptor = os.open(launch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "w") as output_file:
                json.dump({"argv": command, "cgroup": str(group)}, output_file)
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(Path(__file__).with_name("launcher.py")),
                str(launch),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
            return process, group
        except BaseException:
            self.limits.finish(group)
            raise

    async def cancel(self, operation_id):
        if operation_id in self.operation_sessions:
            self.cancel_requests.add(operation_id)
        process = self.processes.get(operation_id)
        if process and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            await process.wait()
            return {"stop_confirmed": True}
        return {"stop_confirmed": False, "message": "进程不在当前服务实例中，请核对保存回执"}
