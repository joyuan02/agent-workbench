"""Optional native exact counting; never invoked by opening a selector."""

from workbench.channels.profiles import resolve_profile
from workbench.channels.requests import input_payload
from workbench.errors import DomainError


async def preflight(client, config, headers, payload, profile=None):
    from workbench.runtime.context_budget import token_measure

    measurement = token_measure(payload)
    profile = profile or resolve_profile(config, payload["model"])
    if config.count_input_tokens:
        if config.protocol != "responses" or profile.get("token_counting") != "openai_count":
            raise DomainError(
                "token_counter_unconfigured", "精确计数需要当前 Responses 模型档案配置 openai_count"
            )
        response = await client.post(
            config.base_url + "/responses/input_tokens",
            headers=headers,
            json=input_payload(payload),
        )
        if response.status_code != 200:
            raise DomainError(
                "token_counter_failed",
                "原生输入计数失败；未发送生成请求",
                details={"request_sent": False},
            )
        count = response.json().get("input_tokens")
        if type(count) is not int or count < 0:
            raise DomainError("token_counter_protocol", "输入计数响应无效")
        measurement = {
            "method": "provider-input-tokens",
            "exact": True,
            "count": count,
            "bytes": measurement["bytes"],
        }
    window = profile.get("context_tokens")
    target = payload.get(
        "max_output_tokens", payload.get("max_completion_tokens", payload.get("max_tokens", 0))
    )
    required = measurement.get("count", measurement.get("lower_bound", 0)) + target + 256
    if window and required > window:
        raise DomainError(
            "context_budget",
            "完整原生请求与输出预留超过模型容量；原文未被删减",
            details={"measurement": measurement, "request_sent": False},
        )
    return measurement
