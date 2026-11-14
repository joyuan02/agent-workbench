"""Bridge durable conversation requests to the existing lease-based runtime."""

from copy import deepcopy

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from workbench.common import fingerprint
from workbench.conversations.models import Conversation, ConversationExecution, Message
from workbench.issues.service import lock_graph
from workbench.runtime.models import (
    ACTIVE_STATUSES,
    AgentRun,
    Artifact,
    IssueRun,
    RunStep,
    WorkflowRun,
)
from workbench.runtime.service import emit


def dispatch_pending(session: Session) -> None:
    pending = ConversationExecution.status.in_(ACTIVE_STATUSES)
    if session.scalar(select(ConversationExecution.id).where(pending).limit(1)) is None:
        return
    lock_graph(session)
    # Select after the lock: another worker may have dispatched while we waited.
    requests = list(
        session.scalars(
            select(ConversationExecution)
            .where(pending)
            .order_by(ConversationExecution.created_at, ConversationExecution.id)
        )
    )
    for execution in requests:
        if execution.workflow_id:
            run = session.scalar(
                select(IssueRun).where(IssueRun.workflow_run_id == execution.workflow_id)
            )
            execution.status, execution.error = run.status, run.error
            continue
        if execution.status != "queued":
            continue
        item = session.get(Conversation, execution.conversation_id)
        from workbench.issues.identity import deleted_task

        if deleted_task(session, item):
            execution.status, execution.error = "cancelled", "任务已删除"
            continue
        if item.kind == "workspace" and item.stage != "running":
            continue
        active = session.scalar(
            select(IssueRun.id).where(
                IssueRun.status.in_(ACTIVE_STATUSES),
                or_(
                    IssueRun.conversation_id == item.id,
                    IssueRun.issue_id == item.issue_id if item.issue_id else False,
                ),
            )
        )
        if active:
            continue
        input_ids: list[str] = []
        waiting = False
        for predecessor_id in execution.inputs["wait_for"]:
            predecessor = session.get(ConversationExecution, predecessor_id)
            source_task = session.get(Conversation, predecessor.conversation_id)
            if deleted_task(session, source_task) and predecessor.status != "succeeded":
                execution.status, execution.error = (
                    "failed",
                    "上游任务已删除，无法等待未交付成果；可引用已保存的成果重新安排",
                )
                break
            if predecessor.status in ("failed", "partial", "cancelled", "skipped"):
                execution.status, execution.error = (
                    "failed",
                    "依赖执行未成功，请引用已有成果后重新发送",
                )
                break
            if predecessor.status != "succeeded":
                waiting = True
                break
            # Old frozen requests keep their original inheritance; new requests
            # explicitly separate waiting from reading upstream artifacts.
            if execution.inputs.get("wait_output_policy") == "explicit":
                continue
            run_id = session.scalar(
                select(IssueRun.id).where(IssueRun.workflow_run_id == predecessor.workflow_id)
            )
            input_ids.extend(
                session.scalars(
                    select(Artifact.id)
                    .join(RunStep, Artifact.producer_step_id == RunStep.id)
                    .where(
                        Artifact.issue_run_id == run_id,
                        RunStep.phase != "gate",
                        Artifact.is_current.is_(True),
                    )
                )
            )
        if execution.status == "failed" or waiting:
            continue
        message = session.get(Message, execution.source_message_id)
        manifest = {
            "snapshot_version": 2,
            "execution_policy_version": execution.plan.get("execution_policy_version", 0),
            "execution_limits": execution.plan.get(
                "execution_limits", {"total_timeout_seconds": 3600}
            ),
            "conversation": True,
            "conversation_id": item.id,
            "cycle_id": execution.plan.get("cycle_id"),
            "live_handoffs": execution.plan.get("live_handoffs", False),
            "delegation": execution.plan.get("delegation", {}),
            "execution_id": execution.id,
            **(
                {"project_workflow_run_id": execution.plan["project_workflow_run_id"]}
                if execution.plan.get("project_workflow_run_id")
                else {}
            ),
            "title": item.title,
            "config": {
                "goal": execution.plan.get("goal", message.content),
                "max_calls": execution.plan["max_calls"],
                "execution_mode": execution.plan.get("execution_mode", "custom"),
                "call_slice_calls": execution.plan["max_calls"],
                "cycle_slice_calls": item.run_settings.get("max_calls", 12),
                "input_artifact_ids": [],
            },
            "inputs": deepcopy(execution.inputs),
            "participants": execution.plan["participants"],
            "steps": execution.plan["steps"],
            "dependency_contract_version": execution.plan.get("dependency_contract_version", 0),
            "context_dependency_mode": "direct"
            if execution.plan.get("parser") == "explicit-graph-v1"
            else "ancestors",
            "backgrounds": [],
            "source_issue_ids": [],
        }
        manifest["manifest_hash"] = fingerprint(manifest)
        workflow = WorkflowRun(
            title=item.title,
            snapshot={"nodes": [manifest]},
            idempotency_key=f"conversation:{execution.id}",
            request_hash=execution.request_hash,
            max_calls=execution.plan["max_calls"],
        )
        session.add(workflow)
        session.flush()
        run = IssueRun(
            workflow_run_id=workflow.id,
            issue_id=item.issue_id,
            conversation_id=item.id,
            status="queued",
            manifest=manifest,
            dependencies=[],
            bound_input_ids=input_ids,
        )
        session.add(run)
        session.flush()
        for actor in manifest["participants"]:
            session.add(
                AgentRun(
                    issue_run_id=run.id,
                    slot=actor["slot"],
                    agent_version_id=actor["agent_version_id"],
                    snapshot=actor,
                )
            )
        for step in manifest["steps"]:
            reused = execution.plan.get("reuse_steps", {}).get(step["key"])
            stored = RunStep(
                issue_run_id=run.id,
                key=step["key"],
                ordinal=step["ordinal"],
                slot=step["member_id"],
                phase="gate" if step.get("gate") else "conversation",
                input_step_keys=step["input_step_keys"],
                is_final=False,
                status=reused["status"] if reused else "pending",
            )
            session.add(stored)
            session.flush()
            if reused and reused.get("artifact_id"):
                source = session.get(Artifact, reused["artifact_id"])
                session.add(
                    Artifact(
                        issue_run_id=run.id,
                        producer_step_id=stored.id,
                        title=source.title,
                        output_slot=source.output_slot,
                        content_hash=source.content_hash,
                        storage_key=source.storage_key,
                        input_refs=source.input_refs,
                        validation={**source.validation, "reused_from": source.id},
                    )
                )
        execution.workflow_id, execution.status = workflow.id, "queued"
        emit(
            session,
            workflow.id,
            run.id,
            "conversation_dispatched",
            conversation_id=item.id,
            execution_id=execution.id,
        )
        session.flush()
