from sqlalchemy import select

from tests.test_attachment_execution import parsed, reference, upload
from tests.test_conversations import finish, requests, send, space
from tests.test_task_stages import detail, role, task
from workbench.conversations.models import ConversationExecution
from workbench.conversations.review_notes import ReviewNote
from workbench.runtime.models import Artifact
from workbench.runtime.providers import ModelResult


def prepare(client, data, path):
    response = client.post(path + "/preview", json=data)
    assert response.status_code == 200, response.text
    return response.json()


def start(client, data, path, key="review"):
    return client.post(path, json=data, headers={"Idempotency-Key": key})


async def setup_source(client, database, settings, monkeypatch):
    async def complete(self, request):
        return ModelResult(
            "正式方案：预算为五百元，原始场地费四百元。"
            if request["actor_name"] == "方案作者"
            else "独立复核：核算剩余一百元，等候补充场地证明。 @方案作者 请复核",
            {},
            "test",
        )

    monkeypatch.setattr("workbench.runtime.providers.DemoProvider.complete", complete)
    author, reviewer = role(client, "方案作者"), role(client, "复核角色")
    project = client.post(
        "/api/projects", json={"title": "复核项目", "background": "隐藏项目背景-12345"}
    ).json()
    item = task(
        client,
        author,
        description="隐藏父任务描述-12345",
        project_id=project["id"],
        use_project_background=True,
    )
    execution = send(client, item, "隐藏父任务历史-12345")
    await finish(database, settings, [execution["id"]])
    artifact = client.get("/api/conversations/" + item["id"] + "/artifacts").json()[0]
    target = f"/api/conversations/{item['id']}/independent-reviews"
    data = {
        "artifact_id": artifact["id"],
        "agent_version_id": reviewer["version_id"],
        "instruction": "核对场地费用",
        "constraints": ["预算不超过 500 元"],
    }
    return author, reviewer, project, item, target, data


async def test_review_previews_and_delivers_only_selected_inputs(
    client, database, settings, monkeypatch
):
    _, reviewer, project, item, target, data = await setup_source(
        client, database, settings, monkeypatch
    )
    sibling = task(client, reviewer, project_id=project["id"])
    material = client.post(
        f"/api/conversations/{sibling['id']}/materials",
        json={"name": "费用清单", "content": "场地核算资料-98765"},
    ).json()
    data["material_ids"] = [material["id"]]
    attachment = await parsed(
        client,
        database,
        settings,
        upload(client, item, content="测试附件账单-4321".encode()),
    )
    data["attachment_refs"] = [reference(attachment)]
    preview = prepare(client, data, target)
    assert preview == prepare(client, data, target)  # Previews have no request-side effects.
    assert [source["kind"] for source in preview["sources"]] == [
        "artifact",
        "material",
        "attachment",
    ]
    assert preview["sources"][-1]["representation_id"] == attachment["representation"]["id"]
    assert preview["constraints"] == data["constraints"]
    assert preview["estimated_input_tokens"] > 0
    assert client.get(target).json() == []

    version = client.post(
        f"/api/agents/{reviewer['id']}/versions",
        json={
            "name": reviewer["name"],
            "description": reviewer["description"],
            "expected_revision": reviewer["revision"],
            "config": {**reviewer["config"], "instructions": "此最新版本不用于上一次复核"},
        },
    )
    assert version.status_code == 201, version.text
    before = detail(client, item)
    body = {**data, "preview_hash": preview["preview_hash"]}
    response = start(client, body, target)
    assert response.status_code == 202, response.text
    receipt = response.json()
    assert start(client, body, target).json() == receipt
    assert start(client, {**body, "instruction": "不同问题"}, target).status_code == 409
    assert receipt["review_conversation_id"] != item["id"]
    assert receipt["status"] == "queued"
    eid = receipt["execution_id"]
    with database.transaction() as db:
        execution = db.get(ConversationExecution, eid)
        assert execution.plan["participants"][0]["agent_version_id"] == reviewer["version_id"]
        assert execution.inputs["read_only_work"]
        assert not execution.plan["live_handoffs"]
        assert not execution.inputs["history"]
        assert not execution.inputs["memory"]
        assert not execution.inputs["project_background"]

    await finish(database, settings, [eid])
    [review] = client.get(target).json()
    assert review["status"] == "succeeded", review
    assert review["output_artifact_id"] and review["output_message_id"]
    after = detail(client, item)
    assert after["messages"] == before["messages"]
    assert len(after["executions"]) == len(before["executions"])
    [recorded] = requests(database, eid)
    assert "场地核算资料-98765" in str(recorded)
    assert "测试附件账单-4321" in str(recorded)
    assert "预算不超过 500 元" in str(recorded)
    assert "隐藏父任务" not in str(recorded) and "隐藏项目背景" not in str(recorded)
    assert "此最新版本不用于上一次复核" not in str(recorded)
    assert {tool["name"] for tool in recorded.get("tools", [])} <= {
        "workbench_read_context",
        "workbench_search_attachments",
    }
    with database.transaction() as db:
        assert db.scalar(select(ReviewNote.id).limit(1)) is None
        assert data["artifact_id"] in db.get(Artifact, review["output_artifact_id"]).input_refs


async def test_review_rejects_stale_self_review_and_foreign_sources(
    client, database, settings, monkeypatch
):
    author, _, _, item, target, data = await setup_source(client, database, settings, monkeypatch)
    original = prepare(client, data, target)
    changed = start(
        client,
        {**data, "preview_hash": original["preview_hash"], "instruction": "另一个问题"},
        target,
    )
    assert changed.status_code == 409 and changed.json()["code"] == "review_preview_stale"
    self_review = client.post(
        target + "/preview", json={**data, "agent_version_id": author["version_id"]}
    )
    assert (
        self_review.status_code == 409 and self_review.json()["code"] == "reviewer_not_independent"
    )
    private = space(client, "private", ("X",))
    foreign = client.post(
        f"/api/conversations/{private['id']}/materials",
        json={"name": "私聊资料", "content": "不应发送的私人材料"},
    ).json()
    external = client.post(target + "/preview", json={**data, "material_ids": [foreign["id"]]})
    assert external.status_code == 403 and external.json()["code"] == "review_source_scope"
    assert client.get(target).json() == []

    response = start(client, {**data, "preview_hash": original["preview_hash"]}, target)
    assert response.status_code == 202, response.text
    receipt = response.json()
    stopped = client.post(
        f"/api/conversation-executions/{receipt['execution_id']}/actions",
        json={"action": "cancel"},
    )
    assert stopped.status_code == 200, stopped.text
    [cancelled] = client.get(target).json()
    assert cancelled["status"] == "cancelled" and not cancelled["output_artifact_id"]
    assert len(detail(client, item)["executions"]) == 1
