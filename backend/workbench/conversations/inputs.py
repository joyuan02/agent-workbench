"""Freeze authorized context at submission, not when a worker eventually runs."""

from copy import deepcopy

from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.assurance.service import frozen_notebook, skill_profile
from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.service import check_skills, latest_version
from workbench.channels.service import snapshot_channel
from workbench.common import fingerprint
from workbench.config import Settings
from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    ConversationMember,
    Material,
    Message,
)
from workbench.conversations.schemas import TaskRequest
from workbench.errors import DomainError, NotFound
from workbench.issues.models import Issue
from workbench.issues.service import get_revision
from workbench.permissions.policy import bind_policy
from workbench.runtime.artifacts import ArtifactStore, describe_artifact
from workbench.runtime.models import Artifact, IssueRun
from workbench.skills.service import snapshot_skill


def message_snapshot(message: Message) -> dict:
    return {
        "id": message.id,
        "conversation_id": message.conversation_id,
        "author": message.author_name,
        "role": message.role,
        "content": message.content,
        "content_hash": fingerprint(message.content),
        "artifact_id": message.artifact_id,
    }


def actor_snapshot(
    session: Session,
    member: ConversationMember,
    settings: Settings,
    execution_id: str | None = None,
    overrides: list | None = None,
    *,
    pinned_version: AgentVersion | None = None,
    include_experiences: bool = True,
) -> dict:
    version = pinned_version or latest_version(session, member.agent_version_id)
    if session.get(Agent, version.agent_id).deleted_at is not None:
        raise NotFound("智能体（已删除）")
    from workbench.framework.resolution import resolve

    base = deepcopy(version.config)
    if member.channel_id:
        base["model"].update(
            provider="channel",
            channel_id=member.channel_id,
            model="",
            driver_version=None,
            driver_options={},
        )
    config, resolution = resolve(base, overrides or [])
    model = config["model"]
    channel = None
    if model["provider"] == "channel":
        channel = snapshot_channel(session, model["channel_id"])
        model["model"] = model["model"] or channel["config"]["default_model"]
    if model["provider"] == "configured":
        if not settings.live_ready:
            raise DomainError("model_not_configured", "请为成员选择可用的运行时")
        model["model"] = model["model"] or settings.model_name
    from workbench.channels.frozen import freeze_runtime

    frozen = freeze_runtime(model, channel, settings)
    from workbench.framework.drivers import validate_controls

    validate_controls(frozen["runtime_driver"], config)
    policy = bind_policy(session, version.agent_id, execution_id)
    from workbench.capabilities.authorization import freeze_authority
    from workbench.capabilities.service import freeze_capabilities

    authorization = freeze_authority(session, version.agent_id)
    if pinned_version:
        current = set(authorization["capability_ids"])
        allowed = [
            identity for identity in version.config.get("capability_ids", []) if identity in current
        ]
        authorization = {**authorization, "capability_ids": allowed}
        config["capability_ids"] = [
            identity for identity in config.get("capability_ids", []) if identity in allowed
        ]
    capabilities = freeze_capabilities(
        session,
        config.get("capability_ids", []),
        authorization,
        (frozen.get("effective_runtime") or {}).get("profile"),
    )
    from workbench.assurance.experience import freeze_experiences

    return {
        **frozen,
        "active_experiences": (
            freeze_experiences(session, member, version.agent_id, config)
            if include_experiences
            else []
        ),
        "resolution": resolution,
        "execution_layers": deepcopy(overrides or []),
        "capabilities": capabilities,
        "capability_authorization": authorization,
        "slot": member.id,
        "member_id": member.id,
        "name": member.alias,
        "agent_name": session.get(Agent, version.agent_id).name,
        "agent_id": version.agent_id,
        "permissions": policy,
        "agent_version_id": version.id,
        "agent_config": config,
        "responsibility": member.instructions,
        "channel": channel,
        "endpoint_fingerprint": fingerprint(settings.model_base_url.rstrip("/")),
        "skills": [
            {**snapshot_skill(s), "profile": skill_profile(session, s)}
            for s in check_skills(session, config["skill_version_ids"])
        ],
    }


