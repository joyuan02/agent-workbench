"""Revisioned planning documents stored in existing durable capability receipts."""

from typing import Literal

from pydantic import ConfigDict, Field, model_validator
from sqlalchemy import select

from workbench.capabilities.models import CapabilityOperation
from workbench.common import StrictModel, now
from workbench.errors import Conflict, DomainError


class Documents(StrictModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=False)
    task_plan: str = Field(alias="task_plan.md", max_length=12000)
    findings: str = Field(alias="findings.md", max_length=12000)
    progress: str = Field(alias="progress.md", max_length=12000)


class PlanningArgs(StrictModel):
    action: Literal["read", "write"] = "read"
    documents: Documents | None = None
    expected_revision: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_write(self):
        if self.action == "write" and (self.documents is None or self.expected_revision is None):
            raise ValueError("写入需提供三个文档和读取到的 expected_revision（首次为0）")
        if self.action == "read" and (
            self.documents is not None or self.expected_revision is not None
        ):
            raise ValueError("读取不接受文档或修订参数")
        return self


def perform(session, run, step, operation_id, args):
    from workbench.issues.service import lock_graph

    # Serialize read-modify-write; notes never set a run, step or conversation status.
    if args.action == "write":
        lock_graph(session)
    rows = session.scalars(
        select(CapabilityOperation).where(
            CapabilityOperation.issue_run_id == run.id,
            CapabilityOperation.step_id == step.id,
            CapabilityOperation.capability_id == "task_planning",
        )
    )
    records = [(o.result["planning_record"], o) for o in rows if "planning_record" in o.result]
    latest = max(records, key=lambda r: r[0]["revision"], default=None)
    revision = latest[0]["revision"] if latest else 0

    def restore(record, operation):
        documents = PlanningArgs.model_validate(operation.arguments).documents
        return {**record, "documents": documents.model_dump(by_alias=True)}

    if args.action == "read":
        return (
            restore(*latest)
            if latest
            else {
                "authority": "notes_only",
                "scope": {"run_id": run.id, "step_id": step.id},
                "revision": 0,
                "documents": {"task_plan.md": "", "findings.md": "", "progress.md": ""},
            }
        )
    operation = session.get(CapabilityOperation, operation_id)
    if not operation or (
        operation.issue_run_id != run.id
        or operation.step_id != step.id
        or operation.capability_id != "task_planning"
        or operation.arguments != args.model_dump()
    ):
        raise DomainError("planning_scope", "规划操作不属于当前步骤或参数已变化", 403)
    if operation.result.get("planning_record"):
        return restore(operation.result["planning_record"], operation)
    if args.expected_revision != revision:
        raise Conflict("规划记录已更新，请读取当前修订后再保存")
    record = {
        "authority": "notes_only",
        "scope": {"run_id": run.id, "step_id": step.id},
        "revision": revision + 1,
        "operation_id": operation_id,
        "recorded_at": now(),
    }
    # Commit the idempotent receipt with the documents, before generic publication.
    operation.result = {**operation.result, "planning_record": record}
    session.flush()
    return restore(record, operation)


async def invoke(args, context):
    from workbench.resources.invocations import require_services

    return await require_services(context).planning(args)


def install():
    from workbench.capabilities.registry import register
    from workbench.framework.contracts import CapabilityProvider

    register(
        CapabilityProvider(
            "task_planning",
            "1",
            "任务规划记录",
            "读取或修订当前运行当前步骤的 task_plan.md、findings.md、progress.md。"
            "记录只表达计划、发现和进度，不改变真实运行状态、不构成验收证据。"
            "并行步骤互不读取；恢复同一步骤可读取其已保存记录。",
            "规划与指南",
            PlanningArgs,
            invoke,
            effect="write",
            retry_safe=True,
        )
    )
