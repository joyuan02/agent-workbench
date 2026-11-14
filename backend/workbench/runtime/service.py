from copy import deepcopy

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import check_skills
from workbench.channels.service import snapshot_channel
from workbench.common import fingerprint, new_id, now
from workbench.config import Settings
from workbench.errors import Conflict, DomainError, NotFound
from workbench.issues.models import Issue
from workbench.issues.service import background_snapshot, dependency_graph, get_revision, lock_graph
from workbench.permissions.policy import snapshot_policy
from workbench.policies import MAX_REQUEST_BYTES
from workbench.runtime.models import (
    ACTIVE_STATUSES,
    AgentRun,
    Artifact,
    IssueRun,
    RunEvent,
    RunStep,
    WorkflowRun,
)
from workbench.runtime.plan import compile_steps
from workbench.runtime.schemas import WorkflowStart
from workbench.skills.service import snapshot_skill


def emit(session: Session, workflow_id: str, run_id: str | None, kind: str, **payload) -> None:
    session.add(
        RunEvent(workflow_run_id=workflow_id, issue_run_id=run_id, kind=kind, payload=payload)
    )


def snapshot_plan(session: Session, request: WorkflowStart, settings: Settings) -> dict:
    lock_graph(session)
    graph = dependency_graph(session)
    ordered: list[str] = []
    visited: set[str] = set()

    def include(issue_id: str):
        if issue_id in visited:
            return
        issue = session.get(Issue, issue_id)
        if issue is None or issue.deleted_at is not None:
            raise NotFound("Issue（可能已删除）")
        visited.add(issue_id)
        if len(visited) > 30:
            raise DomainError("graph_limit", "一次流程最多包含 30 个 Issue")
        for dependency in graph.get(issue_id, []):
            include(dependency)
        ordered.append(issue_id)

    for issue_id in request.issue_ids:
        include(issue_id)
    if len(ordered) > 30:
        raise DomainError("graph_limit", "一次流程最多包含 30 个 Issue")
    nodes = []
    for issue_id in ordered:
        issue = session.get(Issue, issue_id)
        revision = get_revision(session, issue)
        config = revision.config
        steps = compile_steps(config)
        participants = []
        for member in config["participants"]:
            version = session.get(AgentVersion, member["agent_version_id"])
            agent = session.get(Agent, version.agent_id)
            if agent.deleted_at is not None:
                raise NotFound("任务引用的智能体已删除，请更新成员配置")
            agent_config = deepcopy(version.config)
            model = agent_config["model"]
            channel = None
            if model["provider"] == "channel":
                channel = snapshot_channel(session, model["channel_id"])
                model["model"] = model["model"] or channel["config"]["default_model"]
            if model["provider"] == "configured":
                model["model"] = model["model"] or settings.model_name
            if model["provider"] == "configured" and not settings.live_ready:
                raise DomainError(
                    "model_not_configured", "请先配置模型 API Key 与模型名称，或选择演示模型"
                )
            skills = check_skills(session, version.config["skill_version_ids"])
            from workbench.capabilities.service import freeze_capabilities
            from workbench.channels.frozen import freeze_runtime

            frozen = freeze_runtime(model, channel, settings)
            from workbench.framework.drivers import validate_controls

            validate_controls(frozen["runtime_driver"], agent_config)
            policy = snapshot_policy(session, agent.id)
            from workbench.capabilities.authorization import freeze_authority

            authorization = freeze_authority(session, agent.id)
            capabilities = freeze_capabilities(
                session,
                agent_config.get("capability_ids", []),
                authorization,
                (frozen.get("effective_runtime") or {}).get("profile"),
            )

            participants.append(
                {
                    **member,
                    **frozen,
                    "capabilities": capabilities,
                    "capability_authorization": authorization,
                    "name": agent.name,
                    "agent_id": agent.id,
                    "permissions": policy,
                    "agent_config": agent_config,
                    "channel": channel,
                    "endpoint_fingerprint": fingerprint(settings.model_base_url.rstrip("/")),
                    "skills": [snapshot_skill(s) for s in skills],
                }
            )
        inherited = background_snapshot(session, issue)
        if len(str(config)) + len(str(inherited)) + len(str(participants)) > MAX_REQUEST_BYTES:
            raise DomainError("context_limit", "配置与背景过长，请先精简或明确拆分材料")
        nodes.append(
            {
                "issue_id": issue_id,
                "title": issue.title,
                "revision_id": revision.id,
                "config": config,
                "backgrounds": inherited,
                "participants": participants,
                "source_issue_ids": graph.get(issue_id, []),
                "steps": [step.to_dict() for step in steps],
            }
        )
    plan_hash = fingerprint({"nodes": nodes, "requested_issue_ids": request.issue_ids})
    return {
        "nodes": nodes,
        "max_calls": request.max_calls,
        "requested_issue_ids": request.issue_ids,
        "plan_hash": plan_hash,
    }


