"""OpenAI-compatible LLM client wrapper shared by the brain and browser agent."""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import httpx

from jarvis import __version__
from jarvis.config.schemas import BrainSettings

JARVIS_USER_AGENT = f"jarvis/{__version__}"
AUTO_MODEL = "auto"
MODEL_DISCOVERY_TTL_SECONDS = 1800.0
MODEL_FAILURE_COOLDOWN_SECONDS = 300.0


class LLMConfigError(RuntimeError):
    """Raised when the LLM client cannot be configured (e.g. missing API key)."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = "{}"
    parse_error: str | None = None


@dataclass
class ChatResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


@dataclass(frozen=True)
class ModelSpec:
    id: str
    api: str = "chat-completions"


def _parse_tool_arguments(raw_arguments: Any) -> tuple[str, dict[str, Any], str | None]:
    if isinstance(raw_arguments, str):
        raw_text = raw_arguments or "{}"
    else:
        raw_text = json.dumps(raw_arguments or {}, ensure_ascii=False, default=str)
    try:
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict):
            raise ValueError("tool arguments must be a JSON object")
        return raw_text, parsed, None
    except (json.JSONDecodeError, ValueError) as exc:
        return raw_text, {}, str(exc)


def _parse_response(response: Any) -> ChatResponse:
    message = response.choices[0].message
    tool_calls: list[ToolCall] = []
    for raw_call in getattr(message, "tool_calls", None) or []:
        raw_arguments = raw_call.function.arguments
        raw_text, arguments, parse_error = _parse_tool_arguments(raw_arguments)
        tool_calls.append(
            ToolCall(
                id=raw_call.id,
                name=raw_call.function.name,
                arguments=arguments,
                raw_arguments=raw_text,
                parse_error=parse_error,
            )
        )
    return ChatResponse(content=message.content, tool_calls=tool_calls)


def _parse_responses_response(response: Any) -> ChatResponse:
    content_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    for item in getattr(response, "output", None) or []:
        item_type = getattr(item, "type", None)
        if item_type is None and isinstance(item, Mapping):
            item_type = item.get("type")
        if item_type == "message":
            for part in getattr(item, "content", None) or []:
                text = getattr(part, "text", None)
                if isinstance(text, str) and text:
                    content_parts.append(text)
        elif item_type == "function_call":
            call_id = getattr(item, "call_id", None) or getattr(item, "id", None)
            name = getattr(item, "name", None)
            raw_arguments = getattr(item, "arguments", None)
            if isinstance(item, Mapping):
                call_id = call_id or item.get("call_id") or item.get("id")
                name = name or item.get("name")
                if raw_arguments is None:
                    raw_arguments = item.get("arguments")
            raw_text, arguments, parse_error = _parse_tool_arguments(raw_arguments)
            tool_calls.append(
                ToolCall(
                    id=str(call_id or f"call_{uuid.uuid4().hex}"),
                    name=str(name or ""),
                    arguments=arguments,
                    raw_arguments=raw_text,
                    parse_error=parse_error,
                )
            )
    content = "\n".join(part for part in content_parts if part).strip() or None
    if content is None:
        output_text = getattr(response, "output_text", None)
        if isinstance(output_text, str) and output_text.strip():
            content = output_text.strip()
    return ChatResponse(content=content, tool_calls=tool_calls)


def _is_free_model(model: Mapping[str, Any]) -> bool:
    cost = model.get("cost")
    prices: list[Any] = []
    if isinstance(cost, Mapping):
        text = cost.get("text")
        if isinstance(text, Mapping):
            for direction in ("input", "output"):
                entry = text.get(direction)
                if isinstance(entry, Mapping) and "price" in entry:
                    prices.append(entry["price"])
    if prices:
        try:
            return all(float(price) == 0 for price in prices)
        except (TypeError, ValueError):
            return False
    return str(model.get("id") or "").lower().endswith("-free")


def _model_api_mode(model: Mapping[str, Any]) -> str | None:
    api = model.get("api")
    if isinstance(api, Mapping) and api:
        if "chat-completions" in api:
            return "chat-completions"
        if "responses" in api:
            return "responses"
        return None
    recommended = str(model.get("recommended_api") or "")
    if recommended in {"chat-completions", "responses"}:
        return recommended
    return None


def _model_date_ordinal(model: Mapping[str, Any]) -> int:
    for field_name in ("last_updated", "release_date"):
        value = model.get(field_name)
        if isinstance(value, str):
            try:
                return date.fromisoformat(value).toordinal()
            except ValueError:
                continue
    return 0


def _free_model_rank(model: Mapping[str, Any]) -> tuple[int, ...]:
    capabilities = model.get("capabilities")
    capabilities_map = capabilities if isinstance(capabilities, Mapping) else {}
    tools = capabilities_map.get("tools")
    reasoning = capabilities_map.get("reasoning")
    limits = model.get("limit")
    limits_map = limits if isinstance(limits, Mapping) else {}
    go = model.get("go")
    go_map = go if isinstance(go, Mapping) else {}
    status = str(model.get("status") or "").strip().lower()
    stable = status not in {"alpha", "beta", "deprecated", "experimental", "preview"}
    broadly_available = not bool(go_map.get("limited_regions"))
    training = bool(go_map.get("training"))
    api_mode = _model_api_mode(model)
    context = limits_map.get("context")
    output = limits_map.get("output")

    def _number(value: Any) -> int:
        return int(value) if isinstance(value, (int, float)) else 0

    return (
        int(bool(isinstance(tools, Mapping) and tools.get("supported"))),
        int(not training),
        int(stable),
        int(broadly_available),
        int(api_mode == "chat-completions"),
        int(bool(go_map.get("featured"))),
        int(bool(isinstance(reasoning, Mapping) and reasoning.get("supported"))),
        _model_date_ordinal(model),
        _number(context),
        _number(output),
    )


def select_free_model_specs(models_payload: Any) -> list[ModelSpec]:
    """Select free chat models from a `/models` payload, best first."""
    items = (
        models_payload.get("data")
        if isinstance(models_payload, Mapping)
        else models_payload
    )
    if not isinstance(items, list):
        return []
    candidates: list[tuple[Mapping[str, Any], str]] = []
    for model in items:
        if not isinstance(model, Mapping):
            continue
        model_id = model.get("id")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        if model.get("type") not in (None, "chat"):
            continue
        if not _is_free_model(model):
            continue
        api_mode = _model_api_mode(model)
        if api_mode is None:
            continue
        candidates.append((model, api_mode))
    candidates.sort(key=lambda pair: _free_model_rank(pair[0]), reverse=True)
    selected: list[ModelSpec] = []
    seen: set[str] = set()
    for model, api_mode in candidates:
        model_id = str(model["id"]).strip()
        if model_id in seen:
            continue
        seen.add(model_id)
        selected.append(ModelSpec(id=model_id, api=api_mode))
    return selected


def select_free_models(models_payload: Any) -> list[str]:
    """Return selected free model IDs, ordered best first."""
    return [spec.id for spec in select_free_model_specs(models_payload)]


class LLMClient:
    """Thin wrapper over an OpenAI-compatible async chat completions client.

    In auto mode (the default), free models are discovered from the provider's
    `/models` endpoint, ranked, and tried in order; a failed model is skipped in
    favour of the next free model and cooled down before being retried. Both
    chat-completions and Responses API models are supported. Explicit
    `model`/`fallback_models` values are still supported as overrides.
    """

    def __init__(
        self,
        *,
        model: str = AUTO_MODEL,
        base_url: str,
        api_key: str | None = None,
        sdk_client: Any | None = None,
        session_id: str | None = None,
        user_agent: str = JARVIS_USER_AGENT,
        fallback_models: list[str] | None = None,
        auto_free_models: bool | None = None,
        models_endpoint: str | None = None,
        model_discovery_ttl_seconds: float = MODEL_DISCOVERY_TTL_SECONDS,
        model_failure_cooldown_seconds: float = MODEL_FAILURE_COOLDOWN_SECONDS,
    ) -> None:
        configured_model = str(model or "").strip()
        self.auto_free_models = (
            auto_free_models
            if auto_free_models is not None
            else (not configured_model or configured_model.lower() == AUTO_MODEL)
        )
        if self.auto_free_models:
            configured_model = AUTO_MODEL
        self.model = configured_model
        self.fallback_models = [] if self.auto_free_models else list(fallback_models or [])
        self.models: list[str] = []
        if not self.auto_free_models:
            self.models.append(configured_model)
            for fallback in self.fallback_models:
                if fallback not in self.models:
                    self.models.append(fallback)
        self.base_url = base_url
        self.session_id = session_id or f"jarvis-{uuid.uuid4().hex}"
        self.user_agent = user_agent
        self.last_model_used: str | None = None
        self._api_key = api_key
        self._models_endpoint = models_endpoint or f"{base_url.rstrip('/')}/models"
        self._model_discovery_ttl_seconds = model_discovery_ttl_seconds
        self._model_failure_cooldown_seconds = model_failure_cooldown_seconds
        self._free_model_specs: list[ModelSpec] = []
        self._free_models: list[str] = []
        self._free_models_fetched_at: float | None = None
        self._model_cooldowns: dict[str, float] = {}
        if sdk_client is not None:
            self._client = sdk_client
        else:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(
                base_url=base_url,
                api_key=api_key,
                default_headers={
                    "User-Agent": user_agent,
                    "x-opencode-session": self.session_id,
                },
            )

    async def _fetch_free_model_specs(self) -> list[ModelSpec]:
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15.0), headers=headers, follow_redirects=True
            ) as client:
                response = await client.get(self._models_endpoint)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMConfigError(
                f"failed to fetch free models from {self._models_endpoint}: {exc}"
            ) from exc
        specs = select_free_model_specs(payload)
        if not specs:
            raise LLMConfigError(
                f"no usable free models found at {self._models_endpoint}"
            )
        return specs

    async def _candidate_free_models(
        self, *, force_refresh: bool = False
    ) -> list[ModelSpec]:
        now = time.monotonic()
        stale = (
            not self._free_model_specs
            or self._free_models_fetched_at is None
            or now - self._free_models_fetched_at >= self._model_discovery_ttl_seconds
        )
        if force_refresh or stale:
            try:
                self._free_model_specs = await self._fetch_free_model_specs()
                self._free_models = [spec.id for spec in self._free_model_specs]
                self._free_models_fetched_at = now
            except LLMConfigError:
                if not self._free_model_specs:
                    raise
        available = [
            spec
            for spec in self._free_model_specs
            if self._model_cooldowns.get(spec.id, 0.0) <= now
        ]
        cooling = [
            spec
            for spec in self._free_model_specs
            if self._model_cooldowns.get(spec.id, 0.0) > now
        ]
        return available + cooling

    async def _call_chat_completions(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        headers: dict[str, str],
    ) -> ChatResponse:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "extra_headers": headers,
        }
        if tools:
            kwargs["tools"] = tools
        response = await self._client.chat.completions.create(**kwargs)
        return _parse_response(response)

    @staticmethod
    def _responses_payload(
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> tuple[str | None, list[dict[str, Any]], list[Any]]:
        instructions: list[str] = []
        input_items: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            if role == "system":
                content = message.get("content")
                if content:
                    instructions.append(str(content))
            elif role == "tool":
                input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.get("tool_call_id"),
                        "output": str(message.get("content") or ""),
                    }
                )
            elif role == "assistant":
                content = message.get("content")
                if content:
                    input_items.append(
                        {"role": "assistant", "content": str(content)}
                    )
                for raw_call in message.get("tool_calls") or []:
                    function = raw_call.get("function") or {}
                    input_items.append(
                        {
                            "type": "function_call",
                            "call_id": raw_call.get("id"),
                            "name": function.get("name"),
                            "arguments": function.get("arguments") or "{}",
                        }
                    )
            else:
                input_items.append(
                    {"role": "user", "content": message.get("content") or ""}
                )
        response_tools: list[Any] = []
        for tool in tools or []:
            function = tool.get("function") if isinstance(tool, Mapping) else None
            if isinstance(function, Mapping):
                response_tools.append(
                    {
                        "type": "function",
                        "name": function.get("name", ""),
                        "description": function.get("description", ""),
                        "parameters": function.get("parameters")
                        or {"type": "object", "properties": {}},
                    }
                )
            else:
                response_tools.append(tool)
        instruction_text = "\n\n".join(instructions) or None
        return instruction_text, input_items, response_tools

    async def _call_responses(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        headers: dict[str, str],
    ) -> ChatResponse:
        instructions, input_items, response_tools = self._responses_payload(
            messages, tools
        )
        kwargs: dict[str, Any] = {
            "model": model,
            "input": input_items,
            "extra_headers": headers,
        }
        if instructions:
            kwargs["instructions"] = instructions
        if response_tools:
            kwargs["tools"] = response_tools
            kwargs["tool_choice"] = "auto"
        response = await self._client.responses.create(**kwargs)
        return _parse_responses_response(response)

    async def _chat_with_models(
        self,
        models: list[ModelSpec],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        headers: dict[str, str],
    ) -> ChatResponse:
        last_error: Exception | None = None
        for spec in models:
            try:
                if spec.api == "responses":
                    parsed = await self._call_responses(
                        spec.id, messages, tools, headers
                    )
                else:
                    parsed = await self._call_chat_completions(
                        spec.id, messages, tools, headers
                    )
            except Exception as exc:
                last_error = exc
                self._model_cooldowns[spec.id] = (
                    time.monotonic() + self._model_failure_cooldown_seconds
                )
                continue
            self.last_model_used = spec.id
            self._model_cooldowns.pop(spec.id, None)
            return parsed
        if last_error is not None:
            raise last_error
        raise LLMConfigError("no LLM models configured")

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        session_id: str | None = None,
    ) -> ChatResponse:
        headers = {"x-opencode-session": session_id or self.session_id}
        if not self.auto_free_models:
            specs = [ModelSpec(id=model) for model in self.models]
            return await self._chat_with_models(specs, messages, tools, headers)

        first_models = await self._candidate_free_models()
        tried = {spec.id for spec in first_models}
        last_error: Exception | None = None
        if first_models:
            try:
                return await self._chat_with_models(
                    first_models, messages, tools, headers
                )
            except Exception as exc:
                last_error = exc
        try:
            refreshed = await self._candidate_free_models(force_refresh=True)
        except LLMConfigError:
            refreshed = []
        new_models = [spec for spec in refreshed if spec.id not in tried]
        if new_models:
            try:
                return await self._chat_with_models(
                    new_models, messages, tools, headers
                )
            except Exception as exc:
                last_error = exc
        if last_error is not None:
            raise last_error
        raise LLMConfigError("no free LLM models available")


def create_llm_client(settings: BrainSettings, env: Mapping[str, str]) -> LLMClient:
    api_key = env.get(settings.api_key_env)
    if not api_key:
        raise LLMConfigError(
            f"environment variable {settings.api_key_env} is not set; "
            "it is required for LLM calls"
        )
    configured_model = str(settings.model or "").strip()
    auto_free_models = not configured_model or configured_model.lower() == AUTO_MODEL
    return LLMClient(
        model=AUTO_MODEL if auto_free_models else configured_model,
        fallback_models=[] if auto_free_models else list(settings.fallback_models),
        auto_free_models=auto_free_models,
        base_url=settings.base_url,
        api_key=api_key,
    )
