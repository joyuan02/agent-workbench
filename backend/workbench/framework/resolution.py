"""Deterministic execution overrides. Defaults stay reusable; history stays immutable."""

from copy import deepcopy

from pydantic import Field

from workbench.common import StrictModel
from workbench.policies import MAX_GENERATION_TOKENS


class ExecutionOptions(StrictModel):
    channel_id: str | None = Field(default=None, min_length=1, max_length=36)
    model: str | None = Field(default=None, min_length=1, max_length=150)
    max_output_tokens: int | None = Field(default=None, ge=100, le=MAX_GENERATION_TOKENS)
    add_skill_ids: list[str] = Field(default_factory=list, max_length=12)
    exclude_skill_ids: list[str] = Field(default_factory=list, max_length=12)
    capability_ids: list[str] | None = Field(default=None, max_length=30)


def resolve(base, layers):
    config = deepcopy(base)
    report = {
        "version": 1,
        "model_source": "agent",
        "skill_changes": [],
        "capability_source": "agent",
    }
    config.setdefault("capability_ids", [])
    enabled_capabilities = set(config["capability_ids"])
    for source, raw in layers:
        option = ExecutionOptions.model_validate(raw or {})
        if option.channel_id:
            if config["model"]["provider"] != "channel":
                config["model"].update(driver_version=None, driver_options={})
            config["model"].update(provider="channel", channel_id=option.channel_id, model="")
            report["model_source"] = source
        if option.model is not None:
            config["model"]["model"] = option.model
            report["model_source"] = source
        if option.max_output_tokens is not None:
            config["model"]["max_output_tokens"] = option.max_output_tokens
        excluded = set(option.exclude_skill_ids)
        config["skill_version_ids"] = list(
            dict.fromkeys(
                s
                for s in [*config["skill_version_ids"], *option.add_skill_ids]
                if s not in excluded
            )
        )
        if option.add_skill_ids or option.exclude_skill_ids:
            report["skill_changes"].append(
                {"source": source, "add": option.add_skill_ids, "exclude": option.exclude_skill_ids}
            )
        if option.capability_ids is not None:
            extra = set(option.capability_ids) - enabled_capabilities
            if extra:
                from workbench.errors import DomainError

                raise DomainError(
                    "capability_forbidden",
                    "本次功能选择超出智能体已启用范围，请在智能体页面设置："
                    + "、".join(sorted(extra)),
                    403,
                )
            config["capability_ids"] = list(dict.fromkeys(option.capability_ids))
            report["capability_source"] = source
    if len(config["skill_version_ids"]) > 12:
        from workbench.errors import DomainError

        raise DomainError("skill_limit", "本次组合的 Skill 超过 12 个，请减少选择")
    return config, report
