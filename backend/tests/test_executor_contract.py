import hashlib
import json

import pytest
from sqlalchemy import select

from tests.conftest import pump
from tests.test_framework import private, send
from tests.test_skill_imports import archive, upload
from workbench.errors import DomainError
from workbench.runtime.models import Artifact, IssueRun, StepAttempt


@pytest.mark.asyncio
async def test_complete_agent_receives_role_sop_full_skill_files_and_exports_real_files(
    client, database, settings, monkeypatch
):
    skill = upload(
        client,
        {
            "coding.zip": archive(
                {
                    "coding/SKILL.md": b"---\nname: fixture-method\ndescription: bounded fixture\n---\n# Follow method",
                    "coding/references/guide.md": b"REFERENCE-FULL",
                    "coding/assets/data.bin": b"\x00\xff\x01",
                }
            )
        },
    ).json()["skills"][0]
    connection = client.post(
        "/api/service-connections",
        json={
            "name": "fixture gateway",
            "provider": "sandbox-gateway",
            "config": {"base_url": "http://127.0.0.1:8091"},
            "api_key": "gateway-fixture-key",
        },
    ).json()
    response = client.post(
        "/api/agents",
        json={
            "name": "任意编码成员",
            "config": {
                "instructions": "ROLE-FROZEN",
                "sop": ["SOP-FROZEN"],
                "skill_version_ids": [skill["id"]],
                "model": {
                    "provider": "sandbox-agent",
                    "model": "chosen-model",
                    "driver_options": {"agent_profile": "my-codex"},
                },
            },
        },
    )
    assert response.status_code == 201, response.text
    item = private(client, response.json())
    files, calls = {}, []

    def payload(path, content, encoding="utf-8"):
        import base64

        data = content.encode() if encoding == "utf-8" else base64.b64decode(content)
        return {
            "path": path,
            "content": content,
            "encoding": encoding,
            "hash": hashlib.sha256(data).hexdigest(),
        }

    async def gateway(config, key, method, path, *, body=None, params=None):
        calls.append((method, path, body))
        assert key == "gateway-fixture-key"
        if path == "/health":
            return {
                "protocol": "workbench-sandbox/1",
                "isolation_ready": True,
                "agent_profiles": [{"id": "my-codex", "kind": "codex-cli"}],
            }
        if path == "/sessions":
            return {"session_id": body["session_id"]}
        if path.endswith("/files"):
            if method == "GET":
                if params["path"] not in files:
                    raise DomainError(
                        "gateway_error",
                        "missing",
                        404,
                        details={"remote_code": "sandbox_file_limit"},
                    )
                return files[params["path"]]
            files[body["path"]] = payload(body["path"], body["content"], body["encoding"])
            return files[body["path"]]
        assert path.endswith("/commands") and body["model"] == "chosen-model"
        assert "ROLE-FROZEN" in body["stdin"] and "SOP-FROZEN" in body["stdin"]
        assert any(f["content"] == "REFERENCE-FULL" for f in files.values())
        assert any(f["encoding"] == "base64" for f in files.values())
        files["main.py"] = payload("main.py", "print(42)\n")
        return {
            "status": "succeeded",
            "exit_code": 0,
            "stdout": "\n".join(
                [
                    json.dumps(
                        {
                            "type": "item.completed",
                            "item": {
                                "type": "agent_message",
                                "text": "实现已写入 main.py；实际命令退出信息保留，仍需审查业务目标。"
                                * 4,
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "type": "turn.completed",
                            "usage": {"input_tokens": 20, "output_tokens": 15},
                        }
                    ),
                ]
            ),
            "files": [{"path": "main.py", "hash": files["main.py"]["hash"]}],
            "workspace_hash": "fixture-workspace",
            "profile_hash": "fixture-profile",
        }

    monkeypatch.setattr("workbench.resources.gateway.gateway_request", gateway)
    monkeypatch.setattr("workbench.resources.agent_driver.gateway_request", gateway)
    result = send(client, item, environment={"connection_id": connection["id"]})
    assert result.status_code == 202, result.text
    await pump(database, settings)
    with database.transaction() as db:
        run = db.scalar(select(IssueRun))
        assert run.status == "succeeded", run.error
        artifact = db.scalar(select(Artifact))
        assert artifact.validation["files"][0]["path"] == "main.py"
        attempt = db.scalar(select(StepAttempt))
        assert attempt.tool_response["diagnostics"]["token_limit_enforced"] is False
        identity = artifact.id
    downloaded = client.get("/api/artifacts/" + identity + "/files/0")
    assert downloaded.content == b"print(42)\n"
    assert len([c for c in calls if c[1].endswith("/commands")]) == 1


def test_deepseek_uses_native_thinking_parameter_and_preserves_reasoning_continuation():
    from workbench.channels.requests import build_payload
    from workbench.channels.schemas import ConnectionConfig

    config = ConnectionConfig(
        vendor="deepseek",
        base_url="https://api.deepseek.com",
        default_model="deepseek-flash",
        enable_thinking=True,
        reasoning_effort="high",
    )
    messages = [
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "opaque-vendor-state",
            "tool_calls": [
                {"id": "t", "type": "function", "function": {"name": "tool", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "t", "content": "42"},
    ]
    payload = build_payload(config, messages, "deepseek-flash", 0.3, 4000)
    assert payload["thinking"] == {"type": "enabled"} and "enable_thinking" not in payload
    assert payload["messages"][0]["reasoning_content"] == "opaque-vendor-state"
    assert payload["reasoning_effort"] == "high" and "temperature" not in payload
