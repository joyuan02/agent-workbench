"""Versioned execution policy; legacy requests retain their finite call limit."""

from typing import Literal

from pydantic import Field, model_validator

from workbench.common import StrictModel
from workbench.policies import MAX_CALLS

POLICY_VERSION = 1
REPEAT_TOOL_TURNS = 3
PROTECTION_REASONS = frozenset(
    {
        "budget_exhausted",
        "task_time_budget",
        "tool_round_limit",
        "repeated_tool_calls",
        "repeated_provider_failures",
        "capability_protection",
        "web_search_protection",
        "web_read_protection",
        "web_rate_limited",
        "web_account_limit",
        "web_authentication",
        "web_request_unknown",
        "web_verification_incomplete",
    }
)


class ExecutionPolicy(StrictModel):
    execution_mode: Literal["auto", "custom"] = "auto"
    max_calls: int = Field(default=12, ge=1, le=MAX_CALLS)

    @model_validator(mode="before")
    @classmethod
    def legacy_limit(cls, value):
        # Persisted settings and old clients explicitly supplied max_calls.
        if isinstance(value, dict) and "execution_mode" not in value and "max_calls" in value:
            return {**value, "execution_mode": "custom"}
        return value


def automatic(config):
    return config.get("execution_mode", "custom") == "auto"


def inherit_request(data, item):
    if not {"execution_mode", "max_calls"} & data.model_fields_set:
        options = ExecutionPolicy.model_validate(
            {k: v for k, v in item.run_settings.items() if k in ("execution_mode", "max_calls")}
        )
        return data.model_copy(update=options.model_dump())
    return data


def modern(run):
    return run.manifest.get("execution_policy_version") == POLICY_VERSION


def protected(run):
    return modern(run) and run.finish_reason in PROTECTION_REASONS


def elapsed(run):
    from workbench.common import now

    return run.active_elapsed_seconds + (
        max(0, now() - run.last_active_at)
        if run.status == "running" and run.last_active_at is not None
        else 0
    )


def policy_view(run, plan):
    limits = run.manifest.get("execution_limits", {}) if run else plan.get("execution_limits", {})
    config = run.manifest["config"] if run else plan
    return {
        "mode": "auto" if automatic(config) else "custom",
        "call_limit": None if automatic(config) else config.get("max_calls", 12),
        "elapsed_seconds": round(elapsed(run), 2) if run else 0,
        "time_limit_seconds": limits.get("total_timeout_seconds", 3600),
        "time_slice_seconds": limits.get(
            "time_slice_seconds", limits.get("total_timeout_seconds", 3600)
        ),
        "tool_rounds_per_step": 16,
        "repeated_tool_turns": REPEAT_TOOL_TURNS,
    }