def freeze_inputs(
    session: Session,
    item: Conversation,
    data: TaskRequest,
    store: ArtifactStore,
    participants=None,
    *,
    require_ready: bool = True,
    check_coverage: bool = True,
    include_shared_parameters: bool = True,
) -> dict:
    from workbench.resources.scopes import freeze_resources, message_visible, require_message

    resources = freeze_resources(session, item, data)
    from workbench.attachments.service import freeze_refs
    from workbench.attachments.store import BlobStore

    attachment_refs = freeze_refs(
        session,
        item.id,
        data.attachment_refs,
        BlobStore.from_artifacts(store.root),
        require_ready=require_ready,
    )
    case_ids = set(data.case_ids)
    references: list[dict] = []
    for mid in dict.fromkeys(data.message_ids):
        message = session.get(Message, mid)
        if message is None:
            raise NotFound("引用消息")
        require_message(session, message, item.id, case_ids)
        references.append({"kind": "message", **message_snapshot(message)})
    for aid in dict.fromkeys(data.artifact_ids):
        artifact = session.get(Artifact, aid)
        if artifact is None:
            raise NotFound("引用成果")
        source_message = session.scalar(select(Message).where(Message.artifact_id == artifact.id))
        if source_message:
            require_message(session, source_message, item.id, case_ids)
        source_run = session.get(IssueRun, artifact.issue_run_id)
        references.append(
            {
                "kind": "artifact",
                "conversation_id": source_run.conversation_id if source_run else None,
                **describe_artifact(artifact, store.read(artifact)),
            }
        )
    for mid in dict.fromkeys(data.material_ids):
        material = session.get(Material, mid)
        if material is None:
            raise NotFound("材料")
        if material.conversation_id:
            from workbench.issues.identity import assert_available

            assert_available(session, session.get(Conversation, material.conversation_id))
        references.append(
            {
                "kind": "material",
                "id": mid,
                "name": material.name,
                "conversation_id": material.conversation_id,
                "content_hash": material.content_hash,
                "content": store.read(material),
            }
        )
    waits = []
    for eid in dict.fromkeys(data.wait_for):
        predecessor = session.get(ConversationExecution, eid)
        if predecessor is None:
            raise NotFound("等待的执行")
        if not predecessor.plan["steps"]:
            raise DomainError("dependency", "只能等待有执行步骤的消息")
        waits.append(eid)
    from workbench.memory.service import freeze_memory

    memory = freeze_memory(session, item)
    from workbench.framework.context_policy import ContextPolicy

    context_policy = data.context_policy or ContextPolicy.model_validate(
        item.run_settings.get("context_policy", {})
    )
    history = []
    history_sources = []
    if data.context_mode == "discussion" and context_policy.mode != "strict":
        rows = list(
            session.scalars(
                select(Message)
                .where(
                    Message.conversation_id == item.id,
                    Message.created_at >= (memory["history_floor"] if memory else 0),
                )
                .order_by(Message.created_at.desc(), Message.id.desc())
            )
        )
        rows = [m for m in rows if message_visible(session, m, item.id, case_ids)]
        capacities = [
            p["effective_runtime"]["profile"]["context_tokens"]
            - p["effective_runtime"]["effective_output_tokens"]
            for p in participants or []
            if p.get("effective_runtime")
            and p["effective_runtime"]["profile"].get("context_tokens")
        ]
        history_budget = (
            min(64000, max(1024, (min(capacities) - 4096) // 3)) if capacities else 64000
        )
        # History is selected by an allocated input budget, not an arbitrary turn count.
        # All explicit user requirements remain in the separate task ledger.
        from workbench.runtime.context_budget import estimate

        selected = []
        used = 0
        for message in rows:
            size = estimate(message.content)
            if used + size > history_budget:
                break
            selected.append(message_snapshot(message))
            used += size
        history = list(reversed(selected))
        selected_ids = {m["id"] for m in selected}
        history_sources = [
            {
                "id": "message:" + m.id,
                "kind": "message",
                "name": m.author_name,
                "hash": fingerprint(m.content),
                "message_id": m.id,
                "conversation_id": m.conversation_id,
            }
            for m in rows
            if m.id not in selected_ids
        ]
    issue_context = None
    if item.issue_id:
        revision = get_revision(session, session.get(Issue, item.issue_id))
        issue_context = {
            "revision_id": revision.id,
            **{key: revision.config[key] for key in ("background", "constraints", "acceptance")},
        }
    result = {
        **resources,
        "memory": memory,
        "issue_context": issue_context,
        "mode": data.context_mode,
        "context_policy": context_policy.model_dump(),
        "wait_output_policy": "inherit" if data.inherit_wait_outputs else "explicit",
        "description": item.description,
        "project_background": None,
        "conversation_revision": item.revision,
        "history": history,
        "history_sources": history_sources,
        "history_budget_tokens_estimate": history_budget
        if data.context_mode == "discussion" and context_policy.mode != "strict"
        else 0,
        "history_truncated": len(history) < len(rows)
        if data.context_mode == "discussion" and context_policy.mode != "strict"
        else False,
        "references": references,
        "attachment_refs": attachment_refs,
        "wait_for": waits,
    }
    result["work_notebook"] = frozen_notebook(
        session, item, include_shared=include_shared_parameters
    )
    from workbench.assurance.service import input_coverage
    from workbench.errors import Conflict

    coverage = input_coverage(session, result["work_notebook"], references)
    if (
        check_coverage
        and require_ready
        and not waits
        and not coverage["complete"]
        and not result["work_notebook"]["data"].get("allow_partial_sources", False)
    ):
        raise Conflict(
            "所需上游资料尚未齐备，请在引用输入中选择对应成果，或在工作台账明确允许部分评议",
            details=coverage,
        )
    if context_policy.mode != "strict":
        from workbench.projects.service import background_snapshot

        result["project_background"] = background_snapshot(session, item)
    from workbench.policies import MAX_REQUEST_BYTES

    if len(str(result).encode("utf-8")) > MAX_REQUEST_BYTES:
        raise DomainError("context_limit", "讨论与引用材料过长，请选择‘仅本次输入’并引用所需消息")
    return result
