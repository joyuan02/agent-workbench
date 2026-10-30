import pytest
from sqlalchemy import select

from tests.test_conversations import finish, requests, resume_task, send
from tests.test_permissions import agent, change, paused, policy, space, tool_model
from workbench.catalog.models import Agent, AgentVersion, SkillVersion


def imported_skill(client):
    data = b"---\nname: original-method\ndescription: Imported method.\n---\n# Method\nORIGINAL-METHOD-CONTENT\n"
    response = client.post(
        "/api/skills/import/upload", files={"files": ("SKILL.md", data, "text/markdown")}
    )
    assert response.status_code == 201, response.text
    skill_id = response.json()["skills"][0]["id"]
    return next(s for s in client.get("/api/skills").json() if s["id"] == skill_id), data


def remove(client, kind, item_id, *, detach=False, preview=None):
    preview = preview or client.get(f"/api/{kind}/{item_id}/usage").json()
    return client.request(
        "DELETE",
        f"/api/{kind}/{item_id}",
        json={
            "expected_revision": preview["revision"],
            "impact_hash": preview["impact_hash"],
            "detach": detach,
        },
    )


def bind(client, role, ids):
    response = client.post(
        "/api/agents/" + role["id"] + "/versions",
        json={
            "name": role["name"],
            "description": role["description"],
            "expected_revision": role["revision"],
            "config": {**role["config"], "skill_version_ids": ids},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_delete_agent_preserves_queued_tasks_and_private_history(client, database, settings):
    role = agent(client, "Retired role")
    policy(client, role)
    room, private = space(client, role), space(client, role, "private")
    execution = send(client, private, "@D 保留这次任务", key="before-delete")
    preview = client.get("/api/agents/" + role["id"] + "/usage").json()
    assert preview["workspaces"] == 1 and preview["private_sessions"] == 1
    assert remove(client, "agents", role["id"], preview=preview).status_code == 200
    assert remove(client, "agents", role["id"], preview=preview).status_code == 200
    assert role["id"] not in [a["id"] for a in client.get("/api/agents").json()]
    for item in (room, private):
        assert client.get("/api/conversations/" + item["id"]).json()["members"] == []
    assert (
        client.post(
            "/api/conversations/" + room["id"] + "/members",
            json={"agent_version_id": role["version_id"]},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/agents/" + role["id"] + "/versions",
            json={"name": role["name"], "expected_revision": 1, "config": role["config"]},
        ).status_code
        == 404
    )
    await finish(database, settings, [execution["id"]])
    detail = client.get("/api/conversations/" + private["id"]).json()
    assert detail["executions"][0]["status"] == "succeeded"
    assert any(m["role"] == "assistant" for m in detail["messages"])
    assert client.get("/api/agent-versions/" + role["version_id"]).status_code == 200
    with database.transaction() as db:
        assert db.get(Agent, role["id"]).deleted_at is not None


@pytest.mark.asyncio
async def test_skill_delete_detaches_all_current_roles_but_preserves_submitted_inputs(
    client, database, settings
):
    skill, _ = imported_skill(client)
    first = bind(client, agent(client, "First"), [skill["id"]])
    second = bind(client, agent(client, "Second"), [skill["id"]])
    policy(client, first, skills=[skill["id"]])
    room = space(client, first)
    before = send(client, room, "@D Before", key="skill-before")
    preview = client.get("/api/skills/" + skill["id"] + "/usage").json()
    assert len(preview["agents"]) == 2
    assert remove(client, "skills", skill["id"], preview=preview).status_code == 409
    assert remove(client, "skills", skill["id"], detach=True, preview=preview).status_code == 200
    after = send(client, room, "@D After", key="skill-after", context_mode="independent")
    await finish(database, settings, [before["id"], after["id"]])
    assert "ORIGINAL-METHOD-CONTENT" in str(requests(database, before["id"]))
    assert "ORIGINAL-METHOD-CONTENT" not in str(requests(database, after["id"]))
    for previous in (first, second):
        current = next(a for a in client.get("/api/agents").json() if a["id"] == previous["id"])
        assert current["revision"] == previous["revision"] + 1
        assert current["config"] == {**previous["config"], "skill_version_ids": []}
    configured = client.get("/api/permissions/agents/" + first["id"]).json()
    assert configured["config"]["skill_ids"] == []
    assert skill["id"] not in [s["id"] for s in client.get("/api/skills").json()]
    file = skill["files"][0]
    assert client.get(f"/api/skills/{skill['id']}/files/{file['id']}").status_code == 200
    assert (
        client.post(
            "/api/agents",
            json={
                "name": "Invalid binding",
                "config": {"instructions": "x", "skill_version_ids": [skill["id"]]},
            },
        ).status_code
        == 404
    )


def test_rename_is_metadata_only_and_reimport_restores_without_rebinding(client):
    skill, data = imported_skill(client)
    renamed = client.patch(
        "/api/skills/" + skill["id"], json={"name": "  我的方法  ", "expected_revision": 1}
    )
    assert renamed.status_code == 200 and renamed.json()["name"] == "我的方法"
    new = renamed.json()
    for field in ("id", "content", "content_hash", "package_hash", "files", "metadata", "source"):
        assert new[field] == skill[field]
    assert (
        client.patch(
            "/api/skills/" + skill["id"], json={"name": "Stale", "expected_revision": 1}
        ).status_code
        == 409
    )
    assert (
        client.patch(
            "/api/skills/" + skill["id"], json={"name": "   ", "expected_revision": 2}
        ).status_code
        == 422
    )
    role = bind(client, agent(client), [skill["id"]])
    assert remove(client, "skills", skill["id"], detach=True).status_code == 200
    restored = client.post(
        "/api/skills/import/upload", files={"files": ("SKILL.md", data, "text/markdown")}
    ).json()
    assert restored["restored"] == 1 and restored["skills"][0]["id"] == skill["id"]
    assert restored["skills"][0]["status"] == "restored"
    assert (
        next(s for s in client.get("/api/skills").json() if s["id"] == skill["id"])["name"]
        == "我的方法"
    )
    assert (
        next(a for a in client.get("/api/agents").json() if a["id"] == role["id"])["config"][
            "skill_version_ids"
        ]
        == []
    )


def test_delete_rejects_new_bindings_since_preview(client):
    skill, _ = imported_skill(client)
    first = bind(client, agent(client, "First"), [skill["id"]])
    preview = client.get("/api/skills/" + skill["id"] + "/usage").json()
    second = bind(client, agent(client, "Second"), [skill["id"]])
    assert remove(client, "skills", skill["id"], detach=True, preview=preview).status_code == 409
    for before in (first, second):
        assert (
            next(a for a in client.get("/api/agents").json() if a["id"] == before["id"])["revision"]
            == before["revision"]
        )


def test_skill_delete_rolls_back_all_role_updates_on_failure(client, database):
    skill, _ = imported_skill(client)
    roles = [bind(client, agent(client, str(n)), [skill["id"]]) for n in range(2)]
    # Simulate a corrupt legacy binding in the last role; no earlier role may commit.
    roles.sort(key=lambda a: a["id"])
    with database.transaction() as db:
        version = db.get(AgentVersion, roles[-1]["version_id"])
        version.config = {**version.config, "skill_version_ids": [skill["id"], "missing-skill"]}
    assert remove(client, "skills", skill["id"], detach=True).status_code == 404
    with database.transaction() as db:
        assert db.get(SkillVersion, skill["id"]).deleted_at is None
        assert all(db.get(Agent, r["id"]).revision == r["revision"] for r in roles)


@pytest.mark.asyncio
@pytest.mark.parametrize("deleted", ["actor", "target", "skill"])
async def test_deletion_invalidates_pending_management_changes(
    client, database, settings, monkeypatch, deleted
):
    designer, target = agent(client), agent(client, "Target")
    skill, _ = imported_skill(client)
    if deleted == "skill":
        policy(client, designer, "ask", skills=[skill["id"]])
        args = change("Pending creation", skill_version_ids=[skill["id"]])
    else:
        policy(client, designer, "ask", target_ids=[target["id"]])
        args = {
            "reason": "Update",
            "changes": [
                {
                    "kind": "update",
                    "agent_id": target["id"],
                    "expected_revision": 1,
                    "instructions": "MUST-NOT-APPLY",
                }
            ],
        }
    tool_model(monkeypatch, args)
    execution = send(client, space(client, designer), "@D 修改", key="delete-approval")
    await paused(database, settings, execution["id"])
    kind, item = (
        ("skills", skill)
        if deleted == "skill"
        else ("agents", designer if deleted == "actor" else target)
    )
    assert remove(client, kind, item["id"]).status_code == 200
    resume_task(client, execution)
    await finish(database, settings, [execution["id"]])
    assert not client.get("/api/permissions/operations?pending=true").json()
    assert not any(a["name"] == "Pending creation" for a in client.get("/api/agents").json())
    with database.transaction() as db:
        versions = list(
            db.scalars(select(AgentVersion).where(AgentVersion.agent_id == target["id"]))
        )
        assert all(v.config["instructions"] != "MUST-NOT-APPLY" for v in versions)


def test_catalog_writes_require_owner_auth(client, settings):
    from pydantic import SecretStr

    role = agent(client)
    skill, _ = imported_skill(client)
    preview = client.get("/api/agents/" + role["id"] + "/usage").json()
    settings.api_token = SecretStr("owner-secret")
    assert remove(client, "agents", role["id"], preview=preview).status_code == 401
    assert (
        client.patch(
            "/api/skills/" + skill["id"], json={"name": "x", "expected_revision": 1}
        ).status_code
        == 401
    )