def start_workflow(
    session: Session, request: WorkflowStart, idempotency_key: str, settings: Settings
) -> WorkflowRun:
    request_hash = fingerprint(request.model_dump())
    existing = session.scalar(
        select(WorkflowRun).where(WorkflowRun.idempotency_key == idempotency_key)
    )
    if existing:
        if existing.request_hash != request_hash:
            raise Conflict("同一 Idempotency-Key 不能用于不同的启动参数")
        return existing
    from workbench.runtime.protocol import require_compatible_workers

    require_compatible_workers(session)
    snapshot = snapshot_plan(session, request, settings)
    if request.preview_hash is not None and request.preview_hash != snapshot["plan_hash"]:
        raise Conflict("预览后配置已变化，请重新检查执行计划")
    ids = [node["issue_id"] for node in snapshot["nodes"]]
    from workbench.conversations.models import Conversation
    from workbench.conversations.stages import record_transition
    from workbench.project_workflows.reservations import assert_free

    for item in session.scalars(select(Conversation).where(Conversation.issue_id.in_(ids))):
        assert_free(session, item.id)
        if item.stage != "running":
            record_transition(session, item, item.stage, "running", "legacy:" + new_id(), "", [])
    active = session.scalar(
        select(IssueRun).where(IssueRun.issue_id.in_(ids), IssueRun.status.in_(ACTIVE_STATUSES))
    )
    if active:
        raise Conflict("所选 Issue 已有活动运行", {"issue_run_id": active.id})
    workflow = WorkflowRun(
        title=snapshot["nodes"][-1]["title"],
        snapshot=snapshot,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        max_calls=request.max_calls,
    )
    session.add(workflow)
    session.flush()
    run_ids = {node["issue_id"]: new_id() for node in snapshot["nodes"]}
    for node in snapshot["nodes"]:
        sources = node["source_issue_ids"]
        run = IssueRun(
            id=run_ids[node["issue_id"]],
            workflow_run_id=workflow.id,
            issue_id=node["issue_id"],
            status="waiting_dependencies" if sources else "queued",
            manifest={**node, "manifest_hash": fingerprint(node)},
            dependencies=[{"run_id": run_ids[source], "artifact_id": None} for source in sources],
            bound_input_ids=node["config"]["input_artifact_ids"],
        )
        session.add(run)
        session.flush()
        for participant in node["participants"]:
            session.add(
                AgentRun(
                    issue_run_id=run.id,
                    slot=participant["slot"],
                    agent_version_id=participant["agent_version_id"],
                    snapshot=participant,
                )
            )
        for step in node["steps"]:
            session.add(RunStep(issue_run_id=run.id, **step))
        emit(session, workflow.id, run.id, "run_created", title=node["title"], status=run.status)
    session.flush()
    return workflow


def apply_action(session: Session, run_id: str, action: str) -> dict:
    run = session.get(IssueRun, run_id)
    if run is None:
        raise NotFound("运行")
    from workbench.conversations.runtime_gate import execution_allowed

    if action in ("resume", "retry") and not execution_allowed(session, run):
        raise Conflict("请先将任务移到运行中，或点击开始运行")
    if action in ("resume", "retry"):
        from workbench.runtime.protocol import require_compatible_workers

        require_compatible_workers(session)
    old_status = run.status
    changes = {}
    if action == "pause":
        if old_status == "running":
            target = "pause_requested"
        elif old_status in ("queued", "waiting_dependencies"):
            target = "paused"
        else:
            raise Conflict("当前状态不能暂停")
    elif action == "resume":
        if old_status != "paused":
            raise Conflict("只有已暂停的运行可以恢复")
        from workbench.runtime.execution_policy import protected

        if protected(run):
            raise Conflict("运行保护已暂停此任务，请在任务中使用继续执行")
        target = (
            "waiting_dependencies"
            if any(item["artifact_id"] is None for item in run.dependencies)
            else "queued"
        )
    elif action == "cancel":
        if old_status not in ACTIVE_STATUSES:
            raise Conflict("当前状态不能取消")
        target = "cancel_requested" if old_status in ("running", "pause_requested") else "cancelled"
    elif action == "retry":
        if old_status != "failed":
            raise Conflict("只有技术失败可以重试；部分完成需要新建执行")
        target = "queued"
        changes.update(error=None, finish_reason=None, finished_at=None)
    else:
        raise DomainError("unknown_action", "不支持的运行控制操作")
    if target == "cancelled":
        changes.update(finished_at=now(), finish_reason="user_cancelled")
    changed = session.execute(
        update(IssueRun)
        .where(IssueRun.id == run_id, IssueRun.status == old_status)
        .values(status=target, **changes)
        .execution_options(synchronize_session=False)
    )
    if changed.rowcount != 1:
        raise Conflict("运行状态刚刚变化，请刷新后重试")
    if action == "retry":
        session.execute(
            update(RunStep)
            .where(RunStep.issue_run_id == run.id, RunStep.status == "failed")
            .values(status="pending")
        )
    session.refresh(run)
    workflow = session.get(WorkflowRun, run.workflow_run_id)
    workflow.status = "running"
    workflow.finished_at = None
    emit(session, workflow.id, run.id, f"action_{action}", previous=old_status, status=target)
    return describe_run(run)


