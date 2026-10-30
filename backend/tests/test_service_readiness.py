import pytest


def connection(client):
    response = client.post(
        "/api/service-connections",
        json={"name": "自制 Tavily 配置", "provider": "tavily", "api_key": "test-only-no-real-key"},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_saved_and_tested_are_distinct_and_revision_changes_clear_result(client, monkeypatch):
    item = connection(client)
    assert item["last_test"] == {}

    async def fake(*_args, **_kwargs):
        return {"results": [], "usage": {"credits": 1}}

    monkeypatch.setattr("workbench.resources.research.tavily_request", fake)
    checked = client.post(f"/api/service-connections/{item['id']}/test", json={})
    assert checked.status_code == 200, checked.text
    current = next(
        i for i in client.get("/api/service-connections").json() if i["id"] == item["id"]
    )
    assert (
        current["last_test"]["state"] == "connected"
        and current["last_test"]["revision"] == item["revision"]
    )
    assert "api_key" not in current and current["has_credential"]
    updated = client.patch(
        f"/api/service-connections/{item['id']}",
        json={
            "name": "修改后的配置",
            "provider": "tavily",
            "config": {"timeout_seconds": 40},
            "expected_revision": item["revision"],
        },
    )
    assert (
        updated.status_code == 200
        and updated.json()["last_test"] == {}
        and updated.json()["has_credential"]
    )


def test_failed_search_test_is_persisted_without_secret_or_query_body(client, monkeypatch):
    from workbench.errors import DomainError

    item = connection(client)

    async def fake(*_args, **_kwargs):
        raise DomainError("web_timeout", "本机测试超时")

    monkeypatch.setattr("workbench.resources.research.tavily_request", fake)
    assert client.post(f"/api/service-connections/{item['id']}/test", json={}).status_code >= 400
    current = next(
        i for i in client.get("/api/service-connections").json() if i["id"] == item["id"]
    )
    assert (
        current["last_test"]["state"] == "failed" and current["last_test"]["code"] == "web_timeout"
    )
    assert "test-only-no-real-key" not in str(current)


def test_test_result_for_changed_connection_is_not_recorded(client, database, monkeypatch):
    from workbench.resources.models import ServiceConnection

    item = connection(client)

    async def fake(*_args, **_kwargs):
        with database.transaction() as session:
            session.get(ServiceConnection, item["id"]).revision += 1
        return {"results": []}

    monkeypatch.setattr("workbench.resources.research.tavily_request", fake)
    assert client.post(f"/api/service-connections/{item['id']}/test", json={}).status_code == 409
    current = next(
        i for i in client.get("/api/service-connections").json() if i["id"] == item["id"]
    )
    assert current["last_test"] == {}
