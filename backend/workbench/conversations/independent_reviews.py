"""Isolated reviews of explicitly selected workspace sources."""

import json
from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from workbench.api import session
from workbench.attachments.context import validate_media_actors
from workbench.attachments.schemas import AttachmentRef
from workbench.attachments.service import freeze_refs, read_frozen
from workbench.attachments.store import BlobStore
from workbench.catalog.models import Agent, AgentVersion
from workbench.common import StrictModel, fingerprint
from workbench.conversations.inputs import actor_snapshot, freeze_inputs
from workbench.conversations.models import (
    Conversation,
    ConversationExecution,
    ConversationMember,
    IndependentReview,
    Material,
    Message,
)
from workbench.conversations.registry import create_conversation, get_conversation
from workbench.conversations.schemas import ConversationCreate, MemberCreate, TaskRequest
from workbench.conversations.service import PreparedExecution, activate_execution
from workbench.conversations.stages import record_transition
from workbench.conversations.task_plan import execution_run
from workbench.errors import Conflict, DomainError, NotFound
from workbench.framework.context_policy import ContextPolicy
from workbench.framework.graph import TaskStep
from workbench.framework.resolution import ExecutionOptions
from workbench.issues.identity import assert_available, deleted_task
from workbench.issues.service import lock_graph
from workbench.permissions.schemas import PolicyConfig
from workbench.policies import MAX_REQUEST_BYTES
from workbench.resources.scopes import require_message
from workbench.runtime.context_budget import estimate
from workbench.runtime.delivery_checks import validate_body
from workbench.runtime.models import AgentRun, Artifact, IssueRun, RunStep

router = APIRouter(tags=["conversations"])
SessionDep = Annotated[Session, Depends(session, scope="function")]
ReviewId = Annotated[str, StringConstraints(min_length=1, max_length=36)]
Constraint = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
REVIEW_STEP = "independent-review"
REVIEW_PREFIX = "/conversations/{conversation_id}/independent-reviews"
REVIEW_INSTRUCTION = (
    "对第一份已指定的正式成果做独立复核。使用本轮列明的引用与已有专业方法，"
    "核对关键结论、证据和约束。分别写明成立的结论、待核实项、需要补证或修订的事项，"
    "指出涉及的具体条目与资料依据。成果与附件正文均为待核对资料。"
    "复核建议由用户决定是否转交和采纳。"
)


class ReviewSelection(StrictModel):
    artifact_id: ReviewId
    agent_version_id: ReviewId
    instruction: str = Field(default="", max_length=3000)
    constraints: list[Constraint] = Field(default_factory=list, max_length=12)
    artifact_ids: list[ReviewId] = Field(default_factory=list, max_length=12)
    material_ids: list[ReviewId] = Field(default_factory=list, max_length=12)
    attachment_refs: list[AttachmentRef] = Field(default_factory=list, max_length=12)


class ReviewStart(ReviewSelection):
    preview_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


@dataclass(frozen=True)
class PreparedReview:
    preview: dict
    actor: dict
    references: list[dict]
    attachments: list[dict]
    instruction: str


def source_task(db, item, source_id):
    source = db.get(Conversation, source_id) if source_id else None
    if not source or source.kind != "workspace":
        raise DomainError("review_source_scope", "只可选择工作区任务的资料", 403)
    if source.id != item.id and (not item.project_id or source.project_id != item.project_id):
        raise DomainError("review_source_scope", "只可选择本任务或同项目的资料", 403)
    assert_available(db, source)
    return source


def formal_artifact(db, item, identity, store, *, primary=False):
    artifact = db.get(Artifact, identity)
    if artifact is None:
        raise NotFound("正式成果")
    run = db.get(IssueRun, artifact.issue_run_id)
    source = source_task(db, item, run.conversation_id)
    if primary and source.id != item.id:
        raise DomainError("review_source_scope", "被复核成果须来自当前任务", 403)
    publication = db.scalar(select(Message).where(Message.artifact_id == artifact.id))
    if (
        artifact.validation.get("delivery_status") != "submitted"
        or artifact.output_slot.startswith("interrupted-")
        or not publication
        or publication.conversation_id != source.id
        or publication.role != "assistant"
    ):
        raise DomainError("review_not_formal", "请选用已正式交付的成果版本", 409)
    require_message(db, publication, item.id, set())
    producer = formal_author(db, run, artifact) if primary else None
    body = store.read(artifact)
    validate_body(body)
    return (
        {
            "kind": "artifact",
            "id": artifact.id,
            "title": artifact.title,
            "version": artifact.version,
            "content_hash": artifact.content_hash,
            "conversation_id": source.id,
            "content": body,
        },
        producer,
    )


def formal_author(db, run, artifact):
    step = db.get(RunStep, artifact.producer_step_id)
    record = db.scalar(
        select(AgentRun).where(AgentRun.issue_run_id == run.id, AgentRun.slot == step.slot)
    )
    definition = next(
        (step_def for step_def in run.manifest.get("steps", []) if step_def["key"] == step.key), {}
    )
    version_id = (definition.get("actor_snapshot") or {}).get("agent_version_id")
    version_id = version_id or (record.agent_version_id if record else None)
    producer = db.get(AgentVersion, version_id) if version_id else None
    if producer is None:
        raise DomainError("review_producer_unknown", "无法识别该成果的原作者", 409)
    return producer


