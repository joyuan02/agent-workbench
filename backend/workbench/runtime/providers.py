import asyncio

from workbench.channels.schemas import ConnectionConfig
from workbench.channels.service import resolve_connection
from workbench.channels.transport import generate_text
from workbench.common import fingerprint
from workbench.config import Settings
from workbench.db import Database
from workbench.errors import DomainError
from workbench.runtime.results import ModelResult


class DemoProvider:
    async def complete(self, request: dict) -> ModelResult:
        await asyncio.sleep(0.25)
        phase = request["phase"]
        if phase == "conversation":
            return ModelResult(
                f"**{request['actor_name']} · 演示回复**\n\n"
                f"收到：{request['goal']}\n\n"
                f"本步骤读取了 {len(request['input_ids'])} 份指定成果。"
                "演示运行时仅验证消息与接力；需要实际分析时，请为成员选择模型 API。",
                {"input_tokens": None, "output_tokens": None},
                "demo",
            )
        if phase == "gate":
            return ModelResult('{"proceed":false,"reason":"演示模型不能判断真实条件"}', {}, "demo")
        if phase == "review":
            body = (
                "## 审查意见\n\n"
                "- F-01：当前为演示输出，未取得外部证据，不能验证方案效果。\n"
                "- F-02：正式执行前需补齐衡量指标、适用条件与失败边界。\n"
                "- 处理建议：逐项回应，保留待验证项；演示系统不判断实际方案正确性。"
            )
        elif phase in ("revise", "synthesis"):
            body = (
                "## 阶段结论\n\n已按流程读取本阶段明确授权的成果，形成演示性汇总。\n\n"
                "## 议题处理\n\n"
                "- F-01：待验证。当前没有真实检索或模型研究。\n"
                "- F-02：保留。需在真实任务中确定评价指标与验证方式。\n\n"
                "## 下一步\n\n配置真实模型后创建新执行，重新完成分析与审查。"
            )
        else:
            body = (
                "## 工作草案\n\n"
                "1. 明确目标、约束和可检查的交付要求。\n"
                "2. 整理候选方案，将已知材料与假设分开。\n"
                "3. 在后续评审中处理风险，并为未证实主张设计验证。\n\n"
                "## 尚未完成的验证\n\n未开展真实研究、检索或现实效果验证。"
            )
        content = (
            f"# {request['actor_name']} · {phase}\n\n"
            "> 演示模式：未调用真实模型。以下用于验证执行、隔离与成果版本，不构成任务分析结论。\n\n"
            f"**本次目标**：{request['goal']}\n\n{body}\n\n"
            f"本阶段显式输入成果数：{len(request['input_ids'])}。"
        )
        return ModelResult(content, {"input_tokens": None, "output_tokens": None}, "demo")


class ConfiguredProvider:
    def __init__(self, settings: Settings, database: Database | None = None):
        self.settings = settings
        self.database = database

    async def complete(self, request: dict) -> ModelResult:
        if not self.settings.live_ready:
            raise DomainError("model_not_configured", "尚未配置真实模型")
        expected_endpoint = request.get("endpoint_fingerprint")
        if expected_endpoint and expected_endpoint != fingerprint(
            self.settings.model_base_url.rstrip("/")
        ):
            raise DomainError("model_configuration_changed", "模型连接已变化，请使用新执行", 409)
        spec = request["model_spec"]
        config = (
            ConnectionConfig.model_validate(request["configured_connection"])
            if request.get("configured_connection")
            else ConnectionConfig(
                base_url=self.settings.model_base_url,
                default_model=self.settings.model_name,
                timeout_seconds=self.settings.model_timeout_seconds,
            )
        )
        from contextlib import nullcontext

        from workbench.channels.gate import admit

        admission = (
            admit(
                self.database,
                config,
                self.settings.model_api_key.get_secret_value(),
                request.get("_on_stream"),
            )
            if self.database is not None
            else nullcontext()
        )
        async with admission:
            from workbench.attachments.context import media_messages

            if request.get("attachment_media") and request.get("_on_stream"):
                await request["_on_stream"](
                    {"kind": "connecting", "elapsed": 0, "request_sent": False}
                )
            messages, media_receipts = media_messages(
                request, self.database, self.settings, config, with_receipts=True
            )
            if media_receipts and request.get("_on_stream"):
                await request["_on_stream"](
                    {"kind": "connecting", "elapsed": 0, "media_inputs": media_receipts}
                )
            result = await generate_text(
                config,
                self.settings.model_api_key.get_secret_value(),
                messages,
                spec["model"] or self.settings.model_name,
                spec["temperature"],
                spec["max_output_tokens"],
                request.get("tools"),
                profile=(request.get("effective_runtime") or {}).get("profile"),
                **({"observer": request["_on_stream"]} if request.get("_on_stream") else {}),
            )
        return ModelResult(
            result.content,
            result.usage,
            "configured",
            result.tool_calls,
            result.continuation,
            result.protocol,
            {**result.diagnostics, **({"media_inputs": media_receipts} if media_receipts else {})},
        )


