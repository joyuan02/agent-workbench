"""Complete Codex CLI runs in a separate, fresh-home sandbox, never on the API host."""

import asyncio
import json
import time
from types import SimpleNamespace

from pydantic import Field

from workbench.common import StrictModel
from workbench.errors import DomainError
from workbench.framework.drivers import RuntimeDriver, register_driver
from workbench.resources.gateway import gateway_request, workspace_session
from workbench.runtime.artifacts import ArtifactStore
from workbench.runtime.models import Artifact
from workbench.runtime.results import ModelResult


class AgentOptions(StrictModel):
    agent_profile: str = Field(
        default="codex",
        min_length=1,
        max_length=80,
        title="编码配置名",
        description="本机受管编码使用 codex。先在运行时的执行环境中配置独立 OpenAI API Key，再在本次任务选择该执行环境。完整驱动保留自己的隔离，不复用本次聊天的登录。",
    )


def parse_codex_output(value):
    messages, usage, commands, terminal = [], {}, [], False
    for line in value.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            raise DomainError("executor_protocol", "完整Agent未返回有效JSONL事件") from None
        if not isinstance(event, dict):
            raise DomainError("executor_protocol", "完整Agent事件必须为对象")
        if event.get("type") == "turn.completed":
            raw_usage = event.get("usage", {})
            if not isinstance(raw_usage, dict):
                raise DomainError("executor_protocol", "执行器用量记录格式无效")
            terminal, usage = (
                True,
                {
                    k: v
                    for k, v in raw_usage.items()
                    if k in ("input_tokens", "output_tokens", "cached_input_tokens")
                    and type(v) is int
                    and 0 <= v <= 10**12
                },
            )
        if event.get("type") in ("turn.failed", "error"):
            raise DomainError(
                "executor_failed",
                "完整Agent返回失败事件；请查看执行回执",
                details={"partial_response": "\n\n".join(messages)},
            )
        item = event.get("item", {})
        if not isinstance(item, dict):
            raise DomainError("executor_protocol", "完整Agent条目必须为对象")
        if event.get("type") == "item.completed" and item.get("type") == "agent_message":
            if not isinstance(item.get("text"), str):
                raise DomainError("executor_protocol", "执行器交付正文必须为文本")
            messages.append(item["text"])
        if item.get("type") == "command_execution" and event.get("type") == "item.completed":
            commands.append({k: item[k] for k in ("command", "status", "exit_code") if k in item})
    if not terminal or not any(s.strip() for s in messages):
        raise DomainError(
            "executor_incomplete",
            "完整Agent缺少完成事件或交付正文",
            details={"partial_response": "\n\n".join(messages)},
        )
    return "\n\n".join(messages), usage, commands


