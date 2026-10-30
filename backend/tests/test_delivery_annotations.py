import pytest

from tests.test_conversations import finish, send, space
from tests.test_task_stages import detail
from workbench.errors import DomainError
from workbench.runtime.calculation import calculate


@pytest.mark.parametrize(
    "expression", ["__import__('os')", "2**999", "1/0", "1e999", "[1]*100", "9" * 50]
)
def test_arithmetic_rejects_code_and_unbounded_values(expression):
    with pytest.raises(DomainError):
        calculate(expression)


@pytest.mark.asyncio
async def test_labels_preserve_provenance_and_arithmetic_is_not_semantic_proof(
    client, database, settings
):
    item = space(client, names=("A",))
    ex = send(client, item, "计算留存人数")
    await finish(database, settings, [ex["id"]])
    m = next(m for m in detail(client, item)["messages"] if m["artifact_id"])
    url = "/api/artifacts/" + m["artifact_id"] + "/annotations"
    response = client.post(
        url,
        json={
            "kind": "calculation",
            "text": "注册未留存15人",
            "basis": "20人注册、5人留存；是否同一队列仍待核对",
            "expression": "20-5",
        },
    )
    assert response.status_code == 201, response.text
    row = response.json()
    assert row["calculation"]["result"] == "15" and row["verification"] == "arithmetic_only"
    assumption = client.post(
        url,
        json={
            "kind": "assumption",
            "text": "所有未回复者都无需求",
            "basis": "待访谈，不能据不回复推出",
        },
    ).json()
    assert assumption["verification"] == "user_label_not_verified"
    assert len(client.get(url).json()) == 2
    assert client.get("/api/artifacts/not-found/annotations").status_code == 404
