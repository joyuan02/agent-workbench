"""Global role activity uses live attempts, never planned membership or reply text."""

from sqlalchemy import and_, or_, select

from workbench.catalog.models import AgentVersion
from workbench.common import now
from workbench.conversations.models import Conversation
from workbench.issues.identity import task_code
from workbench.issues.models import Issue
from workbench.runtime.models import AgentRun, IssueRun, RunStep


def current_activity(session, agent_ids):
    result = {agent_id: [] for agent_id in agent_ids}
    if not agent_ids:
        return result
    rows = session.execute(
        select(AgentVersion.agent_id, RunStep, IssueRun, Conversation, Issue)
        .select_from(RunStep)
        .join(
            AgentRun,
            and_(AgentRun.issue_run_id == RunStep.issue_run_id, AgentRun.slot == RunStep.slot),
        )
        .join(AgentVersion, AgentVersion.id == AgentRun.agent_version_id)
        .join(IssueRun, IssueRun.id == RunStep.issue_run_id)
        .outerjoin(
            Conversation,
            or_(
                Conversation.id == IssueRun.conversation_id,
                and_(
                    IssueRun.conversation_id.is_(None), Conversation.issue_id == IssueRun.issue_id
                ),
            ),
        )
        .outerjoin(Issue, Issue.id == IssueRun.issue_id)
        .where(
            AgentVersion.agent_id.in_(agent_ids),
            RunStep.status == "running",
            IssueRun.status.in_(("running", "pause_requested", "cancel_requested")),
            IssueRun.lease_expires_at > now(),
        )
        .order_by(IssueRun.created_at, RunStep.ordinal, RunStep.id)
    )
    seen = set()
    for agent_id, step, run, conversation, issue in rows:
        from workbench.runtime.models import StepAttempt
        from workbench.runtime.stream_models import StreamDraft

        latest = session.scalar(
            select(StepAttempt)
            .where(StepAttempt.step_id == step.id)
            .order_by(StepAttempt.number.desc())
            .limit(1)
        )
        draft = session.get(StreamDraft, latest.id) if latest else None
        if draft and draft.state == "queued":
            continue
        key = (agent_id, run.id)
        if key in seen:
            continue
        seen.add(key)
        result[agent_id].append(
            {
                "task_code": task_code(issue),
                "title": run.manifest["title"],
                "conversation_id": conversation.id if conversation else None,
                "kind": conversation.kind if conversation else "workspace",
                "step_id": step.id,
                "run_id": run.id,
                "workflow_id": run.workflow_run_id,
                "deleted": bool(issue and issue.deleted_at is not None),
                "cancelling": run.status == "cancel_requested",
            }
        )
    return result
