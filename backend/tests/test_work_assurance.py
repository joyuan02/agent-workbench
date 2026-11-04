from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from tests.test_conversations import finish, send, space
from workbench.assurance.calculations import evaluate
from workbench.assurance.runtime import validate_report
from workbench.assurance.schemas import NumericCheck, Parameter, WorkSubmission
from workbench.errors import DomainError
from workbench.runtime.models import Artifact, IssueRun
from workbench.runtime.results import ModelResult


@pytest.mark.parametrize(
    "values,expression,expected",
    [
        ([90, 5, 20], "a-b-c", "65"),
        ([65, 1.2], "a*b", "78"),
        ([90, 1.2], "a/b", "75"),
        ([65, 1.25], "a/b", "52"),
        ([55, 5, 20], "a+b+c", "80"),
        ([90, 55, 5, 20], "a-b-c-d", "10"),
        ([6, 1, 2], "a+b+c", "9"),
        ([9, 75, 120], "a*b+c", "795"),
        ([75, 1.2, 9, 120], "a*b*c+d", "930"),
        ([8, 1, 2], "a+b+c", "11"),
        ([11, 75, 120], "a*b+c", "945"),
        ([45, 0.5], "a*b", "22.5"),
    ],
)
def test_trial_and_transformed_calculations(values, expression, expected):
    parameters = [
        Parameter(key=chr(97 + i), label=chr(97 + i), value=str(v)) for i, v in enumerate(values)
    ]
    parameters.append(Parameter(key="result", label="核算结果", expression=expression))
    result = evaluate(parameters, [])
    assert Decimal(result["parameters"][-1]["computed"]) == Decimal(expected)


@pytest.mark.parametrize(
    "expression", ["__import__('os')", "a**10000000", "a[0]", "a/0", "unknown+1", "(lambda:1)()"]
)
def test_formulas_are_bounded_and_pure(expression):
    with pytest.raises(DomainError):
        evaluate(
            [
                Parameter(key="a", label="a", value="1"),
                Parameter(key="b", label="b", expression=expression),
            ],
            [],
        )


def test_units_and_dependency_recalculation():
    parameters = [
        Parameter(key="sets", label="套数", value="9", unit="套"),
        Parameter(key="price", label="单价", value="75", unit="元/套"),
        Parameter(key="total", label="总价", expression="sets*price", unit="元"),
    ]
    assert evaluate(
        parameters,
        [NumericCheck(key="same", title="一致", left="total", right="sets*price", unit="元")],
    )["checks"][0]["passed"]
    parameters[0].value = "11"
    assert evaluate(parameters, [])["parameters"][-1]["computed"] == "825"
    with pytest.raises(DomainError):
        evaluate([*parameters, Parameter(key="wrong", label="错误", expression="sets+price")], [])


def test_numeric_check_literals_use_declared_units_and_scale():
    result = evaluate(
        [Parameter(key="cost", label="费用", value="795", unit="元")],
        [NumericCheck(key="budget", title="预算", left="cost", right="900", unit="元")],
    )
    assert result["checks"][0]["passed"]
    assert result["checks"][0]["right_value"] == "900"
    result = evaluate(
        [Parameter(key="duration", label="时长", value="90", unit="分钟")],
        [NumericCheck(key="hours", title="小时预算", left="duration", right="2", unit="小时")],
    )
    assert result["checks"][0]["left_value"] == "1.5"
    assert result["checks"][0]["right_value"] == "2"
    assert result["checks"][0]["passed"]


def test_mixed_quantity_and_price_error_identifies_the_actual_relation():
    with pytest.raises(DomainError, match="核算关系 extra.*total.*price.*元/套"):
        evaluate(
            [
                Parameter(key="total", label="合计", value="795", unit="元"),
                Parameter(key="price", label="单价", value="75", unit="元/套"),
            ],
            [NumericCheck(key="extra", title="再购", left="total+price", right="900", unit="元")],
        )


def test_auto_review_cannot_silently_skip_disabled_owner_contract(client):
    item = space(client, names=("A",))
    path = f"/api/assurance/conversations/{item['id']}"
    book = client.get(path).json()["notebook"]
    book["data"].update(auto_review=True, review_agent_id=client.get("/api/agents").json()[0]["id"])
    response = client.put(path + "/notebook", json={"expected_revision": 0, "data": book["data"]})
    assert response.status_code == 409
    assert "启用工作检查" in response.text


def test_required_checks_evidence_and_owner_risk():
    request = {
        "work_contract": {
            "mode": "required",
            "checkpoints": [
                {"key": "proof", "title": "预算", "kind": "obligation", "required": True}
            ],
        },
        "work_context": {},
    }
    with pytest.raises(DomainError, match="尚不能"):
        validate_report(request, WorkSubmission(body="结论", outcome="ready"))
    with pytest.raises(DomainError, match="实际片段"):
        validate_report(
            request,
            WorkSubmission(
                body="结论",
                outcome="ready",
                checkpoints=[{"key": "proof", "status": "addressed", "evidence": "不存在的依据"}],
            ),
        )
    result = validate_report(
        request,
        WorkSubmission(
            body="费用795元",
            outcome="ready",
            checkpoints=[{"key": "proof", "status": "addressed", "evidence": "费用795元"}],
        ),
    )
    assert result["status"] == "checks_passed"
    with pytest.raises(DomainError, match="风险接受"):
        validate_report(
            request,
            WorkSubmission(
                body="风险",
                outcome="partial",
                questions=[
                    {
                        "key": "Q1",
                        "question": "实测？",
                        "status": "accepted_risk",
                        "basis": "模型建议",
                    }
                ],
            ),
        )


