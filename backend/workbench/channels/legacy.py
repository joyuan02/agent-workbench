"""Explicit v0.9 defaults for already-authorized snapshots lacking a resolver version."""

from workbench.channels.profiles import freeze_effective
from workbench.channels.schemas import ConnectionConfig


def legacy_config(raw):
    defaults = {
        "streaming": True,
        "connect_timeout_seconds": 20,
        "first_response_timeout_seconds": 180,
        "idle_timeout_seconds": 90,
        "total_timeout_seconds": 900,
        "context_window_tokens": 32768,
        "send_temperature": True,
        "stream_usage": True,
        "token_parameter": "max_tokens",
    }
    return ConnectionConfig.model_validate({**defaults, **raw}).model_dump()


def resolve_legacy_request(request):
    if request.get("effective_runtime") or request["model_spec"]["provider"] == "demo":
        return request
    channel = request.get("channel")
    if not channel:
        return request
    raw = channel.get("effective_config") or legacy_config(channel["config"])
    spec = request["model_spec"]
    model = spec["model"] or raw["default_model"]
    effective = freeze_effective(raw, model, spec["max_output_tokens"])
    if not channel.get("snapshot_version"):
        effective["profile"].update(
            token_parameter=raw["token_parameter"],
            stream_usage=True,
            source="legacy-v0.9-frozen-defaults",
        )
        from workbench.common import fingerprint

        effective["profile"]["profile_hash"] = fingerprint(
            {k: v for k, v in effective["profile"].items() if k != "profile_hash"}
        )
    request["effective_runtime"] = effective
    request["snapshot_compatibility"] = "resolved legacy defaults; original attempts unchanged"
    return request
