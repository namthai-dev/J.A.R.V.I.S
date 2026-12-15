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


class ModelAwareSDK:
    def __init__(self, behaviors):
        self.behaviors = behaviors
        self.calls = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self._create)
        )

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        model = kwargs["model"]
        behavior = self.behaviors[model]
        if isinstance(behavior, Exception):
            raise behavior
        return behavior


async def test_chat_falls_back_to_next_model_on_error():
    sdk = ModelAwareSDK(
        {
            "free-model": RuntimeError("free limit reached"),
            "deepseek-v4.1-flash": sdk_response(content="fallback ok"),
        }
    )
    client = LLMClient(
        model="free-model",
        base_url="https://opencode.ai/inference/go/openai/v1",
        sdk_client=sdk,
        fallback_models=["deepseek-v4.1-flash"],
    )
    response = await client.chat([{"role": "user", "content": "hi"}])
    assert response.content == "fallback ok"
    assert [call["model"] for call in sdk.calls] == ["free-model", "deepseek-v4.1-flash"]
    assert sdk.calls[0]["extra_headers"] == sdk.calls[1]["extra_headers"]
    assert client.last_model_used == "deepseek-v4.1-flash"


async def test_chat_does_not_fall_back_when_primary_succeeds():
    sdk = ModelAwareSDK(
        {
            "free-model": sdk_response(content="primary ok"),
            "deepseek-v4.1-flash": sdk_response(content="should not be used"),
        }
    )
    client = LLMClient(
        model="free-model",
        base_url="https://x/v1",
        sdk_client=sdk,
        fallback_models=["deepseek-v4.1-flash"],
    )
    response = await client.chat([{"role": "user", "content": "hi"}])
    assert response.content == "primary ok"
    assert [call["model"] for call in sdk.calls] == ["free-model"]
    assert client.last_model_used == "free-model"


async def test_chat_raises_last_error_when_all_models_fail():
    sdk = ModelAwareSDK(
        {
            "free-model": RuntimeError("free failed"),
            "deepseek-v4.1-flash": RuntimeError("deepseek failed"),
        }
    )
    client = LLMClient(
        model="free-model",
        base_url="https://x/v1",
        sdk_client=sdk,
        fallback_models=["deepseek-v4.1-flash"],
    )
    with pytest.raises(RuntimeError, match="deepseek failed"):
        await client.chat([{"role": "user", "content": "hi"}])
    assert [call["model"] for call in sdk.calls] == ["free-model", "deepseek-v4.1-flash"]


def test_create_llm_client_includes_fallback_models():
    settings = BrainSettings(
        model="muse-ember-1.1-free",
        fallback_models=["deepseek-v4.1-flash"],
    )
    client = create_llm_client(settings, env={"OPENCODE_API_KEY": "secret"})
    assert client.models == ["muse-ember-1.1-free", "deepseek-v4.1-flash"]


def test_fallback_models_validation():
    settings = BrainSettings.model_validate({"fallback_models": ["deepseek-v4.1-flash"]})
    assert settings.fallback_models == ["deepseek-v4.1-flash"]
    with pytest.raises(ValueError):
        BrainSettings.model_validate({"fallback_models": [""]})
    with pytest.raises(ValueError):
        BrainSettings.model_validate({"fallback_models": ["m", "m"]})
