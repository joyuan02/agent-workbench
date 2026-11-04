"""Resolve adopted experience only for its explicit task, project or role scope."""

from workbench.assurance.models import NotebookRevision
from workbench.assurance.service import latest_notebook
from workbench.common import fingerprint
from workbench.conversations.models import Conversation
from workbench.errors import Conflict


def freeze_experiences(session, member, agent_id, config):
    task = session.get(Conversation, member.conversation_id)
    active = []
    for rule in config.get("learned_rules", []):
        actual = (
            task.id
            if rule["scope_kind"] == "task"
            else task.project_id
            if rule["scope_kind"] == "project"
            else agent_id
        )
        if rule["scope_id"] != actual:
            continue
        row = session.get(NotebookRevision, rule["notebook_revision_id"])
        draft = (
            next((d for d in row.data.get("improvements", []) if d["id"] == rule["draft_id"]), None)
            if row
            else None
        )
        if (
            not draft
            or draft["status"] != "published"
            or draft["agent_id"] != agent_id
            or draft.get("scope_kind") != rule["scope_kind"]
            or draft.get("scope_id") != rule["scope_id"]
            or row.conversation_id != rule["source_conversation_id"]
            or fingerprint(draft["additional_sop"]) != rule["content_hash"]
        ):
            raise Conflict("已采纳经验的版本引用无效，请在智能体编辑器检查后再运行")
        adopted = {
            e["key"]
            for e in latest_notebook(session, row.conversation_id)["data"].get("experiences", [])
            if e["status"] == "adopted"
        }
        if set(draft["experience_keys"]) - adopted:
            continue
        active.append(
            {
                **rule,
                "content": draft["additional_sop"],
                "source_conversation_id": row.conversation_id,
            }
        )
    return active


def experience_text(snapshot):
    return "\n\n".join(
        "用户已采纳的工作经验（仅按所列条件使用）：\n" + rule["content"]
        for rule in snapshot.get("active_experiences", [])
    )