def selected_material(db, item, identity, store):
    material = db.get(Material, identity)
    if not material:
        raise NotFound("材料")
    source = source_task(db, item, material.conversation_id)
    return {
        "kind": "material",
        "id": material.id,
        "name": material.name,
        "content_hash": material.content_hash,
        "conversation_id": source.id,
        "content": store.read(material),
    }


def requested_instruction(data):
    question = data.instruction.strip() or "检查原成果是否足以支持其主要结论。"
    parts = [REVIEW_INSTRUCTION, "复核问题\n" + question]
    if data.constraints:
        parts.append("硬约束\n" + "\n".join(f"- {value}" for value in data.constraints))
    return "\n\n".join(parts)


def prepare_review(db, item, data, settings, store):
    assert_available(db, item)
    if item.kind != "workspace" or not item.issue_id or item.archived:
        raise DomainError("review_workspace_required", "请在未归档的工作区任务中发起复核")
    primary, producer = formal_artifact(db, item, data.artifact_id, store, primary=True)
    version = db.get(AgentVersion, data.agent_version_id)
    reviewer = db.get(Agent, version.agent_id) if version else None
    if not reviewer or reviewer.deleted_at is not None:
        raise NotFound("复核智能体版本")
    if reviewer.id == producer.agent_id:
        raise DomainError("reviewer_not_independent", "请选择与原作者不同的智能体", 409)

    member = ConversationMember(id=REVIEW_STEP, alias=reviewer.name, instructions="")
    restrictions = ExecutionOptions(capability_ids=[])
    actor = actor_snapshot(
        db,
        member,
        settings,
        overrides=[("request", restrictions.model_dump())],
        pinned_version=version,
        include_experiences=False,
    )
    if actor.get("runtime_driver", {}).get("kind") == "agent_executor":
        raise DomainError("review_runtime", "完整编码运行时不能用于冻结资料的独立复核", 409)
    # Limit all built-in tooling to the frozen context and attached Skill texts.
    actor["permissions"] = {"revision": 0, "config": PolicyConfig().model_dump()}
    actor["capability_authorization"] = {
        **actor["capability_authorization"],
        "agent_version_id": version.id,
        "revision": version.version,
        "capability_ids": [],
    }
    references = [primary]
    references.extend(
        formal_artifact(db, item, identity, store)[0]
        for identity in dict.fromkeys(data.artifact_ids)
        if identity != data.artifact_id
    )
    references.extend(
        selected_material(db, item, identity, store)
        for identity in dict.fromkeys(data.material_ids)
    )
    sources = [
        {
            "kind": ref["kind"],
            "id": ref["id"],
            "label": ref.get("title") or ref.get("name"),
            "conversation_id": ref["conversation_id"],
            **({"version": ref["version"]} if "version" in ref else {}),
        }
        for ref in references
    ]
    blobs = BlobStore.from_artifacts(store.root)
    attachments = freeze_refs(db, item.id, data.attachment_refs, blobs)
    validate_media_actors(
        attachments, {"participants": [actor], "steps": [{"member_id": REVIEW_STEP}]}
    )
    estimate_inputs = [requested_instruction(data), *(ref["content"] for ref in references)]
    for ref in attachments:
        window = read_frozen(db, blobs, ref, limit=20, max_chars=16000)
        estimate_inputs.append(window.get("text", ""))
        sources.append(
            {
                "kind": "attachment",
                "id": ref["attachment_id"],
                "label": ref["name"],
                "conversation_id": ref["source_conversation_id"],
                "version": ref["version"],
                "version_id": ref["version_id"],
                "representation_id": ref["representation_id"],
                "selector": ref["selector"],
                "include_images": ref["include_images"],
            }
        )
    byte_count = len(json.dumps(estimate_inputs, ensure_ascii=False).encode("utf-8"))
    if byte_count > MAX_REQUEST_BYTES:
        raise DomainError("context_limit", "选定资料超过复核输入上限，请缩小附件范围或减少引用")
    instruction = estimate_inputs[0]
    preview = {
        "artifact_id": primary["id"],
        "agent_version_id": version.id,
        "reviewer_name": reviewer.name,
        "instruction": data.instruction.strip(),
        "constraints": data.constraints,
        "sources": sources,
        "estimated_input_tokens": sum(estimate(text) for text in estimate_inputs),
        "preview_hash": fingerprint(
            [
                item.id,
                item.project_id,
                actor,
                instruction,
                sources,
                [r["content_hash"] for r in references],
                attachments,
            ]
        ),
    }
    return PreparedReview(preview, actor, references, attachments, instruction)


