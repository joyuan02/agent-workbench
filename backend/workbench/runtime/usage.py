"""Per-field observed usage; missing counts remain unknown, never fabricated zero."""

from sqlalchemy import select

from workbench.runtime.models import RunStep, StepAttempt

FIELDS = (
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "cache_write_tokens",
    "reasoning_tokens",
)


def normalized(usage):
    inputs = usage.get("input_tokens_details", usage.get("prompt_tokens_details", {})) or {}
    outputs = usage.get("output_tokens_details", usage.get("completion_tokens_details", {})) or {}
    candidates = {
        "input_tokens": usage.get("input_tokens", usage.get("prompt_tokens")),
        "output_tokens": usage.get("output_tokens", usage.get("completion_tokens")),
        "cached_tokens": inputs.get(
            "cached_tokens",
            inputs.get(
                "cache_read_tokens", usage.get("cached_tokens", usage.get("cache_read_tokens"))
            ),
        ),
        "cache_write_tokens": inputs.get("cache_write_tokens", usage.get("cache_write_tokens")),
        "reasoning_tokens": outputs.get("reasoning_tokens", usage.get("reasoning_tokens")),
    }
    return {k: v if type(v) is int and v >= 0 else None for k, v in candidates.items()}


def summarize_usage(session, run_id):
    attempts = list(
        session.scalars(
            select(StepAttempt)
            .join(RunStep, RunStep.id == StepAttempt.step_id)
            .where(RunStep.issue_run_id == run_id)
        )
    )
    total = {
        "calls": len(attempts),
        "known_usage_calls": 0,
        "unknown_usage_calls": 0,
        "memory_calls": 0,
        "tool_rounds": 0,
        "failed_calls": 0,
        "cost": None,
        "cost_status": "not_configured",
    }
    fields = {
        k: {
            "known_sum": 0,
            "known_calls": 0,
            "unknown_calls": 0,
            "status": "unknown",
            "value": None,
        }
        for k in FIELDS
    }
    for attempt in attempts:
        values = normalized(attempt.usage)
        known = values["input_tokens"] is not None and values["output_tokens"] is not None
        total["known_usage_calls" if known else "unknown_usage_calls"] += 1
        for key, value in values.items():
            row = fields[key]
            row["known_calls" if value is not None else "unknown_calls"] += 1
            if value is not None:
                row["known_sum"] += value
        total["tool_rounds"] += attempt.status == "tool_calls"
        total["failed_calls"] += attempt.status in ("failed", "unknown")
    for key, row in fields.items():
        row["status"] = (
            "actual"
            if row["known_calls"] and not row["unknown_calls"]
            else "partial"
            if row["known_calls"]
            else "unknown"
        )
        row["value"] = row["known_sum"] if row["status"] == "actual" else None
        total[key] = row["value"]
    total["fields"] = fields
    total["accounting"] = (
        "generation includes reasoning; cache counts are input subsets; no synthetic cost"
    )
    return total
