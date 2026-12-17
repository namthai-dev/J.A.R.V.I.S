"""Declarative async HTTP crawler driven by source YAML."""

from __future__ import annotations

import asyncio
import os
import time
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jsonpath_ng
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_exponential

from jarvis.config.schemas import AuthConfig, EndpointConfig, ExtractSpec, SourceConfig
from jarvis.crawlers.base import CrawlError, CrawlResult, RawCapture
from jarvis.state import StateStore

# Some public APIs (e.g. Arctic Shift) return 422 for transient overload/backpressure.
RETRYABLE_STATUS_CODES = {422, 429, 500, 502, 503, 504}
DEFAULT_MAX_CONCURRENT_ENDPOINTS = 4


class _RetryableCrawlError(CrawlError):
    pass


class RateLimiter:
    """Spaces requests so they do not exceed a configured rate."""

    def __init__(self, rate_per_second: float | None) -> None:
        self._interval = 1.0 / rate_per_second if rate_per_second else 0.0
        self._next_at = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        if self._interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            scheduled = max(now, self._next_at)
            self._next_at = scheduled + self._interval
        delay = scheduled - now
        if delay > 0:
            await asyncio.sleep(delay)


def join_url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def extract_records(payload: Any, spec: ExtractSpec) -> list[dict[str, Any]]:
    """Apply a declarative JSONPath mapping to an API payload."""
    if spec.records_path is None:
        raise CrawlError("records_path is required for JSON extraction")
    items: list[Any] = []
    for match in jsonpath_ng.parse(spec.records_path).find(payload):
        value = match.value
        if isinstance(value, list):
            items.extend(value)
        elif value is not None:
            items.append(value)

    field_expressions = {name: jsonpath_ng.parse(path) for name, path in spec.fields.items()}
    records: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, (dict, list)):
            continue
        record: dict[str, Any] = {}
        for name, expression in field_expressions.items():
            matches = expression.find(item)
            record[name] = matches[0].value if matches else None
        records.append(record)
    return records


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_feed_document(text: str) -> list[dict[str, Any]]:
    """Parse an RSS or Atom document into a list of flat item dictionaries."""
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise CrawlError(f"response is not valid RSS/Atom XML: {exc}") from exc
    root_tag = _local_tag(root.tag).lower()
    if root_tag == "rss":
        channel = next(
            (child for child in root if _local_tag(child.tag).lower() == "channel"),
            None,
        )
        if channel is None:
            raise CrawlError("RSS document has no channel element")
        item_elements = [
            child for child in channel if _local_tag(child.tag).lower() == "item"
        ]
    elif root_tag == "feed":
        item_elements = [
            child for child in root if _local_tag(child.tag).lower() == "entry"
        ]
    else:
        raise CrawlError(f"unsupported feed root element: {root_tag}")

    items: list[dict[str, Any]] = []
    for element in item_elements:
        values: dict[str, Any] = {}
        for child in element:
            name = _local_tag(child.tag)
            text = (child.text or "").strip()
            if name == "link" and not text:
                text = (child.attrib.get("href") or "").strip()
            if name not in values or not values[name]:
                values[name] = text
        items.append(values)
    return items