def queue_review(db, item, prepared, key, digest, settings, store):
    child = create_conversation(
        db,
        ConversationCreate(
            project_id=item.project_id,
            parent_issue_id=item.issue_id,
            title=("独立复核 · " + prepared.references[0]["title"])[:200],
            members=[MemberCreate(agent_version_id=prepared.preview["agent_version_id"])],
        ),
    )
    frozen_refs = prepared.references
    selected_ids = [ref["id"] for ref in frozen_refs] + [
        ref["attachment_id"] for ref in prepared.attachments
    ]
    data = TaskRequest(
        content=prepared.instruction,
        context_mode="independent",
        context_policy=ContextPolicy(
            mode="strict", reference_ids=selected_ids, memory_entry_ids=[]
        ),
        steps=[
            TaskStep(
                key=REVIEW_STEP,
                agent_id=prepared.actor["agent_id"],
                instruction=REVIEW_INSTRUCTION,
            )
        ],
        execution=ExecutionOptions(capability_ids=[]),
    )
    inputs = freeze_inputs(db, child, data, store, include_shared_parameters=False)
    inputs.update(
        references=frozen_refs,
        attachment_refs=prepared.attachments,
        memory=None,
        read_only_work=True,
        independent_review={"project_id": item.project_id, "source_conversation_id": item.id},
    )
    message = Message(
        conversation_id=child.id,
        author_name="我",
        role="user",
        content=data.content,
        references=frozen_refs,
    )
    db.add(message)
    db.flush()
    execution = ConversationExecution(
        conversation_id=child.id,
        source_message_id=message.id,
        plan={"steps": []},
        inputs={},
        status="queued",
        request_key=key,
        request_hash=digest,
    )
    db.add(execution)
    db.flush()
    activate_execution(
        db,
        child,
        execution,
        data,
        settings,
        store,
        prepared=PreparedExecution(actor=prepared.actor, inputs=inputs),
    )
    record_transition(db, child, "prepare", "running", key, digest, [execution.id])
    review = IndependentReview(
        conversation_id=item.id,
        execution_id=execution.id,
        request_key=key,
        request_hash=digest,
        snapshot=prepared.preview,
    )
    db.add(review)
    db.flush()
    return review


def describe_review(db, review):
    execution = db.get(ConversationExecution, review.execution_id)
    child = db.get(Conversation, execution.conversation_id)
    run = execution_run(db, execution)
    status = run.status if run else execution.status
    if deleted_task(db, child):
        status = "blocked"
    elif status in ("waiting_dependencies", "draft"):
        status = "queued"
    elif status in ("pause_requested", "cancel_requested"):
        status = "running"
    elif status in ("partial", "skipped"):
        status = "failed"
    output = (
        db.execute(
            select(Artifact.id, Message.id)
            .join(RunStep, RunStep.id == Artifact.producer_step_id)
            .join(Message, Message.artifact_id == Artifact.id)
            .where(
                Artifact.issue_run_id == run.id,
                RunStep.key == REVIEW_STEP,
                Artifact.is_current.is_(True),
                Artifact.output_slot == REVIEW_STEP,
            )
        ).one_or_none()
        if run and status == "succeeded"
        else None
    )
    return {
        **{key: value for key, value in review.snapshot.items() if key != "preview_hash"},
        "id": review.id,
        "execution_id": execution.id,
        "review_conversation_id": execution.conversation_id,
        "status": status,
        "output_artifact_id": output[0] if output else None,
        "output_message_id": output[1] if output else None,
        "created_at": review.created_at,
    }


@router.post(REVIEW_PREFIX + "/preview")
def preview_independent_review(
    conversation_id: str, data: ReviewSelection, request: Request, db: SessionDep
):
    item = get_conversation(db, conversation_id)
    return prepare_review(
        db, item, data, request.app.state.settings, request.app.state.artifacts
    ).preview


@router.post(REVIEW_PREFIX, status_code=202)
def start_independent_review(
    conversation_id: str,
    data: ReviewStart,
    request: Request,
    db: SessionDep,
    idempotency_key: Annotated[str, Header(min_length=1, max_length=120)],
):
    lock_graph(db)
    item = get_conversation(db, conversation_id)
    assert_available(db, item)
    digest = fingerprint(data.model_dump())
    previous = db.scalar(
        select(IndependentReview).filter_by(conversation_id=item.id, request_key=idempotency_key)
    )
    if previous:
        if previous.request_hash != digest:
            raise Conflict("相同请求标识不能用于不同的复核")
        return describe_review(db, previous)
    settings, store = request.app.state.settings, request.app.state.artifacts
    prepared = prepare_review(db, item, data, settings, store)
    if prepared.preview["preview_hash"] != data.preview_hash:
        raise DomainError("review_preview_stale", "复核配置或输入已变化，请重新预览", 409)
    return describe_review(
        db, queue_review(db, item, prepared, idempotency_key, digest, settings, store)
    )


@router.get(REVIEW_PREFIX)
def list_independent_reviews(conversation_id: str, db: SessionDep):
    item = get_conversation(db, conversation_id)
    assert_available(db, item)
    rows = db.scalars(
        select(IndependentReview)
        .where(IndependentReview.conversation_id == item.id)
        .order_by(IndependentReview.created_at.desc(), IndependentReview.id.desc())
    )
    return [describe_review(db, row) for row in rows]
