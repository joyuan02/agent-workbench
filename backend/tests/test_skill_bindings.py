from copy import deepcopy

from workbench.catalog.models import AgentVersion


def skill(client, name="Binding method", content="# Method"):
    result = client.post("/api/skills", json={"name": name, "content": content})
    assert result.status_code == 201, result.text
    return result.json()


def agent(client, name="Binding actor", ids=None):
    result = client.post(
        "/api/agents",
        json={
            "name": name,
            "description": "Preserve this",
            "config": {
                "instructions": "Preserve instructions",
                "sop": ["Step one"],
                "skill_version_ids": ids or [],
            },
        },
    )
    assert result.status_code == 201, result.text
    return result.json()


def save(client, method, changes, key="binding-operation-test"):
    return client.put(
        f"/api/skills/{method['id']}/bindings",
        json={"expected_skill_revision": method["revision"], "changes": changes},
        headers={"Idempotency-Key": key},
    )


def change(actor, bound, **extras):
    return {
        "agent_id": actor["id"],
        "expected_revision": actor["revision"],
        "bound": bound,
        **extras,
    }


def current(client, identity):
    return next(a for a in client.get("/api/agents").json() if a["id"] == identity)


def test_binding_roundtrip_preserves_configuration_history_and_idempotency(client, database):
    method, other = skill(client), skill(client, "Other")
    actor = agent(client, ids=[other["id"]])
    original = deepcopy(actor["config"])
    response = save(client, method, [change(actor, True)])
    assert response.status_code == 200, response.text
    updated = current(client, actor["id"])
    expected = deepcopy(original)
    expected["skill_version_ids"].append(method["id"])
    assert updated["config"] == expected
    assert updated["revision"] == actor["revision"] + 1
    with database.transaction() as db:
        assert db.get(AgentVersion, actor["version_id"]).config == original
    assert save(client, method, [change(actor, True)]).json() == response.json()
    assert current(client, actor["id"])["revision"] == updated["revision"]
    assert (
        next(s for s in client.get("/api/skills").json() if s["id"] == method["id"])[
            "binding_count"
        ]
        == 1
    )
    binding = client.get(f"/api/skills/{method['id']}/bindings").json()
    assert next(a for a in binding["agents"] if a["id"] == actor["id"])["bound"]
    # The agent editing entry point uses the same latest version relationship.
    config = deepcopy(updated["config"])
    config["skill_version_ids"].remove(method["id"])
    published = client.post(
        f"/api/agents/{actor['id']}/versions",
        json={
            "name": updated["name"],
            "description": updated["description"],
            "config": config,
            "expected_revision": updated["revision"],
        },
    )
    assert published.status_code == 201, published.text
    rows = client.get(f"/api/skills/{method['id']}/bindings").json()["agents"]
    assert not next(a for a in rows if a["id"] == actor["id"])["bound"]
    assert save(client, method, [change(actor, False)]).status_code == 409


def test_batch_conflict_is_atomic_and_does_not_overwrite_an_agent_edit(client):
    method = skill(client)
    first, second = agent(client, "First"), agent(client, "Second")
    edited = client.post(
        f"/api/agents/{second['id']}/versions",
        json={
            "name": "Changed",
            "description": second["description"],
            "config": second["config"],
            "expected_revision": second["revision"],
        },
    )
    assert edited.status_code == 201
    result = save(client, method, [change(first, True), change(second, True)])
    assert result.status_code == 409
    assert current(client, first["id"])["revision"] == first["revision"]
    assert current(client, second["id"])["config"]["skill_version_ids"] == []


def test_same_name_versions_require_explicit_choice_and_replacement_keeps_other_skills(client):
    old, new, other = (
        skill(client, "Same", "# Old"),
        skill(client, "Same", "# New"),
        skill(client, "Other"),
    )
    actor = agent(client, ids=[old["id"], other["id"]])
    assert save(client, new, [change(actor, True)]).status_code == 409
    result = save(
        client, new, [change(actor, True, same_name_action="keep")], "keep-version-operation"
    )
    assert result.status_code == 200, result.text
    updated = current(client, actor["id"])
    assert set(updated["config"]["skill_version_ids"]) == {old["id"], other["id"], new["id"]}
    result = save(
        client,
        new,
        [change(updated, True, same_name_action="replace")],
        "replace-version-operation",
    )
    assert result.status_code == 200
    updated = current(client, actor["id"])
    assert updated["config"]["skill_version_ids"] == [other["id"], new["id"]]


def test_unchanged_binding_and_empty_save_do_not_publish_versions(client):
    method = skill(client)
    actor = agent(client, ids=[method["id"]])
    assert save(client, method, [change(actor, True)]).json()["changed"] == 0
    assert current(client, actor["id"])["revision"] == actor["revision"]
    assert save(client, method, [], "empty-binding-operation").json()["changed"] == 0
    assert (
        save(client, method, [change(actor, False)], "empty-binding-operation").status_code == 409
    )


def test_stale_skill_and_duplicate_agents_are_rejected(client):
    method, actor = skill(client), agent(client)
    stale = {**method, "revision": method["revision"] + 1}
    assert save(client, stale, [change(actor, True)]).status_code == 409
    assert save(client, method, [change(actor, True), change(actor, False)]).status_code == 422
    assert current(client, actor["id"])["revision"] == actor["revision"]


def test_binding_never_rewrites_queued_execution_manifests(client, database):
    from sqlalchemy import select

    from workbench.conversations.models import ConversationExecution

    method = skill(client)
    actor = agent(client)
    room = client.post(
        "/api/conversations",
        json={
            "kind": "private",
            "title": "Frozen binding",
            "members": [{"agent_version_id": actor["version_id"], "alias": "Actor"}],
        },
    ).json()
    submitted = client.post(
        f"/api/conversations/{room['id']}/messages",
        json={"content": "Review"},
        headers={"Idempotency-Key": "frozen-binding-message"},
    )
    assert submitted.status_code == 202, submitted.text
    with database.transaction() as db:
        snapshots = deepcopy(
            [(r.inputs, r.plan) for r in db.scalars(select(ConversationExecution))]
        )
    assert snapshots and "Preserve instructions" in str(snapshots)
    assert save(client, method, [change(actor, True)]).status_code == 200
    with database.transaction() as db:
        assert [(r.inputs, r.plan) for r in db.scalars(select(ConversationExecution))] == snapshots
