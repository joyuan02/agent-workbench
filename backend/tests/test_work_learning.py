from types import SimpleNamespace

from tests.test_conversations import space
from workbench.assurance.experience import freeze_experiences


def test_experience_requires_adoption_scoped_version_publish_and_can_be_withdrawn(client, database):
    task = space(client, names=("A",))
    other = space(client, names=("B",))
    role = next(a for a in client.get("/api/agents").json() if a["id"] == task["owner_agent_id"])
    path = f"/api/assurance/conversations/{task['id']}"
    book = client.get(path).json()["notebook"]["data"]
    book["experiences"] = [
        {
            "key": "E1",
            "lesson": "前后变化口径必须分别标明，不将等价表达当作计算错误",
            "basis": "人工核对65×1.2=78",
            "status": "candidate",
        }
    ]
    assert (
        client.put(path + "/notebook", json={"expected_revision": 0, "data": book}).status_code
        == 200
    )
    draft_request = {"expected_revision": 1, "agent_id": role["id"], "experience_keys": ["E1"]}
    assert client.post(path + "/improvements", json=draft_request).status_code == 409
    current = client.get(path).json()["notebook"]
    current["data"]["experiences"][0]["status"] = "adopted"
    assert (
        client.put(
            path + "/notebook", json={"expected_revision": 1, "data": current["data"]}
        ).status_code
        == 200
    )
    proposal = client.post(path + "/improvements", json={**draft_request, "expected_revision": 2})
    assert proposal.status_code == 201, proposal.text
    assert (
        next(a for a in client.get("/api/agents").json() if a["id"] == role["id"])["version_id"]
        == role["version_id"]
    )
    draft = proposal.json()
    apply = {"expected_revision": 3, "additional_sop": draft["additional_sop"]}
    published = client.post(path + f"/improvements/{draft['id']}/publish", json=apply)
    assert published.status_code == 200, published.text
    fresh = published.json()
    assert fresh["config"]["sop"] == role["config"]["sop"]
    assert len(fresh["config"]["learned_rules"]) == 1
    assert "人工核对" not in str(fresh["config"]["learned_rules"])
    with database.transaction() as db:
        own = freeze_experiences(
            db, SimpleNamespace(conversation_id=task["id"]), role["id"], fresh["config"]
        )
        unrelated = freeze_experiences(
            db, SimpleNamespace(conversation_id=other["id"]), role["id"], fresh["config"]
        )
        assert len(own) == 1 and unrelated == []
    duplicate = client.post(path + f"/improvements/{draft['id']}/publish", json=apply)
    assert duplicate.json()["version_id"] == fresh["version_id"]
    current = client.get(path).json()["notebook"]
    current["data"]["experiences"][0]["status"] = "withdrawn"
    assert (
        client.put(
            path + "/notebook",
            json={"expected_revision": current["revision"], "data": current["data"]},
        ).status_code
        == 200
    )
    with database.transaction() as db:
        assert (
            freeze_experiences(
                db, SimpleNamespace(conversation_id=task["id"]), role["id"], fresh["config"]
            )
            == []
        )
