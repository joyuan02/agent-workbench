"""Moonshot Chat Completions parameters; reasoning is replayed only inside its own tool turn."""

from workbench.errors import DomainError


def apply_parameters(payload, config, model):
    key = model.lower()
    if key.startswith("kimi-k3"):
        if config.enable_thinking is False:
            raise DomainError(
                "kimi_thinking_required", "Kimi K3 始终思考；请将思考模式设为默认或开启"
            )
        if config.reasoning_effort:
            payload["reasoning_effort"] = config.reasoning_effort
    elif key.startswith("kimi-k2.7") or "thinking" in key:
        if config.enable_thinking is False:
            raise DomainError("kimi_thinking_required", "所选 Kimi 模型始终思考，不能关闭思考模式")
        if config.reasoning_effort:
            raise DomainError("kimi_parameter", "reasoning_effort 仅支持 Kimi K3")
    else:
        if config.enable_thinking is not None and key.startswith(("kimi-k2.5", "kimi-k2.6")):
            payload["thinking"] = {"type": "enabled" if config.enable_thinking else "disabled"}
        if config.reasoning_effort:
            raise DomainError("kimi_parameter", "reasoning_effort 仅支持 Kimi K3")
    # Omit sampling overrides: recent Kimi models use fixed sampling parameters.
