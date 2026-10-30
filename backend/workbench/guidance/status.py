"""Runtime facts, scoped to the current step or an existing diagnostic grant."""

from pydantic import Field

from workbench.common import StrictModel, now
from workbench.conversations.models import Conversation
from workbench.issues.identity import assert_available, task_code
from workbench.issues.models import Issue
from workbench.resources.schemas import InspectArgs


class StatusArgs(StrictModel):
    case_id: str | None = Field(default=None, min_length=1, max_length=36)


def inspect_status(session, run, step, args):
    if args.case_id:
        from workbench.resources.diagnostics import inspect

        return {
            **inspect(session, run, step, InspectArgs(case_id=args.case_id, section="summary")),
            "authority": "runtime_records",
            "acceptance": "管理阶段不证明内容正确或实际验证通过，请查看正式成果及验证证据",
        }
    item = session.get(Conversation, run.conversation_id) if run.conversation_id else None
    if item:
        assert_available(session, item)
    issue = session.get(Issue, run.issue_id) if run.issue_id else None
    return {
        "authority": "runtime_records",
        "observed_at": now(),
        "timezone": "UTC",
        "scope": "current_step",
        "conversation_id": run.conversation_id,
        "run_id": run.id,
        "task_code": task_code(issue),
        "stage": item.stage if item else None,
        "status": run.status,
        "finish_reason": run.finish_reason,
        "step": {
            "id": step.id,
            "key": step.key,
            "status": step.status,
            "attempt_count": step.attempt_count,
        },
        "acceptance": "管理阶段不证明内容正确或实际验证通过，请查看正式成果及验证证据",
        "coverage": "仅当前运行及当前步骤的记录事实；不读取并行同伴内容或其他任务",
    }
