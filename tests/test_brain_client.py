from types import SimpleNamespace

import httpx
import pytest
import respx

from jarvis.brain.client import (
    AUTO_MODEL,
    ChatResponse,
    LLMClient,
    LLMConfigError,
    ToolCall,
    create_llm_client,
    select_free_models,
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


FREE_MODELS_PAYLOAD = {
    "data": [
        {
            "id": "paid-model",
            "type": "chat",
            "recommended_api": "chat-completions",
            "api": {"chat-completions": {}},
            "cost": {"text": {"input": {"price": 1}, "output": {"price": 2}}},
            "capabilities": {"tools": {"supported": True}},
        },
        {
            "id": "responses-only-free",
            "type": "chat",
            "recommended_api": "responses",
            "api": {"responses": {}},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {"tools": {"supported": True}},
        },
        {
            "id": "free-best",
            "type": "chat",
            "recommended_api": "chat-completions",
            "api": {"chat-completions": {}},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {
                "tools": {"supported": True},
                "reasoning": {"supported": True},
            },
            "limit": {"context": 1000000, "output": 100000},
            "release_date": "2026-12-01",
            "last_updated": "2026-12-01",
            "go": {"limited_regions": False, "featured": False},
        },
        {
            "id": "free-second",
            "type": "chat",
            "recommended_api": "chat-completions",
            "api": {"chat-completions": {}},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {"tools": {"supported": True}},
            "limit": {"context": 2000000, "output": 100000},
            "release_date": "2026-12-05",
            "last_updated": "2026-12-05",
            "go": {"limited_regions": True},
        },
        {
            "id": "free-beta",
            "type": "chat",
            "status": "beta",
            "recommended_api": "chat-completions",
            "api": {"chat-completions": {}},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {"tools": {"supported": True}},
            "limit": {"context": 500000, "output": 50000},
            "release_date": "2026-12-06",
            "last_updated": "2026-12-06",
            "go": {"limited_regions": False},
        },
        {
            "id": "free-no-tools",
            "type": "chat",
            "recommended_api": "chat-completions",
            "api": {"chat-completions": {}},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {},
            "limit": {"context": 9000000, "output": 900000},
            "release_date": "2026-12-10",
            "last_updated": "2026-12-10",
        },
        {
            "id": "free-embedding",
            "type": "embedding",
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
        },
    ]
}


def test_select_free_models_filters_and_ranks_candidates():
    assert select_free_models(FREE_MODELS_PAYLOAD) == [
        "free-best",
        "responses-only-free",
        "free-second",
        "free-beta",
        "free-no-tools",
    ]
    assert select_free_models({"data": []}) == []
    assert select_free_models([]) == []


def test_create_llm_client_defaults_to_auto_free_models():
    client = create_llm_client(BrainSettings(), env={"OPENCODE_API_KEY": "secret"})
    assert client.model == AUTO_MODEL
    assert client.auto_free_models is True
    assert client.models == []


@respx.mock
async def test_auto_mode_discovers_falls_back_and_cools_down_failed_model():
    route = respx.get("https://api.example.com/v1/models").mock(
        return_value=httpx.Response(200, json=FREE_MODELS_PAYLOAD)
    )
    sdk = ModelAwareSDK(
        {
            "free-best": RuntimeError("rate limited"),
            "free-second": sdk_response(content="backup answer"),
        }
    )
    client = LLMClient(
        model="auto",
        base_url="https://api.example.com/v1",
        api_key="secret",
        sdk_client=sdk,
        model_failure_cooldown_seconds=60,
    )
    response = await client.chat([{"role": "user", "content": "hi"}])
    assert response.content == "backup answer"
    assert client.last_model_used == "free-second"
    assert [call["model"] for call in sdk.calls] == ["free-best", "free-second"]
    assert route.calls[0].request.headers["authorization"] == "Bearer secret"

    second = await client.chat([{"role": "user", "content": "again"}])
    assert second.content == "backup answer"
    assert route.call_count == 1
    assert [call["model"] for call in sdk.calls] == [
        "free-best",
        "free-second",
        "free-second",
    ]


@respx.mock
async def test_auto_mode_tries_all_free_models_and_refreshes_list_once():
    payload = {
        "data": [model for model in FREE_MODELS_PAYLOAD["data"] if model["id"].startswith("free-")]
    }
    route = respx.get("https://api.example.com/v1/models").mock(
        return_value=httpx.Response(200, json=payload)
    )
    sdk = ModelAwareSDK(
        {
            "free-best": RuntimeError("best failed"),
            "free-second": RuntimeError("second failed"),
            "free-beta": RuntimeError("beta failed"),
            "free-no-tools": RuntimeError("no tools failed"),
        }
    )
    client = LLMClient(
        model="auto",
        base_url="https://api.example.com/v1",
        api_key="secret",
        sdk_client=sdk,
    )
    with pytest.raises(RuntimeError, match="no tools failed"):
        await client.chat([{"role": "user", "content": "hi"}])
    assert route.call_count == 2
    assert [call["model"] for call in sdk.calls] == [
        "free-best",
        "free-second",
        "free-beta",
        "free-no-tools",
    ]


@respx.mock
async def test_auto_mode_raises_config_error_when_discovery_fails():
    respx.get("https://api.example.com/v1/models").mock(
        return_value=httpx.Response(503, text="unavailable")
    )
    client = LLMClient(
        model="auto",
        base_url="https://api.example.com/v1",
        api_key="secret",
        sdk_client=FakeSDK(sdk_response(content="x")),
    )
    with pytest.raises(LLMConfigError, match="failed to fetch free models"):
        await client.chat([{"role": "user", "content": "hi"}])


@respx.mock
async def test_auto_mode_raises_when_no_free_models_available():
    respx.get("https://api.example.com/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "paid",
                        "type": "chat",
                        "api": {"chat-completions": {}},
                        "cost": {"text": {"input": {"price": 1}, "output": {"price": 1}}},
                    }
                ]
            },
        )
    )
    client = LLMClient(
        model="auto",
        base_url="https://api.example.com/v1",
        api_key="secret",
        sdk_client=FakeSDK(sdk_response(content="x")),
    )
    with pytest.raises(LLMConfigError, match="no usable free models"):
        await client.chat([{"role": "user", "content": "hi"}])


