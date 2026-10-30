import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import call_result, final, grant, private, role, send
from workbench.capabilities.models import CapabilityOperation
from workbench.errors import DomainError
from workbench.resources.programs import DataProgram, ProgramArgs
from workbench.runtime.providers import DemoProvider


@pytest.mark.asyncio
async def test_bounded_program_filters_and_aggregates_without_host_access():
    result = await DataProgram(
        ProgramArgs(
            code="total = 0\nfor x in data['values']:\n    if x > 2:\n        total = total + x\n{'sum':total, 'n':len(data['values'])}",
            data={"values": [1, 2, 3, 4]},
        )
    ).run()
    assert result["result"] == {"sum": 7, "n": 4}
    assert result["filesystem"] is False and result["host_calls"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "data.__class__",
        "open('/etc/passwd')",
        "while True: pass",
        "[0] * 100000000",
        "2 ** 100000",
        "for data in [1]:\n    1",
        "for x in range(1000):\n    for y in range(1000):\n        1",
    ],
)
async def test_program_rejects_unbounded_or_host_language_operations(code):
    with pytest.raises(DomainError):
        await DataProgram(ProgramArgs(code=code)).run()


@pytest.mark.asyncio
async def test_program_host_budget_is_bounded():
    calls = []

    async def host(name, args, index):
        calls.append(index)
        return {"status": "applied"}

    with pytest.raises(DomainError, match="8"):
        await DataProgram(
            ProgramArgs(
                code="for i in range(9):\n    calculate({'expression':'1+1'})",
                allowed_functions=["calculate"],
            ),
            host,
        ).run()
    assert calls == list(range(8))


@pytest.mark.asyncio
async def test_nested_program_calls_have_independent_authorized_receipts(
    client, database, settings, monkeypatch
):
    agent = role(client, capabilities=["compute.program", "calculate"])
    grant(client, agent, ["compute.program", "calculate"])
    item = private(client, agent)

    async def complete(_self, request):
        if request["messages"][-1].get("role") == "tool":
            return final("结果42，嵌套计算已记录独立回执。")
        return call_result(
            "cap_compute_program",
            {
                "code": "r = calculate({'expression':'6*7'})\nr['result']",
                "allowed_functions": ["calculate"],
            },
        )

    monkeypatch.setattr(DemoProvider, "complete", complete)
    assert send(client, item).status_code == 202
    await pump(database, settings)
    with database.transaction() as db:
        rows = list(db.scalars(select(CapabilityOperation)))
        assert len(rows) == 2 and all(o.status == "applied" for o in rows)
        parent = next(o for o in rows if o.capability_id == "compute.program")
        child = next(o for o in rows if o.capability_id == "calculate")
        assert child.parent_operation_id == parent.id
        assert parent.result["result"] == "42"
