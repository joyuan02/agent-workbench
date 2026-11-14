import pytest

from tests.test_project_workflows import create_flow, find_node, wait_until
from workbench.conversations.models import ConversationExecution
from workbench.errors import DomainError
from workbench.permissions.models import AgentPolicy
from workbench.project_workflows.models import ProjectWorkflow
from workbench.qq_integration.dispatch import execute_command, publication_context
from workbench.worker import Worker


def dispatch(database, settings, binding, text, *, scope="group", key=None):
    with database.transaction() as session:
        return execute_command(
            session,
            binding=binding,
            event={"content": text, "chat_scope": scope},
            request_key=key or text,
            settings=settings,
        )


def master_binding(flow):
    return {
        "mode": "master",
        "project_id": flow["project_id"],
        "workflow_aliases": {
            "评审": {"workflow_id": flow["id"], "revision": flow["draft_revision"]},
        },
        "allow_start": True,
    }


def test_qq_workflow_enforces_role_scope_revision_and_idempotency(client, database, settings):
    flow, _ = create_flow(client)
    binding = master_binding(flow)
    preview = dispatch(database, settings, binding, "/组队 评审")
    assert "预检通过" in preview.text
    assert not dispatch(database, settings, {**binding, "mode": "agent"}, "/运行 评审").run_id
    assert not dispatch(database, settings, {**binding, "allow_start": False}, "/运行 评审").run_id
    start = dispatch(database, settings, binding, "/运行 评审")
    assert start.run_id
    assert "未找到" in dispatch(database, settings, binding, f"/查看 {start.run_id}").text
    authorized = {**binding, "owned_run_ids": [start.run_id]}
    assert "步骤" in dispatch(database, settings, authorized, f"/进度 {start.run_id}").text
    assert "已交付 0 项" in dispatch(database, settings, authorized, f"/查看 {start.run_id}").text
    assert (
        "未找到"
        in dispatch(
            database,
            settings,
            {**authorized, "project_id": "other"},
            f"/查看 {start.run_id}",
        ).text
    )
    with database.transaction() as session:
        session.get(ProjectWorkflow, flow["id"]).draft_revision += 1
    assert dispatch(database, settings, binding, "/运行 评审").run_id == start.run_id
    stale = dispatch(database, settings, binding, "/运行 评审", key="other")
    assert "版本已更新" in stale.text and not stale.run_id


async def test_qq_chat_isolates_result_and_denies_write_capable_agent(client, database, settings):
    agent = client.get("/api/agents").json()[0]
    conversation = client.post(
        "/api/conversations",
        json={
            "title": "QQ 专属会话",
            "kind": "private",
            "members": [{"agent_version_id": agent["version_id"]}],
        },
    )
    assert conversation.status_code == 201, conversation.text
    binding = {
        "mode": "agent",
        "conversation_id": conversation.json()["id"],
        "agent_version_id": agent["version_id"],
    }
    assert not dispatch(database, settings, binding, "/问 整理书单").execution_id
    binding["allow_chat"] = True
    accepted = dispatch(database, settings, binding, "/问 整理书单")
    assert accepted.execution_id
    assert (
        dispatch(database, settings, binding, "/问 整理书单").execution_id == accepted.execution_id
    )
    with database.transaction() as session:
        execution = session.get(ConversationExecution, accepted.execution_id)
        assert not execution.inputs["history"]
        assert not execution.inputs["references"]
        assert execution.inputs["context_policy"]["mode"] == "strict"
        assert execution.inputs["research"]["mode"] == "off"
        assert not execution.inputs.get("environment_connection")
        assert not execution.plan["participants"][0]["capabilities"]
        session.add(
            AgentPolicy(
                agent_id=agent["id"], config={"rules": {"agents.update": {"mode": "allow"}}}
            )
        )
    assert "管理权限" in dispatch(database, settings, binding, "/问 另一个问题").text
    assert "未找到" in dispatch(database, settings, binding, f"/结果 {accepted.execution_id}").text
    permitted = {**binding, "owned_execution_ids": [accepted.execution_id]}
    worker = Worker(database, settings)
    try:
        for _ in range(30):
            await worker.tick()
            for task in list(worker.tasks):
                await task
            result = dispatch(database, settings, permitted, f"/结果 {accepted.execution_id}")
            if result.text not in ("等待执行", "正在运行", "等待上游"):
                break
        assert "整理书单" in result.text, result.text
    finally:
        await worker.clients.close()
        await worker.attachments.close()


async def test_qq_publication_validates_delivered_frozen_role(client, database, settings):
    flow, _ = create_flow(client)
    start = dispatch(database, settings, master_binding(flow), "/运行 评审")
    params = {"project_id": flow["project_id"], "run_id": start.run_id, "node_key": "draft"}
    with database.transaction() as session:
        with pytest.raises(DomainError, match="尚未交付"):
            publication_context(session, **params, agent_version_id=None)
    run = await wait_until(
        client,
        database,
        settings,
        start.run_id,
        lambda run: find_node(run, "draft")["status"] == "succeeded",
    )
    node = find_node(run, "draft")
    with database.transaction() as session:
        publication_context(session, **params, agent_version_id=None)
        publication_context(session, **params, agent_version_id=node["agent_version_id"])
        with pytest.raises(DomainError, match="版本交付"):
            publication_context(session, **params, agent_version_id="different-version")
        with pytest.raises(DomainError, match="不属于"):
            publication_context(session, **{**params, "project_id": "other"}, agent_version_id=None)
