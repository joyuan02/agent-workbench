import httpx
import pytest
from pydantic import SecretStr

from workbench.common import fingerprint
from workbench.config import Settings
from workbench.errors import DomainError
from workbench.runtime.providers import ConfiguredProvider


def make_request():
    return {
        "model_spec": {"model": "test-model", "temperature": 0.3, "max_output_tokens": 300},
        "messages": [{"role": "user", "content": "test"}],
        "endpoint_fingerprint": fingerprint("https://model.example/v1"),
    }


@pytest.mark.asyncio
async def test_configured_provider_records_usage_without_exposing_key(monkeypatch):
    from tests.stream_helpers import sse_response

    captured = {}

    def handle(request):
        captured["authorization"] = request.headers["Authorization"]
        return sse_response(
            request,
            httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "# Actual response"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3},
                },
            ),
        )

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        "workbench.channels.transport.httpx.AsyncClient",
        lambda **options: client_type(transport=httpx.MockTransport(handle), **options),
    )
    settings = Settings(
        _env_file=None,
        model_api_key=SecretStr("private-key"),
        model_name="test-model",
        model_base_url="https://model.example/v1",
    )
    result = await ConfiguredProvider(settings).complete(make_request())
    assert result.content == "# Actual response"
    assert result.usage["prompt_tokens"] == 5
    assert captured["authorization"] == "Bearer private-key"
    assert "private-key" not in str(result)


@pytest.mark.asyncio
async def test_provider_errors_do_not_echo_response_body(monkeypatch):
    client_type = httpx.AsyncClient
    transport = httpx.MockTransport(lambda _request: httpx.Response(401, text="private-key"))
    monkeypatch.setattr(
        "workbench.channels.transport.httpx.AsyncClient",
        lambda **options: client_type(transport=transport, **options),
    )
    settings = Settings(
        _env_file=None,
        model_api_key=SecretStr("private-key"),
        model_name="model",
        model_base_url="https://model.example/v1",
    )
    with pytest.raises(DomainError) as error:
        await ConfiguredProvider(settings).complete(make_request())
    assert "private-key" not in str(error.value)


@pytest.mark.asyncio
async def test_model_connection_changes_cannot_silently_redirect_running_task():
    settings = Settings(
        _env_file=None,
        model_api_key=SecretStr("private-key"),
        model_name="model",
        model_base_url="https://changed.example/v1",
    )
    with pytest.raises(DomainError) as error:
        await ConfiguredProvider(settings).complete(make_request())
    assert error.value.code == "model_configuration_changed"