def extract_feed_records(
    items: list[dict[str, Any]], spec: ExtractSpec
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for item in items:
        record: dict[str, Any] = {}
        for name, path in spec.fields.items():
            value = item.get(path)
            record[name] = value if value not in ("", None) else None
        if any(value is not None for value in record.values()):
            records.append(record)
    return records


def _resolve_secret(env: Mapping[str, str], env_name: str) -> str:
    try:
        return env[env_name]
    except KeyError as exc:
        raise CrawlError(f"environment variable {env_name} is not set") from exc


def _resolve_auth(
    auth: AuthConfig | None, env: Mapping[str, str]
) -> tuple[dict[str, str], httpx.Auth | None]:
    if auth is None or auth.type == "none":
        return {}, None
    if auth.type == "bearer":
        assert auth.token_env is not None
        token = _resolve_secret(env, auth.token_env)
        return {"Authorization": f"Bearer {token}"}, None
    if auth.type == "api_key":
        assert auth.key_env is not None
        key = _resolve_secret(env, auth.key_env)
        return {auth.header: key}, None
    if auth.type == "basic":
        assert auth.username_env is not None and auth.password_env is not None
        username = _resolve_secret(env, auth.username_env)
        password = _resolve_secret(env, auth.password_env)
        return {}, httpx.BasicAuth(username, password)
    raise CrawlError(f"unsupported auth type: {auth.type}")


class ApiCrawler:
    def __init__(
        self,
        source: SourceConfig,
        *,
        env: Mapping[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_backoff_seconds: float = 0.5,
        state_store: StateStore | None = None,
        max_concurrent_endpoints: int = DEFAULT_MAX_CONCURRENT_ENDPOINTS,
    ) -> None:
        if source.api is None:
            raise CrawlError(f"source {source.id!r} has no api config")
        self.source = source
        self.api = source.api
        self.env = env if env is not None else os.environ
        self.transport = transport
        self.retry_backoff_seconds = retry_backoff_seconds
        self.state_store = state_store
        self.max_concurrent_endpoints = max(1, int(max_concurrent_endpoints))
        self.rate_limiter = RateLimiter(self.api.rate_limit_per_second)

    async def crawl(self) -> CrawlResult:
        timeout = httpx.Timeout(self.api.timeout_seconds)
        semaphore = asyncio.Semaphore(self.max_concurrent_endpoints)
        async with httpx.AsyncClient(
            timeout=timeout, transport=self.transport, follow_redirects=True
        ) as client:

            async def fetch(
                endpoint: EndpointConfig,
            ) -> tuple[list[dict[str, Any]], list[RawCapture], bool]:
                async with semaphore:
                    return await self._fetch_endpoint(client, endpoint)

            raw_results = await asyncio.gather(
                *(fetch(endpoint) for endpoint in self.api.endpoints),
                return_exceptions=True,
            )
        endpoint_results: list[tuple[list[dict[str, Any]], list[RawCapture], bool]] = []
        for result in raw_results:
            if isinstance(result, BaseException):
                raise result
            endpoint_results.append(result)

        records: list[dict[str, Any]] = []
        captures: list[RawCapture] = []
        incremental_applied = False
        for endpoint_records, endpoint_captures, used_incremental in endpoint_results:
            records.extend(endpoint_records)
            captures.extend(endpoint_captures)
            incremental_applied = incremental_applied or used_incremental

        if self.state_store is not None:
            timestamp = datetime.now(UTC).isoformat()
            for endpoint in self.api.endpoints:
                if endpoint.incremental is not None:
                    self.state_store.set_last_success(
                        self.source.id, endpoint.name, timestamp
                    )
        return CrawlResult(
            records=records,
            raw=captures,
            via="api",
            incremental_applied=incremental_applied,
        )

    def _build_params(self, endpoint: EndpointConfig) -> tuple[dict[str, Any], bool]:
        params = dict(endpoint.params)
        incremental = endpoint.incremental
        if incremental is None or self.state_store is None:
            return params, False
        since_iso = self.state_store.get_last_success(self.source.id, endpoint.name)
        if not since_iso:
            return params, False
        try:
            since = datetime.fromisoformat(since_iso)
            if since.tzinfo is None:
                since = since.replace(tzinfo=UTC)
        except ValueError as exc:
            raise CrawlError(
                f"{endpoint.name}: invalid stored state timestamp: {since_iso!r}"
            ) from exc
        adjusted = since.astimezone(UTC) - timedelta(seconds=incremental.overlap_seconds)
        base = str(params.get(incremental.param, ""))
        try:
            rendered = incremental.template.format(
                since_unix=int(adjusted.timestamp()),
                since_iso=adjusted.isoformat(),
                since_date=adjusted.strftime("%Y-%m-%d"),
                base=base,
            )
        except (KeyError, ValueError, IndexError) as exc:
            raise CrawlError(
                f"{endpoint.name}: failed to render incremental template: {exc}"
            ) from exc
        params[incremental.param] = rendered
        return params, True

    async def _fetch_endpoint(
        self, client: httpx.AsyncClient, endpoint: EndpointConfig
    ) -> tuple[list[dict[str, Any]], list[RawCapture], bool]:
        url = join_url(self.api.base_url, endpoint.path)
        auth_headers, auth = _resolve_auth(endpoint.auth, self.env)
        headers = {**endpoint.headers, **auth_headers}
        base_params, incremental_used = self._build_params(endpoint)

        pagination = endpoint.pagination
        page_count = pagination.max_pages if pagination is not None else 1
        records: list[dict[str, Any]] = []
        captures: list[RawCapture] = []

        for page_offset in range(page_count):
            params = dict(base_params)
            if pagination is not None:
                params[pagination.param] = pagination.start_page + page_offset
            raw = await self._request_with_retry(
                client, endpoint, url, headers, auth, params
            )
            captures.append(raw)
            if endpoint.extract.format == "json":
                page_records = extract_records(raw.body, endpoint.extract)
            else:
                page_records = extract_feed_records(raw.body, endpoint.extract)
            records.extend(page_records)
            if pagination is not None and pagination.stop_on_empty and not page_records:
                break
        return records, captures, incremental_used

    async def _request_with_retry(
        self,
        client: httpx.AsyncClient,
        endpoint: EndpointConfig,
        url: str,
        headers: dict[str, str],
        auth: httpx.Auth | None,
        params: dict[str, Any],
    ) -> RawCapture:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(self.api.max_retries + 1),
            wait=wait_exponential(multiplier=self.retry_backoff_seconds, max=8),
            retry=retry_if_exception_type(_RetryableCrawlError),
            reraise=True,
        ):
            with attempt:
                await self.rate_limiter.wait()
                try:
                    response = await client.request(
                        endpoint.method,
                        url,
                        params=params,
                        headers=headers,
                        auth=auth,
                    )
                except httpx.HTTPError as exc:
                    raise _RetryableCrawlError(
                        f"request to {url} failed: {exc.__class__.__name__}: {exc}"
                    ) from exc
                if response.status_code in RETRYABLE_STATUS_CODES:
                    raise _RetryableCrawlError(
                        f"{endpoint.name}: {url} returned retryable HTTP {response.status_code}"
                    )
                if response.status_code >= 400:
                    raise CrawlError(
                        f"{endpoint.name}: {url} returned HTTP {response.status_code}"
                    )
                if endpoint.extract.format == "json":
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise _RetryableCrawlError(
                            f"{endpoint.name}: response from {url} is not valid JSON"
                        ) from exc
                else:
                    try:
                        payload = parse_feed_document(response.text)
                    except CrawlError as exc:
                        raise _RetryableCrawlError(
                            f"{endpoint.name}: {exc}"
                        ) from exc
                return RawCapture(
                    endpoint=endpoint.name,
                    request_url=str(response.request.url),
                    method=endpoint.method,
                    status_code=response.status_code,
                    body=payload,
                )
        raise CrawlError(f"{endpoint.name}: request to {url} failed")  # pragma: no cover
