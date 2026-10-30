"""Only execution parameter changes may continue an existing native tool lane."""

from copy import deepcopy

from workbench.common import fingerprint
from workbench.errors import Conflict


def semantic_identity(snapshot):
    config = deepcopy(snapshot["agent_config"])
    config.setdefault("delivery_checks", [])
    config.setdefault("capability_ids", [])
    model = config.pop("model")
    channel = snapshot.get("channel") or {}
    raw = channel.get("effective_config", channel.get("config", {}))
    return fingerprint(
        {
            "role": config,
            "skills": [
                (s["id"], s.get("package_hash"), s["content_hash"])
                for s in snapshot.get("skills", [])
            ],
            "model": model.get("model"),
            "provider": model["provider"],
            "driver_version": model.get("driver_version") or "1",
            "driver_options": model.get("driver_options", {}),
            "adapter_id": raw.get("adapter_id", "native-text"),
            "adapter_version": raw.get("adapter_version", "2"),
            "adapter_options": raw.get("adapter_options", {}),
            "endpoint": raw.get("base_url"),
            "protocol": raw.get("protocol"),
            "instructions": snapshot.get("responsibility"),
            "thinking": raw.get("enable_thinking"),
        }
    )


def validate_retry(previous, fresh):
    if semantic_identity(previous) != semantic_identity(fresh):
        raise Conflict(
            "模型、角色指令或 Skill 已变化，不能续接旧工具上下文。请使用新一轮；原执行和已完成操作会保留"
        )
