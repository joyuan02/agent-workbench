"""Generate paired candidates from identical frozen facts without publishing into the task."""

from copy import deepcopy
from types import SimpleNamespace
from typing import Annotated

from fastapi import Header, Request
from sqlalchemy import select

from workbench.assurance.models import WorkComparison
from workbench.assurance.routes import SessionDep, router
from workbench.assurance.schemas import ComparisonRequest
from workbench.assurance.service import execution_goal, skill_profile
from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import check_skills
from workbench.common import fingerprint, new_id
from workbench.conversations.models import ConversationExecution
from workbench.conversations.registry import get_conversation
from workbench.errors import Conflict, NotFound
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep, WorkflowRun
from workbench.skills.service import snapshot_skill


@router.post("/conversations/{conversation_id}/comparisons", status_code=202)
def generate_comparison(
    conversation_id: str,
    data: ComparisonRequest,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    from workbench.issues.service import lock_graph

    lock_graph(db)
    task = get_conversation(db, conversation_id)
    original = db.get(ConversationExecution, data.execution_id)
    if not original or original.conversation_id != task.id:
        raise NotFound("本任务执行")
    if len(original.plan["steps"]) != 1 or original.plan["steps"][0].get("gate"):
        raise Conflict("成对生成请选择单步骤任务；复杂协作请先比较其中一个独立节点")
    identity = fingerprint([task.id, idempotency_key])[:36]
    prior = db.get(WorkComparison, identity)
    if prior:
        if prior.candidates[0].get("request_hash") != fingerprint(data.model_dump()):
            raise Conflict("相同评估请求不能变更候选")
        return {"id": prior.id}
    if len(set(data.agent_version_ids)) != len(data.agent_version_ids):
        raise Conflict("请选择不同的角色版本")
    source_actor = next(
        p
        for p in original.plan["participants"]
        if p["slot"] == original.plan["steps"][0]["member_id"]
    )
    versions = [db.get(AgentVersion, i) for i in data.agent_version_ids]
    original_agent = db.get(AgentVersion, source_actor["agent_version_id"]).agent_id
    if (
        any(not v or v.agent_id != original_agent for v in versions)
        or db.get(Agent, original_agent).deleted_at
    ):
        raise Conflict("请比较同一智能体的有效版本")
    original_model = source_actor["agent_config"]["model"]
    if any(
        any(v.config["model"].get(k) != original_model.get(k) for k in ("provider", "channel_id"))
        or (
            v.config["model"].get("model")
            and v.config["model"]["model"] != original_model.get("model")
        )
        for v in versions
    ):
        raise Conflict("公平比较须使用原运行的相同模型")
    if source_actor.get("runtime_driver", {}).get("kind") == "agent_executor":
        raise Conflict("完整编码运行时尚不能参与只读冻结资料比较")
    facts = deepcopy(original.inputs)
    facts.update(
        history=[m for m in facts.get("history", []) if m.get("role") == "user"],
        history_sources=[],
        mode="independent",
        history_truncated=False,
        research_recheck_only=False,
        read_only_work=True,
    )
    facts.pop("research", None)
    digest = fingerprint(
        {"goal": execution_goal(db, original), "inputs": facts, "model": original_model}
    )
    candidates = []
    for v in versions:
        actor = deepcopy(source_actor)
        actor.update(agent_version_id=v.id, agent_config=deepcopy(v.config))
        actor["agent_config"]["model"] = deepcopy(original_model)
        from workbench.assurance.experience import freeze_experiences

        actor["active_experiences"] = freeze_experiences(
            db, SimpleNamespace(conversation_id=task.id), original_agent, v.config
        )
        actor["agent_config"]["capability_ids"] = []
        actor["capabilities"] = []
        actor["skills"] = [
            {**snapshot_skill(s), "profile": skill_profile(db, s)}
            for s in check_skills(db, v.config.get("skill_version_ids", []))
        ]
        definition = deepcopy(original.plan["steps"][0])
        definition.update(input_step_keys=[], actor_snapshot=actor)
        manifest = {
            "snapshot_version": 2,
            "conversation": True,
            "comparison_id": identity,
            "title": task.title + " · 冻结资料比较",
            "config": {
                "goal": execution_goal(db, original),
                "max_calls": 24,
                "execution_mode": "custom",
                "input_artifact_ids": [],
            },
            "inputs": deepcopy(facts),
            "participants": [actor],
            "steps": [definition],
            "backgrounds": [],
            "source_issue_ids": [],
            "context_dependency_mode": "direct",
        }
        manifest["manifest_hash"] = fingerprint(manifest)
        workflow = WorkflowRun(
            title=manifest["title"],
            snapshot={"nodes": [manifest]},
            idempotency_key="work-comparison:" + new_id(),
            request_hash=fingerprint(manifest),
            max_calls=24,
        )
        db.add(workflow)
        db.flush()
        run = IssueRun(
            workflow_run_id=workflow.id,
            issue_id=None,
            conversation_id=None,
            status="queued",
            manifest=manifest,
            bound_input_ids=[
                r["id"] for r in facts.get("references", []) if r["kind"] == "artifact"
            ],
        )
        db.add(run)
        db.flush()
        db.add(
            AgentRun(issue_run_id=run.id, slot=actor["slot"], agent_version_id=v.id, snapshot=actor)
        )
        db.add(
            RunStep(
                issue_run_id=run.id,
                key=definition["key"],
                ordinal=0,
                slot=definition["member_id"],
                phase="conversation",
                input_step_keys=[],
                is_final=False,
            )
        )
        candidates.append(
            {
                "run_id": run.id,
                "workflow_id": workflow.id,
                "agent_version_id": v.id,
                "version": v.version,
                "request_hash": fingerprint(data.model_dump()),
            }
        )
    row = WorkComparison(
        id=identity,
        conversation_id=task.id,
        execution_id=original.id,
        input_hash=digest,
        candidates=candidates,
    )
    db.add(row)
    return {"id": row.id}


@router.get("/conversations/{conversation_id}/comparisons")
def list_comparisons(conversation_id: str, request: Request, db: SessionDep):
    task = get_conversation(db, conversation_id)
    result = []
    for comparison in db.scalars(
        select(WorkComparison)
        .where(WorkComparison.conversation_id == task.id)
        .order_by(WorkComparison.created_at.desc())
        .limit(10)
    ):
        candidates = []
        for item in comparison.candidates:
            run = db.get(IssueRun, item["run_id"])
            artifact = db.scalar(
                select(Artifact).where(
                    Artifact.issue_run_id == run.id, Artifact.is_current.is_(True)
                )
            )
            body = request.app.state.artifacts.read(artifact) if artifact else ""
            candidates.append(
                {
                    **item,
                    "status": run.status,
                    "error": run.error,
                    "used_calls": run.used_calls,
                    "artifact_id": artifact.id if artifact else None,
                    "body": body[:40000],
                    "truncated": len(body) > 40000,
                    "validation": artifact.validation if artifact else {},
                }
            )
        result.append(
            {
                "id": comparison.id,
                "input_hash": comparison.input_hash,
                "created_at": comparison.created_at,
                "candidates": candidates,
                "scope": "相同冻结事实、模型与生成配置；禁用外部写入和即时联网，不自动判胜，不代表真实环境成功率",
            }
        )
    return result
