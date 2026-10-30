import time
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from workbench.api import database, session, settings
from workbench.channels import service
from workbench.channels.models import ChannelVersion
from workbench.channels.schemas import ChannelCreate, ChannelPublish, ChannelTest
from workbench.channels.transport import generate_text
from workbench.common import now
from workbench.config import Settings
from workbench.db import Database
from workbench.errors import Conflict, DomainError

router = APIRouter(tags=["channels"])
SessionDep = Annotated[Session, Depends(session, scope="function")]
SettingsDep = Annotated[Settings, Depends(settings)]
DatabaseDep = Annotated[Database, Depends(database)]


@router.get("/runtime-adapters")
def runtime_adapters():
    import workbench.runtime.providers  # noqa: F401
    from workbench.channels.adapters import transports
    from workbench.framework.drivers import drivers

    return {
        "model_transports": [
            a.describe() for p in transports.values() for a in transports.versions(p.id)
        ],
        "execution_drivers": [d.describe() for d in drivers.values()],
        "connection_kinds": ["model", "agent_executor", "environment"],
    }


@router.get("/channels")
def list_channels(db: SessionDep):
    return service.list_channels(db)


@router.post("/channels", status_code=201)
def create_channel(data: ChannelCreate, db: SessionDep, config: SettingsDep):
    return service.create_channel(db, data, config)


@router.post("/channels/{channel_id}/versions", status_code=201)
def publish_channel(channel_id: str, data: ChannelPublish, db: SessionDep, config: SettingsDep):
    return service.publish_channel(db, channel_id, data, config)


@router.post("/channels/{channel_id}/test")
async def test_channel(channel_id: str, data: ChannelTest, db: DatabaseDep, config: SettingsDep):
    # Release the database transaction before waiting for a remote service.
    with db.transaction() as transaction:
        snapshot = service.snapshot_channel(transaction, channel_id)
        if snapshot["revision"] != data.expected_revision:
            raise Conflict("通道已变化，请刷新后再测试")
        connection = service.resolve_connection(transaction, snapshot, config)
    if data.feature == "streaming" and not connection.config.streaming:
        raise DomainError("streaming_disabled", "当前配置已关闭流式，请先开启后再测试")
    started = time.monotonic()
    result = {"ok": True, "code": "connected", "message": "连接成功，已收到完整文本响应"}
    try:
        from workbench.channels.gate import admit

        async with admit(db, connection.config, connection.api_key):
            completion = await generate_text(
                connection.config,
                connection.api_key,
                [
                    {
                        "role": "user",
                        "content": "Call probe_tool with {} only."
                        if data.feature == "tools"
                        else "Reply with OK only.",
                    }
                ],
                connection.config.default_model,
                0.3,
                data.max_output_tokens
                or (
                    4096
                    if connection.config.vendor == "kimi"
                    and connection.config.enable_thinking is not False
                    else 128
                ),
                [
                    {
                        "name": "probe_tool",
                        "description": "Return an empty object; this probe has no side effects.",
                        "parameters": {
                            "type": "object",
                            "properties": {},
                            "additionalProperties": False,
                        },
                    }
                ]
                if data.feature == "tools"
                else None,
            )
        if data.feature == "tools" and not completion.tool_calls:
            result = {
                "ok": False,
                "code": "tools_not_observed",
                "message": "文本连接成功；本次未观察到原生工具调用",
            }
    except DomainError as exc:
        result = {"ok": False, "code": exc.code, "message": exc.message}
        if exc.code == "provider_output_limit":
            result["message"] = "已连接并收到响应，但测试输出额度不足；尚未验证完整交付"
    result["features"] = {
        "connection": "tested"
        if result["ok"] or result["code"] == "provider_output_limit"
        else "unknown",
        data.feature: "tested" if result["ok"] else "unknown",
        "long_output": "unknown",
        "filesystem": "unavailable",
        "code_execution": "unavailable",
    }
    result.update(
        checked_at=now(),
        elapsed_ms=round((time.monotonic() - started) * 1000),
        model=connection.config.default_model,
        version_id=snapshot["version_id"],
    )
    with db.transaction() as transaction:
        version = transaction.get(ChannelVersion, snapshot["version_id"])
        version.last_test = result
    return result


@router.get("/channels/{channel_id}/model-profile")
def profile(channel_id: str, db: SessionDep, model: str = ""):
    from workbench.channels.profiles import resolve_profile

    raw = service.current_version(db, service.get_channel(db, channel_id)).config
    return resolve_profile(raw, model or raw["default_model"])