def test_notebook_version_conflicts_and_skill_sidecar(client):
    item = space(client, names=("A",))
    path = f"/api/assurance/conversations/{item['id']}"
    response = client.get(path)
    assert response.status_code == 200, response.text
    notebook = response.json()["notebook"]
    body = {"expected_revision": 0, "data": notebook["data"]}
    assert client.put(path + "/notebook", json=body).status_code == 200
    assert client.put(path + "/notebook", json=body).status_code == 409
    skill = client.get("/api/skills").json()[0]
    profile_path = "/api/assurance/skills/" + skill["id"]
    profile = client.get(profile_path).json()
    profile["data"]["use_when"] = "比较三个以上候选方案"
    assert (
        client.put(profile_path, json={"expected_revision": 0, "data": profile["data"]}).status_code
        == 200
    )
    assert client.get("/api/skills").json()[0]["content_hash"] == skill["content_hash"]


@pytest.mark.asyncio
async def test_work_tools_load_full_skill_and_publish_without_extra_model_turn(
    client, database, settings, monkeypatch
):
    settings.model_api_key = SecretStr("test-local-only")
    settings.model_name = "fixture-model"
    created_skill = client.post(
        "/api/skills",
        json={
            "name": "完整方法入口",
            "description": "核对预算并说明待验证项",
            "content": "预算方法说明。\n" * 1200 + "METHOD_COMPLETE_TAIL",
        },
    )
    assert created_skill.status_code == 201, created_skill.text
    method_id = created_skill.json()["id"]
    role = client.post(
        "/api/agents",
        json={
            "name": "工作检查角色",
            "config": {
                "instructions": "按依据执行",
                "sop": ["交付结果"],
                "skill_version_ids": [method_id],
                "work_contract": {
                    "mode": "required",
                    "checkpoints": [
                        {"key": "check", "title": "结果", "kind": "obligation", "required": True}
                    ],
                },
                "model": {
                    "provider": "configured",
                    "model": "fixture-model",
                    "temperature": 0,
                    "max_output_tokens": 2000,
                },
            },
        },
    )
    assert role.status_code == 201, role.text
    role = role.json()
    item = client.post(
        "/api/conversations",
        json={
            "kind": "workspace",
            "title": "契约执行",
            "members": [{"agent_version_id": role["version_id"], "alias": "A"}],
        },
    ).json()
    seen = []

    async def complete(_self, request):
        seen.append(request)
        name, arguments = (
            (
                "workbench_prepare_work",
                {
                    "approach": "验证事实再交付",
                    "skills": [{"skill_id": method_id, "use": True, "reason": "本轮需要核对预算"}],
                },
            )
            if len(seen) == 1
            else (
                "workbench_submit_work",
                {
                    "body": "已核对预算795元；并发试教仍待验证。",
                    "skill_results": [
                        {"skill_id": method_id, "status": "applied", "evidence": "已核对预算795元"}
                    ],
                    "outcome": "ready",
                    "checkpoints": [
                        {"key": "check", "status": "addressed", "evidence": "已核对预算795元"}
                    ],
                },
            )
        )
        call = {"id": f"call-{len(seen)}", "name": name, "arguments": arguments}
        return ModelResult(
            "",
            {"input_tokens": 10, "output_tokens": 20},
            "fixture",
            tool_calls=(call,),
            continuation=(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {
                                "name": name,
                                "arguments": __import__("json").dumps(arguments),
                            },
                        }
                    ],
                },
            ),
        )

    monkeypatch.setattr("workbench.runtime.providers.ConfiguredProvider.complete", complete)
    execution = send(client, item, "执行本任务")
    await finish(database, settings, [execution["id"]])
    current = client.get(f"/api/conversations/{item['id']}").json()
    assert current["executions"][0]["status"] == "succeeded", current["executions"][0]
    assert len(seen) == 2
    assert not any("METHOD_COMPLETE_TAIL" in str(m.get("content", "")) for m in seen[0]["messages"])
    assert any(
        m.get("role") == "tool" and "METHOD_COMPLETE_TAIL" in str(m.get("content", ""))
        for m in seen[1]["messages"]
    )
    report = client.get(f"/api/assurance/conversations/{item['id']}").json()
    assert report["executions"][0]["steps"][0]["validation"]["status"] == "checks_passed"


@pytest.mark.asyncio
async def test_original_reanalysis_preserves_sources_and_formal_lineage(client, database, settings):
    source = space(client, names=("A",))
    first = send(client, source, "源材料")
    await finish(database, settings, [first["id"]])
    source_result = client.get(f"/api/conversations/{source['id']}").json()
    message = next(m for m in source_result["messages"] if m["artifact_id"])
    target = space(client, names=("B",))
    original = send(
        client, target, "核查原材料", message_ids=[message["id"]], context_mode="independent"
    )
    await finish(database, settings, [original["id"]])
    with database.transaction() as db:
        run = db.scalar(select(IssueRun).where(IssueRun.conversation_id == target["id"]))
        artifact = db.scalar(select(Artifact).where(Artifact.issue_run_id == run.id))
        assert message["artifact_id"] in artifact.input_refs
    response = client.post(
        f"/api/assurance/conversations/{target['id']}/reanalyze",
        json={"execution_id": original["id"], "mode": "original"},
        headers={"Idempotency-Key": "original"},
    )
    assert response.status_code == 202, response.text
    with database.transaction() as db:
        from workbench.conversations.models import ConversationExecution

        replay = db.get(ConversationExecution, response.json()["id"])
        assert replay.inputs["references"][0]["id"] == message["id"]
        assert replay.inputs["history"] == []
    duplicate = client.post(
        f"/api/assurance/conversations/{target['id']}/reanalyze",
        json={"execution_id": original["id"], "mode": "original"},
        headers={"Idempotency-Key": "original"},
    )
    assert duplicate.json()["id"] == response.json()["id"]
