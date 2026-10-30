"""Preserve semantic units. Never turn a heuristic keyword match into a fidelity claim."""

import json
from copy import deepcopy

from workbench.common import fingerprint
from workbench.errors import DomainError
from workbench.policies import MAX_REQUEST_BYTES


def token_measure(value):
    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    size = len(serialized.encode("utf-8"))
    images = 0

    def text_only(item):
        nonlocal images
        if isinstance(item, list):
            return [text_only(part) for part in item]
        if isinstance(item, dict):
            if item.get("type") in ("input_image", "image_url"):
                images += 1
                return {"type": item["type"], "image_tokens": "unknown"}
            return {key: text_only(part) for key, part in item.items()}
        return item

    measured = json.dumps(text_only(value), ensure_ascii=False, separators=(",", ":"))
    text_size = len(measured.encode("utf-8"))
    # No generic tokenizer is exact for arbitrary deployments or native tool schemas.
    return {
        "method": "unicode-byte-estimate",
        "exact": False,
        "estimate": max(1, (text_size + 2) // 3),
        "lower_bound": max(1, len(measured) // 12),
        "upper_bound": text_size + 256,
        "bytes": size,
        **(
            {"image_count": images, "image_tokens": None, "scope": "text_only_image_tokens_unknown"}
            if images
            else {}
        ),
    }


def estimate(value):
    return token_measure(value)["estimate"]


def limits(request):
    effective = request.get("effective_runtime") or {}
    profile = effective.get("profile") or {}
    raw = (request.get("channel") or {}).get("effective_config") or (
        request.get("channel") or {}
    ).get("config", {})
    window = profile.get("context_tokens") or raw.get("context_window_tokens")
    target = effective.get("effective_output_tokens", request["model_spec"]["max_output_tokens"])
    reserve = 256
    return window, window - target - reserve if window else None


def select_context(request):
    result = deepcopy(request)
    before = estimate({"messages": result["messages"], "tools": result.get("tools", [])})
    report = {
        "strategy": "whole-source-preservation",
        "before_tokens_estimate": before,
        "estimated": True,
        "semantic_compression": False,
        "removed_duplicates": [],
        "extractions": [],
        "quality_gate": "originals_preserved",
        "policy_version": 2,
    }
    # Only repeated copies of the *same immutable source* are removable. Identical
    # wording in separate turns may be a reaffirmation or a changed interpretation.
    for message in result["messages"]:
        if not isinstance(message.get("content"), str):
            continue
        try:
            payload = json.loads(message["content"])
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict) or not isinstance(
            payload.get("discussion_snapshot"), list
        ):
            continue
        seen = set()
        history = []
        for entry in payload["discussion_snapshot"]:
            key = (
                entry.get("id"),
                entry.get("content_hash") or fingerprint(entry.get("content", "")),
            )
            if key[0] and key in seen:
                report["removed_duplicates"].append(key[0])
            else:
                history.append(entry)
                seen.add(key)
        payload["discussion_snapshot"] = history
        message["content"] = json.dumps(payload, ensure_ascii=False)
    result["context_report"] = report
    return result


def enforce_budget(request):
    window, available = limits(request)
    measurement = token_measure(
        {"messages": request["messages"], "tools": request.get("tools", [])}
    )
    report = request.setdefault("context_report", {})
    report.update(
        window_tokens=window,
        input_budget_estimate=available,
        measurement=measurement,
        after_tools_tokens_estimate=measurement["estimate"],
        after_tokens_estimate=measurement["estimate"],
        uncertainty="原生请求在发送前校验；估算不会触发删减原文",
        platform_request_limit_bytes=MAX_REQUEST_BYTES,
    )
    if measurement["bytes"] > MAX_REQUEST_BYTES:
        raise DomainError(
            "request_resource_limit",
            "完整请求超过平台资源上限；原文已保留",
            details={"context_report": report},
        )
    if available is not None and (available <= 0 or measurement["lower_bound"] > available):
        raise DomainError(
            "context_budget",
            "完整输入与输出预留无法放入已配置模型容量；请减少引用或调整输出目标，原文未压缩",
            details={"context_report": report},
        )
    report["near_limit"] = available is not None and measurement["upper_bound"] > available
    return request
