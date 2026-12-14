from types import SimpleNamespace

import pytest

from jarvis.brain.client import (
    ChatResponse,
    LLMClient,
    LLMConfigError,
    ToolCall,
    create_llm_client,
)
from jarvis.config.schemas import BrainSettings


class FakeSDK:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def sdk_response(content=None, tool_calls=None):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


async def test_chat_returns_content_without_tool_calls():
    sdk = FakeSDK(sdk_response(content="All good"))
    client = LLMClient(model="m", base_url="https://x/v1", sdk_client=sdk)
    response = await client.chat([{"role": "user", "content": "hi"}])
    assert response == ChatResponse(content="All good", tool_calls=[])
    assert sdk.calls[0]["model"] == "m"
    assert "tools" not in sdk.calls[0]


async def test_chat_parses_tool_calls_and_passes_tools():
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(name="list_workers", arguments='{"instances": 2}'),
    )
    sdk = FakeSDK(sdk_response(content=None, tool_calls=[tool_call]))
    client = LLMClient(model="m", base_url="https://x/v1", sdk_client=sdk)
    tools = [{"type": "function", "function": {"name": "list_workers"}}]
    response = await client.chat([{"role": "user", "content": "hi"}], tools=tools)
    assert response.content is None
    assert response.tool_calls == [
        ToolCall(
            id="call_1",
            name="list_workers",
            arguments={"instances": 2},
            raw_arguments='{"instances": 2}',
            parse_error=None,
        )
    ]
    assert sdk.calls[0]["tools"] == tools


async def test_chat_records_parse_error_for_invalid_arguments():
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(name="update_worker", arguments="{not json"),
    )
    sdk = FakeSDK(sdk_response(content=None, tool_calls=[tool_call]))
    client = LLMClient(model="m", base_url="https://x/v1", sdk_client=sdk)
    response = await client.chat([{"role": "user", "content": "hi"}])
    assert response.tool_calls[0].arguments == {}
    assert response.tool_calls[0].parse_error is not None
    assert response.tool_calls[0].raw_arguments == "{not json"


async def test_chat_sends_stable_session_header():
    sdk = FakeSDK(sdk_response(content="a"))
    client = LLMClient(
        model="m", base_url="https://x/v1", sdk_client=sdk, session_id="my-session"
    )
    await client.chat([{"role": "user", "content": "hi"}])
    await client.chat([{"role": "user", "content": "again"}])
    assert sdk.calls[0]["extra_headers"] == {"x-opencode-session": "my-session"}
    assert sdk.calls[1]["extra_headers"] == {"x-opencode-session": "my-session"}


async def test_chat_session_id_override_and_generated_default():
    sdk = FakeSDK(sdk_response(content="a"))
    client = LLMClient(model="m", base_url="https://x/v1", sdk_client=sdk)
    assert client.session_id.startswith("jarvis-")
    await client.chat([{"role": "user", "content": "hi"}], session_id="cycle-123")
    assert sdk.calls[0]["extra_headers"] == {"x-opencode-session": "cycle-123"}


def test_create_llm_client_requires_api_key_env():
    settings = BrainSettings()
    with pytest.raises(LLMConfigError, match="OPENCODE_API_KEY"):
        create_llm_client(settings, env={})


def test_create_llm_client_uses_settings():
    settings = BrainSettings(model="custom-model")
    client = create_llm_client(settings, env={"OPENCODE_API_KEY": "secret"})
    assert client.model == "custom-model"
    assert client.base_url == settings.base_url
