"""Versioned client for the separate sandbox service, with bounded responses."""

import asyncio
import json
from typing import Annotated

import httpx
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import func, select

from workbench.capabilities.models import CapabilityOperation
from workbench.common import StrictModel, fingerprint
from workbench.errors import DomainError
from workbench.resources.connections import resolve
from workbench.resources.scopes import check_cases
from workbench.runtime.http_clients import client_for
from workbench.runtime.models import IssueRun


class WorkspaceRead(StrictModel):
    path: str = Field(default="", max_length=500)


class WorkspaceWrite(StrictModel):
    path: str = Field(min_length=1, max_length=500)
    content: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(
        max_length=1024 * 1024
    )
    expected_hash: str | None = None


class WorkspaceRun(StrictModel):
    argv: list[Annotated[str, StringConstraints(strip_whitespace=False)]] = Field(
        min_length=1, max_length=100
    )
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    junit_xml_path: str | None = Field(default=None, max_length=500)


class WorkspaceCollect(StrictModel):
    paths: list[str] = Field(min_length=1, max_length=30)


class WorkspaceImport(StrictModel):
    artifact_id: str | None = None
    attachment_source_id: str | None = None

    @model_validator(mode="after")
    def one_source(self):
        if bool(self.artifact_id) == bool(self.attachment_source_id):
            raise ValueError("请选择一个上游工程成果或本步骤附件来源")
        return self


class WorkspaceDiff(StrictModel):
    artifact_id: str | None = None
    paths: list[str] = Field(min_length=1, max_length=30)