class SandboxAgent:
    def __init__(self, settings, database):
        self.settings, self.database = settings, database
        self.artifacts = ArtifactStore(settings.resolved_artifact_dir())

    def input_files(self, request, *, include_attachments=True):
        files = {}
        with self.database.transaction() as session:
            from workbench.skills.service import get_file

            for skill in request.get("skill_packages", []):
                if not skill.get("files"):
                    files[f".agents/skills/{skill['id']}/SKILL.md"] = {
                        "content": skill["content"],
                        "encoding": "utf-8",
                    }
                for ref in skill.get("files", []):
                    file = get_file(session, skill["id"], ref["id"])
                    from hashlib import sha256

                    if sha256(file.data).hexdigest() != ref["content_hash"]:
                        raise DomainError("skill_integrity", "冻结Skill文件哈希校验失败")
                    try:
                        text = file.data.decode("utf-8")
                        encoding = "utf-8"
                    except UnicodeError:
                        import base64

                        text, encoding = base64.b64encode(file.data).decode(), "base64"
                    files[f".agents/skills/{skill['id']}/{ref['path']}"] = {
                        "content": text,
                        "encoding": encoding,
                    }
            for identity in request.get("input_ids", []):
                artifact = session.get(Artifact, identity)
                if artifact:
                    for file in artifact.validation.get("files", []):
                        payload = json.loads(
                            self.artifacts.read(
                                SimpleNamespace(
                                    storage_key=file["storage_key"],
                                    content_hash=file["content_hash"],
                                )
                            )
                        )
                        value = {k: payload[k] for k in ("content", "encoding")}
                        path = file["path"]
                        if path in files and files[path] != value:
                            path = "inputs/" + artifact.id + "/" + path
                        files[path] = value
        # Explicit material attachments are inputs, not arbitrary server paths.
        for message in request.get("messages", []):
            if message.get("role") != "user":
                continue
            try:
                payload = json.loads(message["content"])
            except (ValueError, TypeError):
                continue
            for ref in payload.get("explicit_references", []):
                if ref.get("kind") == "material":
                    files[ref["name"]] = {"content": ref["content"], "encoding": "utf-8"}
        from workbench.attachments.engineering import input_files

        for path, payload in (
            input_files(self.database, self.settings, request) if include_attachments else {}
        ).items():
            if path in files:
                raise DomainError("executor_attachment_collision", "附件输入与既有执行文件路径冲突")
            files[path] = payload
        return files

    async def complete(self, request):
        execution = request.get("_execution")
        if not execution or not self.database:
            raise DomainError("executor_scope", "完整Agent需要持久运行身份")
        if request.get("frozen_attachment_refs") and request.get("_on_stream"):
            await request["_on_stream"]({"kind": "connecting", "elapsed": 0, "request_sent": False})
        context = {**execution, "operation_id": execution["attempt_id"]}
        config, key, policy, identity = await workspace_session(
            self.database, self.settings, context
        )
        profile = (
            request["model_spec"].get("driver_options", {}).get("agent_profile")
            or policy.get("agent_profile")
            or "codex"
        )
        health = await gateway_request(config, key, "GET", "/health")
        selected = next(
            (
                p
                for p in health.get("agent_profiles", [])
                if p["id"] == profile and p["kind"] == "codex-cli"
            ),
            None,
        )
        if not selected:
            raise DomainError("executor_profile", "隔离服务未配置所选Codex CLI执行器")
        if selected.get("ready") is False:
            raise DomainError(
                "executor_setup",
                "完整编码工具的隔离或 OpenAI API Key 尚未就绪，请在执行环境中配置",
                409,
            )
        prefix = "/sessions/" + identity
        binary_inputs = health.get("file_limits", {}).get("readonly_inputs") is True
        if binary_inputs:
            from workbench.attachments.engineering import stream_inputs
            from workbench.resources.gateway import upload_input

            for item in stream_inputs(self.database, self.settings, request):
                await upload_input(config, key, identity, item)
        for path, payload in self.input_files(
            request, include_attachments=not binary_inputs
        ).items():
            try:
                current = await gateway_request(
                    config, key, "GET", prefix + "/files", params={"path": path}
                )
            except DomainError as exc:
                if exc.details.get("remote_code") != "sandbox_file_limit":
                    raise
                current = None
            if current and all(current.get(k) == v for k, v in payload.items()):
                continue
            await gateway_request(
                config,
                key,
                "POST",
                prefix + "/files",
                body={
                    "path": path,
                    **payload,
                    "expected_hash": current["hash"] if current else None,
                },
            )
        prompt = (
            "本次角色指令与任务输入如下。只使用当前工作区；Skill完整文本位于 .agents/skills。完整交付文件修改、实际验证结果和未完成项。\n\n"
            + json.dumps(request["messages"], ensure_ascii=False)
        )
        started = time.monotonic()
        if observer := request.get("_on_stream"):
            await observer({"kind": "connecting", "elapsed": 0, "request_sent": False})
        try:
            if observer:
                await observer(
                    {
                        "kind": "connecting",
                        "elapsed": time.monotonic() - started,
                        "request_sent": True,
                    }
                )
            result = await gateway_request(
                config,
                key,
                "POST",
                prefix + "/commands",
                body={
                    "operation_id": execution["attempt_id"],
                    "argv": [],
                    "stdin": prompt,
                    "timeout": min(config["timeout_seconds"], 600),
                    "agent_profile": profile,
                    "model": request["model_spec"].get("model", ""),
                },
            )
        except asyncio.CancelledError:
            confirmation = {"stop_confirmed": False}
            try:
                confirmation = await asyncio.wait_for(
                    asyncio.shield(
                        gateway_request(
                            config,
                            key,
                            "POST",
                            prefix + "/commands/" + execution["attempt_id"] + "/cancel",
                            body={},
                        )
                    ),
                    3,
                )
            except (DomainError, TimeoutError, asyncio.CancelledError):
                pass
            from workbench.runtime.models import StepAttempt

            with self.database.transaction() as session:
                attempt = session.get(StepAttempt, execution["attempt_id"])
                if attempt:
                    attempt.tool_response = {
                        **attempt.tool_response,
                        "remote_stop": confirmation,
                        "remote_session_id": identity,
                    }
            raise
        if result.get("status") != "succeeded" or result.get("exit_code") != 0:
            raise DomainError(
                "executor_failed",
                "隔离Agent命令未成功，未作为交付发布",
                details={
                    "diagnostics": {
                        "remote_session_id": identity,
                        "remote_operation_id": execution["attempt_id"],
                        "exit_code": result.get("exit_code"),
                    }
                },
            )
        content, usage, commands = parse_codex_output(result.get("stdout", ""))
        saved = []
        exported_files = [
            file
            for file in result.get("files", [])
            if not file["path"].startswith(".agents/skills/")
        ]
        if len(exported_files) > 100:
            raise DomainError(
                "executor_file_limit",
                "导出项目文件超过100个，请缩小成果范围；正文保留为草稿",
                details={"partial_response": content, "usage": usage},
            )
        for file in exported_files:
            payload = await gateway_request(
                config, key, "GET", prefix + "/files", params={"path": file["path"]}
            )
            if payload["hash"] != file["hash"]:
                raise DomainError("executor_file_changed", "导出文件与执行时版本不一致")
            digest, storage_key = self.artifacts.write(json.dumps(payload, ensure_ascii=False))
            saved.append(
                {
                    "path": file["path"],
                    "content_hash": digest,
                    "storage_key": storage_key,
                    "file_hash": payload["hash"],
                    "encoding": payload["encoding"],
                }
            )
        return ModelResult(
            content,
            usage,
            "sandbox-agent",
            diagnostics={
                "executor": "codex-cli-jsonl/1",
                "remote_session_id": identity,
                "remote_operation_id": execution["attempt_id"],
                "workspace_hash": result.get("workspace_hash"),
                "profile_hash": result.get("profile_hash"),
                "files": saved,
                "commands": commands,
                "internal_model_calls": "unknown",
                "token_limit_enforced": False,
                "verification": "command_evidence_only",
                "streaming": False,
            },
        )


def install():
    register_driver(
        RuntimeDriver(
            "sandbox-agent",
            "1",
            "Codex · 隔离执行服务",
            "agent_executor",
            SandboxAgent,
            lambda _m, _c, _s: {"effective_runtime": None, "configured_connection": None},
            options=AgentOptions,
            controls={
                "instructions": True,
                "sop": True,
                "skills": True,
                "context_isolation": True,
                "platform_tools": False,
                "streaming": False,
                "output_limit": False,
                "session_resume": False,
            },
        )
    )
