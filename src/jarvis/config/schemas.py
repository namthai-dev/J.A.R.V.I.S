"""Pydantic schemas for global settings and source YAML configs."""

from __future__ import annotations

import re
import string
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

import jsonpath_ng
import jsonschema
from apscheduler.triggers.cron import CronTrigger
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

SourceId = Annotated[
    str,
    StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]*$", min_length=1, max_length=64),
]


def _validate_http_url(value: str, *, field_name: str) -> str:
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        raise ValueError(f"{field_name} must be an http or https URL, got {value!r}")
    return value


def _validate_jsonpath(value: str, *, field_name: str) -> str:
    if not value.strip():
        raise ValueError(f"{field_name} must not be empty")
    try:
        jsonpath_ng.parse(value)
    except Exception as exc:  # jsonpath_ng raises several exception types
        raise ValueError(
            f"{field_name} is not a valid JSONPath expression: {value!r} ({exc})"
        ) from exc
    return value


class Guardrails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allowed_domains: list[str] = Field(default_factory=list)
    max_steps: int = Field(default=30, ge=1, le=200)
    respect_robots_txt: bool = True

    @field_validator("allowed_domains")
    @classmethod
    def _normalize_domains(cls, domains: list[str]) -> list[str]:
        normalized = []
        for domain in domains:
            cleaned = domain.strip().lower()
            if cleaned:
                normalized.append(cleaned)
        return normalized


class AuthConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["none", "bearer", "api_key", "basic"] = "none"
    token_env: str | None = None
    key_env: str | None = None
    header: str = "X-API-Key"
    username_env: str | None = None
    password_env: str | None = None

    @model_validator(mode="after")
    def _validate_fields_for_type(self) -> AuthConfig:
        if self.type == "bearer" and not self.token_env:
            raise ValueError("bearer auth requires token_env")
        if self.type == "api_key" and not self.key_env:
            raise ValueError("api_key auth requires key_env")
        if self.type == "basic":
            if not self.username_env:
                raise ValueError("basic auth requires username_env")
            if not self.password_env:
                raise ValueError("basic auth requires password_env")
        return self


class ExtractSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    format: Literal["json", "rss", "atom"] = "json"
    records_path: str | None = None
    fields: dict[str, str] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_for_format(self) -> ExtractSpec:
        for name, path in self.fields.items():
            if not name.strip():
                raise ValueError("field names must not be empty")
            if self.format == "json":
                _validate_jsonpath(path, field_name=f"fields.{name}")
            elif not re.fullmatch(r"[A-Za-z0-9_.-]+", path):
                raise ValueError(
                    f"fields.{name} must be a plain XML field name for "
                    f"{self.format} feeds"
                )
        if self.format == "json":
            if not self.records_path:
                raise ValueError("records_path is required when format is 'json'")
            _validate_jsonpath(self.records_path, field_name="records_path")
        return self


ALLOWED_INCREMENTAL_PLACEHOLDERS = {"since_unix", "since_iso", "since_date", "base"}


class PaginationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    param: str = Field(default="page", min_length=1)
    start_page: int = Field(default=1, ge=0)
    max_pages: int = Field(default=1, ge=1, le=50)
    stop_on_empty: bool = True


class IncrementalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    param: str = Field(min_length=1)
    template: str = Field(min_length=1)
    overlap_seconds: int = Field(default=0, ge=0, le=604800)

    @field_validator("template")
    @classmethod
    def _validate_template(cls, value: str) -> str:
        try:
            parsed = list(string.Formatter().parse(value))
        except ValueError as exc:
            raise ValueError(f"invalid incremental template: {exc}") from exc
        placeholders: list[str] = []
        for _, field_name, format_spec, conversion in parsed:
            if field_name is None:
                continue
            if not field_name:
                raise ValueError("incremental template contains an empty placeholder")
            if format_spec or conversion:
                raise ValueError(
                    "incremental template placeholders must be plain names "
                    "like {since_unix}"
                )
            placeholders.append(field_name)
        if not placeholders:
            raise ValueError("incremental template must contain at least one placeholder")
        unknown = sorted(set(placeholders) - ALLOWED_INCREMENTAL_PLACEHOLDERS)
        if unknown:
            raise ValueError(
                f"unknown incremental template placeholder(s): {', '.join(unknown)}"
            )
        return value


class EndpointConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    method: Literal["GET", "POST"] = "GET"
    path: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    headers: dict[str, str] = Field(default_factory=dict)
    auth: AuthConfig | None = None
    extract: ExtractSpec
    pagination: PaginationConfig | None = None
    incremental: IncrementalConfig | None = None


class ApiConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str
    endpoints: list[EndpointConfig] = Field(min_length=1)
    timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    max_retries: int = Field(default=3, ge=0, le=10)
    rate_limit_per_second: float | None = Field(default=None, gt=0)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return _validate_http_url(value, field_name="base_url")


class BrowserConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_url: str
    goal: str = Field(min_length=1)
    credentials_env: dict[str, str] = Field(default_factory=dict)
    output_schema: dict[str, Any]
    search_url: str | None = None
    guardrails: Guardrails = Field(default_factory=Guardrails)

    @field_validator("start_url")
    @classmethod
    def _validate_start_url(cls, value: str) -> str:
        return _validate_http_url(value, field_name="start_url")

    @field_validator("search_url")
    @classmethod
    def _validate_search_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if "{query}" not in value:
            raise ValueError("search_url must contain the {query} placeholder")
        _validate_http_url(
            value.replace("{query}", "test"), field_name="search_url"
        )
        return value

    @field_validator("output_schema")
    @classmethod
    def _validate_output_schema(cls, schema: dict[str, Any]) -> dict[str, Any]:
        try:
            validator_cls = jsonschema.validators.validator_for(schema)
            validator_cls.check_schema(schema)
        except jsonschema.SchemaError as exc:
            raise ValueError(f"output_schema is not a valid JSON Schema: {exc.message}") from exc
        return schema


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: SourceId
    name: str = Field(min_length=1)
    enabled: bool = True
    schedule: str = "0 * * * *"
    mode: Literal["api", "browser", "auto"]
    dedupe_fields: list[str] = Field(default_factory=list)
    api: ApiConfig | None = None
    browser: BrowserConfig | None = None

    @field_validator("dedupe_fields")
    @classmethod
    def _validate_dedupe_fields(cls, fields: list[str]) -> list[str]:
        cleaned: list[str] = []
        for field in fields:
            name = field.strip()
            if not name:
                raise ValueError("dedupe_fields entries must not be empty")
            if name in cleaned:
                raise ValueError(f"duplicate dedupe field: {name}")
            cleaned.append(name)
        return cleaned

    @field_validator("schedule")
    @classmethod
    def _validate_schedule(cls, value: str) -> str:
        try:
            CronTrigger.from_crontab(value)
        except ValueError as exc:
            raise ValueError(f"schedule must be a valid 5-field cron expression: {exc}") from exc
        return value

    @model_validator(mode="after")
    def _validate_mode_sections(self) -> SourceConfig:
        if self.mode in {"api", "auto"} and self.api is None:
            raise ValueError(f"mode '{self.mode}' requires an 'api' section")
        if self.mode in {"browser", "auto"} and self.browser is None:
            raise ValueError(f"mode '{self.mode}' requires a 'browser' section")
        return self


class BrainSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str = "https://opencode.ai/inference/go/openai/v1"
    model: str = "auto"
    fallback_models: list[str] = Field(default_factory=list)
    api_key_env: str = "OPENCODE_API_KEY"
    check_interval_minutes: float = Field(default=15.0, gt=0)
    on_worker_complete: bool = True
    max_chain_depth: int = Field(default=5, ge=0)
    cooldown_seconds: float = Field(default=30.0, ge=0)
    max_sources: int = Field(default=12, ge=1, le=100)
    max_discovery_calls_per_cycle: int = Field(default=8, ge=0, le=100)
    discovery_topics: list[str] = Field(
        default_factory=lambda: [
            "ai",
            "machine learning",
            "security",
            "systems programming",
            "web development",
            "developer tools",
        ]
    )

    @field_validator("discovery_topics")
    @classmethod
    def _validate_discovery_topics(cls, topics: list[str]) -> list[str]:
        return [topic.strip() for topic in topics if topic.strip()]

    @field_validator("fallback_models")
    @classmethod
    def _validate_fallback_models(cls, models: list[str]) -> list[str]:
        cleaned: list[str] = []
        for model in models:
            name = model.strip()
            if not name:
                raise ValueError("fallback model names must not be empty")
            if name in cleaned:
                raise ValueError(f"duplicate fallback model: {name}")
            cleaned.append(name)
        return cleaned

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return _validate_http_url(value, field_name="base_url")


class WorkerSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_instances: int = Field(default=1, ge=0)
    max_instances_per_source: int = Field(default=4, ge=1)
    autostart: bool = True

    @model_validator(mode="after")
    def _validate_instance_limits(self) -> WorkerSettings:
        if self.default_instances > self.max_instances_per_source:
            raise ValueError("default_instances must not exceed max_instances_per_source")
        return self


class JarvisSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    brain: BrainSettings = Field(default_factory=BrainSettings)
    workers: WorkerSettings = Field(default_factory=WorkerSettings)