class FakeResponsesSDK:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []
        self.responses = SimpleNamespace(create=self._create)

    async def _create(self, **kwargs):
        self.calls.append(kwargs)
        behavior = self._responses.pop(0)
        if isinstance(behavior, Exception):
            raise behavior
        return behavior


def responses_message(text):
    item = SimpleNamespace(
        type="message",
        content=[SimpleNamespace(text=text)],
    )
    return SimpleNamespace(output=[item], output_text=text)


RESPONSES_FREE_PAYLOAD = {
    "data": [
        {
            "id": "free-responses",
            "type": "chat",
            "recommended_api": "responses",
            "api": {"responses": {}},
            "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}},
            "capabilities": {
                "tools": {"supported": True},
                "reasoning": {"supported": True},
            },
            "go": {"training": False, "limited_regions": False, "featured": True},
            "release_date": "2026-12-06",
            "last_updated": "2026-12-06",
        }
    ]
}


@respx.mock
async def test_auto_mode_supports_responses_api_free_models():
    respx.get("https://api.example.com/v1/models").mock(
        return_value=httpx.Response(200, json=RESPONSES_FREE_PAYLOAD)
    )
    sdk = FakeResponsesSDK([responses_message("responses answer")])
    client = LLMClient(
        model="auto",
        base_url="https://api.example.com/v1",
        api_key="secret",
        sdk_client=sdk,
    )
    tools = [
        {
            "type": "function",
            "function": {
                "name": "calc_add",
                "description": "Add two integers",
                "parameters": {
                    "type": "object",
                    "properties": {"a": {"type": "integer"}},
                    "required": ["a"],
                },
            },
        }
    ]
    response = await client.chat(
        [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "hello"},
        ],
        tools=tools,
    )
    assert response == ChatResponse(content="responses answer", tool_calls=[])
    assert client.last_model_used == "free-responses"
    call = sdk.calls[0]
    assert call["model"] == "free-responses"
    assert call["instructions"] == "You are helpful."
    assert call["input"] == [{"role": "user", "content": "hello"}]
    assert call["tools"] == [
        {
            "type": "function",
            "name": "calc_add",
            "description": "Add two integers",
            "parameters": {
                "type": "object",
                "properties": {"a": {"type": "integer"}},
                "required": ["a"],
            },
        }
    ]
    assert call["tool_choice"] == "auto"


@respx.mock
async def test_responses_api_function_call_roundtrip():
    respx.get("https://api.example.com/v1/models").mock(
        return_value=httpx.Response(200, json=RESPONSES_FREE_PAYLOAD)
    )
    function_call = SimpleNamespace(
        type="function_call",
        call_id="call_123",
        name="calc_add",
        arguments='{"a": 2, "b": 3}',
    )
    first = SimpleNamespace(output=[function_call], output_text="")
    sdk = FakeResponsesSDK([first, responses_message("2 + 3 = 5")])
    client = LLMClient(
        model="auto",
        base_url="https://api.example.com/v1",
        api_key="secret",
        sdk_client=sdk,
    )
    response = await client.chat([{"role": "user", "content": "add 2 and 3"}])
    assert response.content is None
    assert response.tool_calls == [
        ToolCall(
            id="call_123",
            name="calc_add",
            arguments={"a": 2, "b": 3},
            raw_arguments='{"a": 2, "b": 3}',
            parse_error=None,
        )
    ]
    followup = await client.chat(
        [
            {"role": "user", "content": "add 2 and 3"},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_123",
                        "type": "function",
                        "function": {"name": "calc_add", "arguments": '{"a": 2, "b": 3}'},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_123", "content": '{"result": 5}'},
        ]
    )
    assert followup.content == "2 + 3 = 5"
    second_input = sdk.calls[1]["input"]
    assert {
        "type": "function_call",
        "call_id": "call_123",
        "name": "calc_add",
        "arguments": '{"a": 2, "b": 3}',
    } in second_input
    assert {
        "type": "function_call_output",
        "call_id": "call_123",
        "output": '{"result": 5}',
    } in second_input
