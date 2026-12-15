"""OpenAI-compatible LLM client wrapper shared by the brain and browser agent."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from jarvis import __version__
from jarvis.config.schemas import BrainSettings

JARVIS_USER_AGENT = f"jarvis/{__version__}"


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


def _parse_response(response: Any) -> ChatResponse:
    message = response.choices[0].message
    tool_calls: list[ToolCall] = []
    for raw_call in getattr(message, "tool_calls", None) or []:
        raw_arguments = raw_call.function.arguments or "{}"
        try:
            parsed = json.loads(raw_arguments)
            if not isinstance(parsed, dict):
                raise ValueError("tool arguments must be a JSON object")
            arguments = parsed
            parse_error = None
        except (json.JSONDecodeError, ValueError) as exc:
            arguments = {}
            parse_error = str(exc)
        tool_calls.append(
            ToolCall(
                id=raw_call.id,
                name=raw_call.function.name,
                arguments=arguments,
                raw_arguments=raw_arguments,
                parse_error=parse_error,
            )
        )
    return ChatResponse(content=message.content, tool_calls=tool_calls)


class LLMClient:
    """Thin wrapper over an OpenAI-compatible async chat completions client.

    The primary model is tried first; if the API call fails (rate limit, quota,
    provider error, invalid response), the remaining models are tried in order.
    """

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        api_key: str | None = None,
        sdk_client: Any | None = None,
        session_id: str | None = None,
        user_agent: str = JARVIS_USER_AGENT,
        fallback_models: list[str] | None = None,
    ) -> None:
        self.model = model
        self.fallback_models = list(fallback_models or [])
        self.models = [model]
        for fallback in self.fallback_models:
            if fallback not in self.models:
                self.models.append(fallback)
        self.base_url = base_url
        self.session_id = session_id or f"jarvis-{uuid.uuid4().hex}"
        self.user_agent = user_agent
        self.last_model_used: str | None = None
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

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        *,
        session_id: str | None = None,
    ) -> ChatResponse:
        headers = {"x-opencode-session": session_id or self.session_id}
        last_error: Exception | None = None
        for model in self.models:
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "extra_headers": headers,
            }
            if tools:
                kwargs["tools"] = tools
            try:
                response = await self._client.chat.completions.create(**kwargs)
                parsed = _parse_response(response)
            except Exception as exc:
                last_error = exc
                continue
            self.last_model_used = model
            return parsed
        if last_error is not None:
            raise last_error
        raise LLMConfigError("no LLM models configured")


def create_llm_client(settings: BrainSettings, env: Mapping[str, str]) -> LLMClient:
    api_key = env.get(settings.api_key_env)
    if not api_key:
        raise LLMConfigError(
            f"environment variable {settings.api_key_env} is not set; "
            "it is required for LLM calls"
        )
    return LLMClient(
        model=settings.model,
        fallback_models=list(settings.fallback_models),
        base_url=settings.base_url,
        api_key=api_key,
    )
