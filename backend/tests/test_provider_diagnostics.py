import pytest

from workbench.channels.transport import _parse
from workbench.errors import DomainError


@pytest.mark.parametrize(
    "protocol,payload",
    [
        (
            "chat_completions",
            {
                "id": "resp-1",
                "choices": [{"finish_reason": "length", "message": {"content": "partial"}}],
                "usage": {"completion_tokens": 2000, "secret": "hidden"},
            },
        ),
        (
            "responses",
            {
                "id": "resp-1",
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "partial"}]}
                ],
                "usage": {"output_tokens": 2000, "secret": "hidden"},
            },
        ),
    ],
)
def test_incomplete_reply_has_safe_diagnostics_and_never_becomes_completion(protocol, payload):
    with pytest.raises(DomainError) as caught:
        _parse(payload, protocol, {"http_status": 200, "request_id": "req-1"})
    error = caught.value
    assert error.code == "provider_output_limit"
    assert error.details["partial_response"] == "partial"
    assert error.details["diagnostics"]["request_id"] == "req-1"
    assert "hidden" not in str(error.details)


def test_content_filter_is_distinguished_from_token_limit():
    with pytest.raises(DomainError) as caught:
        _parse(
            {"choices": [{"finish_reason": "content_filter", "message": {"content": ""}}]},
            "chat_completions",
        )
    assert caught.value.code == "provider_content_filter"