async def gateway_request(config, key, method, path, *, body=None, params=None):
    try:
        async with client_for(
            "sandbox:" + fingerprint({"config": config, "key": key}),
            timeout=config["timeout_seconds"],
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(
                method,
                config["base_url"] + path,
                json=body,
                params=params,
                headers={"Authorization": "Bearer " + key},
            ) as response:
                chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    chunks.extend(chunk)
                    if len(chunks) > 16 * 1024 * 1024:
                        raise DomainError("gateway_size", "执行服务响应超过16MiB")
                data = json.loads(chunks)
                if not isinstance(data, dict):
                    raise ValueError()
                if not 200 <= response.status_code < 300:
                    raise DomainError(
                        "gateway_error",
                        str(data.get("message", "执行服务拒绝请求"))[:500],
                        response.status_code,
                        details={
                            "outcome_known": response.status_code < 500,
                            "remote_code": data.get("code"),
                        },
                    )
                return data
    except (httpx.HTTPError, TimeoutError):
        raise DomainError(
            "gateway_connection", "执行服务连接中断或超时；请核对远端操作回执", 502
        ) from None
    except (ValueError, TypeError):
        raise DomainError("gateway_protocol", "执行服务回执格式无效", 502) from None


async def upload_input(config, key, identity, item):
    """Stream immutable bytes to a negotiated read-only namespace, never base64 JSON."""

    async def chunks():
        data = item["data"]
        if hasattr(data, "open"):
            with data.open("rb") as stream:
                while chunk := stream.read(65536):
                    yield chunk
        else:
            for offset in range(0, len(data), 65536):
                yield data[offset : offset + 65536]

    try:
        async with client_for(
            "sandbox:" + fingerprint({"config": config, "key": key}),
            timeout=config["timeout_seconds"],
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(
                "POST",
                config["base_url"] + "/sessions/" + identity + "/inputs",
                params={"path": item["path"], "sha256": item["hash"]},
                content=chunks(),
                headers={
                    "Authorization": "Bearer " + key,
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(item["bytes"]),
                },
            ) as response:
                value = bytearray()
                async for chunk in response.aiter_bytes():
                    value.extend(chunk)
                    if len(value) > 64000:
                        raise DomainError("gateway_protocol", "输入回执超过资源限制")
                result = json.loads(value)
                if response.status_code >= 300:
                    raise DomainError(
                        "gateway_input",
                        str(result.get("message", "工程输入被拒绝"))[:500],
                        response.status_code,
                    )
                if (
                    result.get("path") != item["path"]
                    or result.get("hash") != item["hash"]
                    or result.get("bytes") != item["bytes"]
                    or result.get("readonly") is not True
                ):
                    raise DomainError("gateway_input_integrity", "工程输入回执与固定版本不一致")
                return result
    except (httpx.HTTPError, TimeoutError):
        raise DomainError(
            "gateway_connection", "工程输入传输中断，可按相同冻结哈希核对或续接", 502
        ) from None
    except (ValueError, TypeError, AttributeError):
        raise DomainError("gateway_protocol", "工程输入回执无效", 502) from None


def configuration(database, settings, context):
    with database.transaction() as session:
        run = session.get(IssueRun, context["run_id"])
        inputs = run.manifest.get("inputs", {})
        cases = check_cases(session, run)
        if cases and any(not c.allow_egress for c in cases):
            raise DomainError("environment_egress", "诊断资料未获准发送到执行环境", 403)
        snapshot = inputs.get("environment_connection")
        if not snapshot:
            raise DomainError("environment_missing", "本次任务未配置隔离执行环境")
        config, key = resolve(session, snapshot, settings, "environment")
        if not key:
            raise DomainError("environment_credential", "隔离执行服务缺少访问凭据", 403)
        policy = inputs.get("environment", {})
        count = session.scalar(
            select(func.count())
            .select_from(CapabilityOperation)
            .where(
                CapabilityOperation.issue_run_id == run.id,
                CapabilityOperation.capability_id == "workspace.run",
            )
        )
        if count > policy.get("max_commands", 10):
            raise DomainError("environment_budget", "本次命令额度已用尽", 403)
        return config, key, policy


async def workspace_session(database, settings, context):
    config, key, policy = configuration(database, settings, context)
    health = await gateway_request(config, key, "GET", "/health")
    if health.get("protocol") != "workbench-sandbox/1" or health.get("isolation_ready") is not True:
        raise DomainError("environment_unavailable", "隔离服务未通过实际环境探测，拒绝执行", 409)
    session_id = fingerprint({"run": context["run_id"], "step": context["step_id"]})
    await gateway_request(config, key, "POST", "/sessions", body={"session_id": session_id})
    return config, key, policy, session_id


async def workspace_action(database, artifacts, settings, context, action, args):
    config, key, policy, identity = await workspace_session(database, settings, context)
    prefix = "/sessions/" + identity
    if action == "import" and args.attachment_source_id:
        from workbench.attachments.engineering import stream_inputs
        from workbench.runtime.context import build_request
        from workbench.runtime.models import RunStep

        with database.transaction() as session:
            run = session.get(IssueRun, context["run_id"])
            step = session.get(RunStep, context["step_id"])
            request = build_request(session, artifacts, run, step)
            source = request.get("context_sources", {}).get(args.attachment_source_id)
            if not source or source.get("kind") != "attachment":
                raise DomainError("workspace_import_scope", "附件不在本步骤固定授权输入中", 403)
            selected = {"frozen_attachment_refs": [source["frozen_ref"]]}
        health = await gateway_request(config, key, "GET", "/health")
        if not health.get("file_limits", {}).get("readonly_inputs"):
            raise DomainError(
                "workspace_input_protocol",
                "当前环境尚不支持固定原件输入，请选择支持只读输入的环境",
                409,
            )
        results = []
        for item in stream_inputs(database, settings, selected):
            results.append(await upload_input(config, key, identity, item))
        return {
            "status": "imported",
            "files": results,
            "readonly": True,
            "source_id": args.attachment_source_id,
            "message": "原件与选定成员已导入只读 inputs 目录。需要修改工程时先复制获准成员到工作区；原始输入不会被修改。",
        }
    if action == "receipt":
        return await gateway_request(
            config, key, "GET", prefix + "/commands/" + context["operation_id"]
        )
    if action == "read":
        return await gateway_request(
            config, key, "GET", prefix + "/files", params={"path": args.path} if args.path else None
        )
    if action == "write":
        return await gateway_request(config, key, "POST", prefix + "/files", body=args.model_dump())
    if action == "run":
        operation_id = context["operation_id"]
        try:
            result = await gateway_request(
                config,
                key,
                "POST",
                prefix + "/commands",
                body={
                    "operation_id": operation_id,
                    "argv": args.argv,
                    "timeout": min(args.timeout_seconds, policy.get("timeout_seconds", 60)),
                    "agent_profile": policy.get("command_profile", ""),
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
                            prefix + "/commands/" + operation_id + "/cancel",
                            body={},
                        )
                    ),
                    3,
                )
            except (DomainError, TimeoutError, asyncio.CancelledError):
                pass
            with database.transaction() as session:
                operation = session.get(CapabilityOperation, operation_id)
                if operation:
                    operation.result = {"remote_stop": confirmation, "remote_session_id": identity}
            raise
        validation = {
            "status": "command_exit_only",
            "tests": None,
            "workspace_hash": result.get("workspace_hash"),
            "command": args.argv,
            "profile_hash": result.get("profile_hash"),
        }
        if args.junit_xml_path:
            from workbench.resources.test_reports import junit_report

            report = await gateway_request(
                config, key, "GET", prefix + "/files", params={"path": args.junit_xml_path}
            )
            validation = {**validation, **junit_report(report), "report_hash": report["hash"]}
        return {
            **result,
            "remote_session_id": identity,
            "validation": validation,
            "message": "退出码仅证明命令结果；请核对实际测试数量与目标版本。",
        }
    if action == "collect":
        files = []
        for path in args.paths:
            data = await gateway_request(
                config, key, "GET", prefix + "/files", params={"path": path}
            )
            files.append(data)
        return {
            "files": files,
            "remote_session_id": identity,
            "exported": True,
            "hash": fingerprint([{k: f[k] for k in ("path", "hash")} for f in files]),
        }
    if action in ("import", "diff"):
        from workbench.resources.workspace_inputs import selected_files

        files = (
            selected_files(database, artifacts, context, args.artifact_id)
            if args.artifact_id
            else []
        )
        if action == "diff":
            import difflib

            before = {f["path"]: f for f in files}
            changes = []
            for path in args.paths:
                old = before.get(path, {})
                try:
                    current = await gateway_request(
                        config, key, "GET", prefix + "/files", params={"path": path}
                    )
                except DomainError as exc:
                    if exc.details.get("remote_code") != "sandbox_file_limit":
                        raise
                    current = {}
                if old.get("hash") == current.get("hash"):
                    continue
                patch = (
                    "".join(
                        difflib.unified_diff(
                            old.get("content", "").splitlines(keepends=True),
                            current.get("content", "").splitlines(keepends=True),
                            fromfile="before/" + path,
                            tofile="after/" + path,
                        )
                    )
                    if old.get("encoding", "utf-8") == current.get("encoding", "utf-8") == "utf-8"
                    else None
                )
                changes.append(
                    {
                        "path": path,
                        "before_hash": old.get("hash"),
                        "after_hash": current.get("hash"),
                        "patch": patch[:16000] if patch else None,
                        "patch_complete": patch is not None and len(patch) <= 16000,
                    }
                )
            return {
                "changes": changes,
                "base_artifact_id": args.artifact_id,
                "kind": "reviewable_file_diff",
                "message": "差异本身不证明测试通过；请导出文件并在集成版本重新验证。",
            }
        result = await gateway_request(
            config, key, "POST", prefix + "/imports", body={"files": files}
        )
        return {
            **result,
            "source_artifact_id": args.artifact_id,
            "message": "已导入明确选择的文件；集成工作区需重新执行测试。",
        }
    raise DomainError("workspace_action", "不支持的工作区操作")


def install():
    from workbench.capabilities.registry import register
    from workbench.framework.contracts import CapabilityProvider
    from workbench.resources.availability import workspace
    from workbench.resources.invocations import require_services

    def invoke(action):
        async def call(args, context):
            services = require_services(context)
            return await services.workspace(action, args)

        return call

    for identity, name, model, effect in (
        ("read", "工作文件读取", WorkspaceRead, "read"),
        ("write", "工作文件修改", WorkspaceWrite, "write"),
        ("run", "运行命令与测试", WorkspaceRun, "write"),
        ("collect", "导出工程文件", WorkspaceCollect, "read"),
        ("import", "导入指定上游工程", WorkspaceImport, "write"),
        ("diff", "查看工程差异", WorkspaceDiff, "read"),
    ):
        register(
            CapabilityProvider(
                "workspace." + identity,
                "1",
                name,
                "在本步骤独立的隔离工作区内操作；覆盖文件必须提供当前哈希，命令失败、零测试不代表验证成功。",
                "计算与执行",
                model,
                invoke(identity),
                resource_kind="environment",
                availability=workspace,
                effect=effect,
                retry_safe=False,
                timeout_seconds=600,
                reconcile=invoke("receipt") if identity == "run" else None,
            )
        )