class ChannelProvider:
    def __init__(self, settings: Settings, database: Database):
        self.settings = settings
        self.database = database

    async def complete(self, request: dict) -> ModelResult:
        snapshot = request.get("channel")
        if not snapshot or snapshot["id"] != request["model_spec"]["channel_id"]:
            raise DomainError("channel_snapshot_invalid", "缺少执行通道快照", 409)
        with self.database.transaction() as session:
            connection = resolve_connection(session, snapshot, self.settings)
        spec = request["model_spec"]
        from workbench.channels.gate import admit

        async with admit(
            self.database, connection.config, connection.api_key, request.get("_on_stream")
        ):
            from workbench.attachments.context import media_messages

            if request.get("attachment_media") and request.get("_on_stream"):
                await request["_on_stream"](
                    {"kind": "connecting", "elapsed": 0, "request_sent": False}
                )
            messages, media_receipts = media_messages(
                request, self.database, self.settings, connection.config, with_receipts=True
            )
            if media_receipts and request.get("_on_stream"):
                await request["_on_stream"](
                    {"kind": "connecting", "elapsed": 0, "media_inputs": media_receipts}
                )
            result = await generate_text(
                connection.config,
                connection.api_key,
                messages,
                spec["model"] or connection.config.default_model,
                spec["temperature"],
                spec["max_output_tokens"],
                request.get("tools"),
                profile=(request.get("effective_runtime") or {}).get("profile"),
                **({"observer": request["_on_stream"]} if request.get("_on_stream") else {}),
            )
        return ModelResult(
            result.content,
            result.usage,
            "channel",
            result.tool_calls,
            result.continuation,
            result.protocol,
            {**result.diagnostics, **({"media_inputs": media_receipts} if media_receipts else {})},
        )


def provider_for(settings: Settings, spec: dict, database: Database | None = None):
    from workbench.framework.drivers import drivers

    driver = drivers.get(spec["provider"], spec.get("driver_version"))
    return driver.factory(settings, database)


def _freeze_native(model, channel, settings):
    from workbench.channels.profiles import freeze_effective

    raw = (
        channel["effective_config"]
        if channel
        else ConnectionConfig(
            base_url=settings.model_base_url,
            default_model=settings.model_name,
            timeout_seconds=settings.model_timeout_seconds,
        ).model_dump()
    )
    return {
        "effective_runtime": freeze_effective(raw, model["model"], model["max_output_tokens"]),
        "configured_connection": raw if not channel else None,
    }


def _channel_factory(settings, database):
    if database is None:
        raise DomainError("database_required", "通道执行需要持久存储")
    return ChannelProvider(settings, database)


from workbench.framework.drivers import RuntimeDriver, register_driver  # noqa: E402

register_driver(
    RuntimeDriver(
        "demo",
        "1",
        "演示模型",
        "model",
        lambda _s, _d: DemoProvider(),
        lambda _m, _c, _s: {"effective_runtime": None, "configured_connection": None},
    )
)
register_driver(
    RuntimeDriver("configured", "1", "环境变量模型", "model", ConfiguredProvider, _freeze_native)
)
register_driver(
    RuntimeDriver("channel", "1", "模型通道", "model", _channel_factory, _freeze_native)
)

from workbench.resources.agent_driver import install as install_agent_driver  # noqa: E402

install_agent_driver()