def describe_run(run: IssueRun) -> dict:
    from workbench.runtime.execution_policy import policy_view

    return {
        "execution_policy": policy_view(run, {}),
        "id": run.id,
        "workflow_run_id": run.workflow_run_id,
        "issue_id": run.issue_id,
        "title": run.manifest["title"],
        "status": run.status,
        "used_calls": run.used_calls,
        "max_calls": run.manifest["config"]["max_calls"],
        "error": run.error,
        "finish_reason": run.finish_reason,
        "dependencies": run.dependencies,
        "bound_input_ids": run.bound_input_ids,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
    }


def describe_workflow(session: Session, workflow: WorkflowRun, detail: bool = False) -> dict:
    from workbench.runtime.execution_policy import automatic

    result = {
        "execution_mode": "auto"
        if workflow.snapshot.get("nodes")
        and all(automatic(n.get("config", {})) for n in workflow.snapshot["nodes"])
        else "custom",
        "id": workflow.id,
        "title": workflow.title,
        "status": workflow.status,
        "used_calls": workflow.used_calls,
        "max_calls": workflow.max_calls,
        "created_at": workflow.created_at,
        "finished_at": workflow.finished_at,
    }
    if detail:
        runs = list(
            session.scalars(
                select(IssueRun)
                .where(IssueRun.workflow_run_id == workflow.id)
                .order_by(IssueRun.created_at)
            )
        )
        result["runs"] = [describe_run(run) for run in runs]
        result["snapshot"] = workflow.snapshot
    return result


def resolve_dependencies(session: Session) -> None:
    for run in session.scalars(select(IssueRun).where(IssueRun.status == "waiting_dependencies")):
        bindings = []
        inputs = list(run.manifest["config"]["input_artifact_ids"])
        blocked = None
        for item in run.dependencies:
            source = session.get(IssueRun, item["run_id"])
            source_issue = session.get(Issue, source.issue_id) if source.issue_id else None
            if (
                source_issue
                and source_issue.deleted_at is not None
                and source.status != "succeeded"
            ):
                run.status, run.finish_reason, run.error, run.finished_at = (
                    "failed",
                    "upstream_deleted",
                    "上游任务已删除，未交付成果无法继续等待",
                    now(),
                )
                blocked = run.error
                break
            if source.status != "succeeded":
                blocked = f"等待「{source.manifest['title']}」：{source.status}"
                break
            artifact = session.scalar(
                select(Artifact).where(
                    Artifact.issue_run_id == source.id,
                    Artifact.output_slot == "result",
                    Artifact.is_current.is_(True),
                )
            )
            if artifact is None:
                blocked = "上游尚未发布当前批次的正式成果"
                break
            bindings.append({**item, "artifact_id": artifact.id})
            inputs.append(artifact.id)
        if blocked:
            run.error = blocked
            continue
        run.dependencies = bindings
        run.bound_input_ids = list(dict.fromkeys(inputs))
        run.error = None
        run.status = "queued"
        emit(
            session,
            run.workflow_run_id,
            run.id,
            "dependencies_bound",
            input_ids=run.bound_input_ids,
        )


def reconcile_workflows(session: Session) -> None:
    for workflow in session.scalars(select(WorkflowRun).where(WorkflowRun.status == "running")):
        statuses = list(
            session.scalars(select(IssueRun.status).where(IssueRun.workflow_run_id == workflow.id))
        )
        if all(status == "succeeded" for status in statuses):
            workflow.status = "succeeded"
        elif any(
            status in ("queued", "running", "pause_requested", "cancel_requested")
            for status in statuses
        ):
            continue
        elif any(status == "failed" for status in statuses):
            workflow.status = "failed"
        elif any(status == "partial" for status in statuses):
            workflow.status = "partial"
        elif all(status == "cancelled" for status in statuses):
            workflow.status = "cancelled"
        elif any(status == "cancelled" for status in statuses) and not any(
            status == "paused" for status in statuses
        ):
            workflow.status = "partial"
        else:
            continue
        workflow.finished_at = now()
