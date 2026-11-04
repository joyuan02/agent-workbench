"""Owner-adopted experience becomes a reviewable, versioned SOP addition."""

from copy import deepcopy

from pydantic import ValidationError
from sqlalchemy import select

from workbench.assurance.models import NotebookRevision
from workbench.assurance.routes import SessionDep, router
from workbench.assurance.schemas import (
    ImprovementApply,
    ImprovementCreate,
    ImprovementDraft,
    Notebook,
)
from workbench.assurance.service import latest_notebook
from workbench.catalog.models import Agent, AgentVersion
from workbench.catalog.schemas import AgentConfig, AgentPublish
from workbench.catalog.service import publish_agent
from workbench.common import fingerprint, new_id
from workbench.conversations.registry import get_conversation
from workbench.errors import Conflict, NotFound
from workbench.issues.service import lock_graph
from workbench.permissions.policy import write_audit


def current_role(session, agent_id):
    role = session.get(Agent, agent_id)
    if not role or role.deleted_at:
        raise NotFound("智能体")
    version = session.scalar(
        select(AgentVersion)
        .where(AgentVersion.agent_id == role.id)
        .order_by(AgentVersion.version.desc())
        .limit(1)
    )
    return role, version


@router.post("/conversations/{conversation_id}/improvements", status_code=201)
def propose(conversation_id: str, data: ImprovementCreate, db: SessionDep):
    lock_graph(db)
    task = get_conversation(db, conversation_id)
    latest = latest_notebook(db, task.id)
    book = Notebook.model_validate(latest["data"])
    if latest["revision"] != data.expected_revision:
        raise Conflict("工作记录已更新，请刷新后再生成草案")
    if len(book.improvements) >= 20:
        raise Conflict("本任务已保留20份改进草案，请另建复盘任务")
    role, version = current_role(db, data.agent_id)
    lessons = {e.key: e for e in book.experiences if e.status == "adopted"}
    if set(data.experience_keys) - set(lessons):
        raise Conflict("只可使用已经保存并采纳的经验")
    chosen = [lessons[k] for k in dict.fromkeys(data.experience_keys)]
    if len({e.scope for e in chosen}) != 1:
        raise Conflict("不同适用范围的经验请分别生成草案")
    scope = chosen[0].scope
    scope_kind = "project" if scope == "本项目" else "role" if scope == "该角色通用" else "task"
    scope_id = (
        task.project_id if scope_kind == "project" else role.id if scope_kind == "role" else task.id
    )
    if not scope_id:
        raise Conflict("本项目经验需要先将任务归入项目")
    from workbench.conversations.models import ConversationExecution

    if scope_kind != "task" and any(
        e.inputs.get("cases")
        for e in db.scalars(
            select(ConversationExecution).where(ConversationExecution.conversation_id == task.id)
        )
    ):
        raise Conflict("诊断案例的经验先限定于本任务，不能自动推广到项目或角色")
    text = "### 经用户采纳的工作经验（保留适用条件）\n"
    for entry in chosen:
        scope = (
            f"仅任务 {task.id}"
            if entry.scope in {"仅本任务", "本任务"}
            else f"仅项目 {task.project_id}"
            if entry.scope == "本项目"
            else entry.scope
        )
        text += f"\n- 适用范围：{scope}\n  方法：{entry.lesson}\n  依据与验证范围：{entry.basis}\n  失效条件：{entry.expires_when or '条件变化后重新验证'}\n"
    if len(text) > 10000:
        raise Conflict("草案较长，请减少经验条目后分别整理")
    draft = ImprovementDraft(
        id=new_id(),
        agent_id=role.id,
        base_version_id=version.id,
        base_revision=role.revision,
        experience_keys=[e.key for e in chosen],
        additional_sop=text,
        scope_kind=scope_kind,
        scope_id=scope_id,
    )
    book.improvements.append(draft)
    db.add(
        NotebookRevision(
            conversation_id=task.id, revision=latest["revision"] + 1, data=book.model_dump()
        )
    )
    return draft.model_dump()


@router.post("/conversations/{conversation_id}/improvements/{draft_id}/publish")
def apply_proposal(conversation_id: str, draft_id: str, data: ImprovementApply, db: SessionDep):
    lock_graph(db)
    task = get_conversation(db, conversation_id)
    latest = latest_notebook(db, task.id)
    book = Notebook.model_validate(latest["data"])
    draft = next((d for d in book.improvements if d.id == draft_id), None)
    if not draft:
        raise NotFound("改进草案")
    if draft.status == "published":
        if draft.additional_sop != data.additional_sop:
            raise Conflict("已发布的草案不能重写，请新建改进草案")
        return {"version_id": draft.published_version_id}
    if latest["revision"] != data.expected_revision:
        raise Conflict("工作记录已更新，请刷新草案后再发布")
    role, version = current_role(db, draft.agent_id)
    if version.id != draft.base_version_id or role.revision != draft.base_revision:
        raise Conflict("智能体已有新版本，请基于当前版本重新整理草案")
    adopted = {e.key for e in book.experiences if e.status == "adopted"}
    if set(draft.experience_keys) - adopted:
        raise Conflict("草案引用的经验已撤回或尚未采纳")
    config = deepcopy(version.config)
    note_id = new_id()
    config["learned_rules"] = [
        *config.get("learned_rules", []),
        {
            "id": draft.id,
            "scope_kind": draft.scope_kind,
            "scope_id": draft.scope_id,
            "notebook_revision_id": note_id,
            "draft_id": draft.id,
            "content_hash": fingerprint(data.additional_sop),
            "source_conversation_id": task.id,
            "source_conversation_kind": task.kind,
        },
    ]
    try:
        config = AgentConfig.model_validate(config)
    except ValidationError as exc:
        raise Conflict("SOP超出配置范围，请在智能体编辑器整理后再发布") from exc
    result = publish_agent(
        db,
        role.id,
        AgentPublish(
            name=role.name,
            description=role.description,
            expected_revision=role.revision,
            config=config,
        ),
    )
    draft.additional_sop, draft.status, draft.published_version_id = (
        data.additional_sop,
        "published",
        result["version_id"],
    )
    db.add(
        NotebookRevision(
            id=note_id,
            conversation_id=task.id,
            revision=latest["revision"] + 1,
            data=book.model_dump(),
        )
    )
    write_audit(
        db,
        "work.improvement_published",
        "用户采纳工作经验并发布SOP新版本",
        {
            "conversation_id": task.id,
            "agent_id": role.id,
            "draft_id": draft.id,
            "version_id": result["version_id"],
        },
    )
    return result
