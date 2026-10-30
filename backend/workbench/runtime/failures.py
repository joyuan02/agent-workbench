"""Versioned, public error evidence shared by storage and diagnostic readers."""


def failure_priority(error):
    from workbench.errors import BudgetExhausted, DomainError
    from workbench.permissions.operations import ApprovalRequired

    if isinstance(error, BudgetExhausted):
        return (0, "")
    if isinstance(error, ApprovalRequired):
        return (1, "")
    return (2, error.code if isinstance(error, DomainError) else type(error).__name__)


def failure_record(code, message, details=None):
    details = details or {}
    diagnostics = details.get("diagnostics", {})
    sent = details.get("request_sent", diagnostics.get("request_sent"))
    return {
        "version": 1,
        "code": code or diagnostics.get("error_code") or "unknown_error",
        "message": message,
        "phase": details.get("phase", "model"),
        "retry_safe": details.get("retry_safe") is True,
        "send_state": "not_sent" if sent is False else "sent" if sent is True else "unknown",
        "has_partial_result": bool(details.get("partial_response")),
        "request_id": diagnostics.get("request_id"),
        "http_status": diagnostics.get("http_status"),
        "usage_certainty": "reported" if details.get("usage") else "unknown",
    }


def attempt_failure(attempt):
    value = attempt.tool_response or {}
    if value.get("failure"):
        return value["failure"]
    diagnostics = value.get("diagnostics", {})
    return failure_record(
        value.get("code") or diagnostics.get("error_code"),
        attempt.error,
        {"diagnostics": diagnostics, "partial_response": attempt.response, "usage": attempt.usage},
    )
