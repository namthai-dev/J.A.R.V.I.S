"""Playwright browser agent driven by the LLM tool-calling loop."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import jsonschema

from jarvis.brain.client import ChatResponse, LLMClient, ToolCall, create_llm_client
from jarvis.config.schemas import BrowserConfig, JarvisSettings, SourceConfig
from jarvis.crawlers.base import CrawlError, CrawlResult, RawCapture

ROBOTS_USER_AGENT = "JarvisBrowser/0.1"

_STRING = {"type": "string"}
_INTEGER = {"type": "integer"}
_NUMBER = {"type": "number"}


@dataclass(frozen=True)
class BrowserToolSpec:
    description: str
    properties: dict[str, dict[str, Any]]
    required: tuple[str, ...] = ()


BROWSER_TOOL_SPECS: dict[str, BrowserToolSpec] = {
    "browser_goto": BrowserToolSpec(
        "Navigate the browser to a URL (absolute or relative to the current page).",
        {"url": _STRING},
        ("url",),
    ),
    "browser_search": BrowserToolSpec(
        "Search using the configured search_url template for a query and return the "
        "search results page snapshot and result links.",
        {"query": _STRING},
        ("query",),
    ),
    "browser_snapshot": BrowserToolSpec(
        "Get a text snapshot of the current page: URL, title, visible text, links, "
        "and form fields.",
        {"max_chars": {**_INTEGER, "description": "Maximum characters to return (default 8000)."}},
    ),
    "browser_click": BrowserToolSpec(
        "Click an element on the page using a CSS selector.",
        {"selector": _STRING},
        ("selector",),
    ),
    "browser_fill": BrowserToolSpec(
        "Type into an input field using a CSS selector. Provide either literal 'text' or a "
        "'credential' name from the configured credentials.",
        {
            "selector": _STRING,
            "text": {**_STRING, "description": "Literal text to type."},
            "credential": {**_STRING, "description": "Configured credential name to type."},
        },
        ("selector",),
    ),
    "browser_press": BrowserToolSpec(
        "Press a key in an element (default key: Enter).",
        {"selector": _STRING, "key": {**_STRING, "description": "Key name, default Enter."}},
        ("selector",),
    ),
    "browser_wait": BrowserToolSpec(
        "Wait for a number of seconds (for pages that load asynchronously).",
        {"seconds": {**_NUMBER, "description": "Seconds to wait (default 1, max 10)."}},
    ),
    "browser_wait_for": BrowserToolSpec(
        "Wait until a CSS selector appears on the page.",
        {
            "selector": _STRING,
            "timeout_ms": {**_INTEGER, "description": "Timeout in milliseconds (default 10000)."},
        },
        ("selector",),
    ),
    "finish": BrowserToolSpec(
        "Finish the task and return the extracted records. They must match the output schema.",
        {"records": {"type": "array", "items": {"type": "object"}}},
        ("records",),
    ),
}

BROWSER_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": spec.description,
            "parameters": {
                "type": "object",
                "properties": spec.properties,
                "required": list(spec.required),
            },
        },
    }
    for name, spec in BROWSER_TOOL_SPECS.items()
]
BROWSER_TOOL_SCHEMA_BY_NAME: dict[str, dict[str, Any]] = {
    schema["function"]["name"]: schema for schema in BROWSER_TOOL_SCHEMAS
}


class RobotsChecker:
    """Fetches and caches robots.txt per origin."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        user_agent: str = ROBOTS_USER_AGENT,
        timeout: float = 10.0,
    ) -> None:
        self._client = httpx.AsyncClient(
            transport=transport, timeout=timeout, follow_redirects=True
        )
        self._cache: dict[str, RobotFileParser | None] = {}
        self.user_agent = user_agent

    async def allowed(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return False
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._cache:
            self._cache[origin] = await self._fetch(origin)
        parser = self._cache[origin]
        if parser is None:
            return True
        return parser.can_fetch(self.user_agent, url)

    async def _fetch(self, origin: str) -> RobotFileParser | None:
        try:
            response = await self._client.get(f"{origin}/robots.txt")
        except httpx.HTTPError:
            return None
        if response.status_code != 200:
            return None
        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        return parser

    async def close(self) -> None:
        await self._client.aclose()


class PlaywrightSession:
    """Real browser session backed by an async Playwright Chromium page."""

    def __init__(self, *, headless: bool = True) -> None:
        self.headless = headless
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self.page: Any = None

    async def start(self) -> None:
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=self.headless)
        self._context = await self._browser.new_context()
        self.page = await self._context.new_page()

    async def goto(self, url: str) -> None:
        await self.page.goto(url, wait_until="domcontentloaded", timeout=30000)

    async def click(self, selector: str) -> None:
        await self.page.click(selector, timeout=10000)

    async def fill(self, selector: str, text: str) -> None:
        await self.page.fill(selector, text, timeout=10000)

    async def press(self, selector: str, key: str) -> None:
        await self.page.press(selector, key, timeout=10000)

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def wait_for(self, selector: str, timeout_ms: int = 10000) -> None:
        await self.page.wait_for_selector(selector, timeout=timeout_ms)

    async def search_results(self, max_results: int = 200) -> list[dict[str, str]]:
        try:
            return await self.page.evaluate(
                """(maxResults) => {
                    const results = [];
                    const seen = new Set();
                    for (const anchor of document.querySelectorAll('a[href]')) {
                        let href = anchor.href || '';
                        if (!/^https?:\\/\\//.test(href)) continue;
                        const text = (anchor.innerText || anchor.textContent || '')
                            .trim().replace(/\\s+/g, ' ');
                        if (text.length < 8) continue;
                        try {
                            const parsed = new URL(href);
                            if (parsed.hostname.endsWith('duckduckgo.com')) {
                                const target = parsed.searchParams.get('uddg');
                                if (target) href = decodeURIComponent(target);
                            }
                        } catch (error) {}
                        const key = href.split('#')[0];
                        if (!key || seen.has(key)) continue;
                        seen.add(key);
                        results.push({title: text.slice(0, 180), url: key});
                        if (results.length >= maxResults) break;
                    }
                    return results;
                }""",
                max_results,
            )
        except Exception:
            return []

    async def snapshot(self, max_chars: int = 8000) -> str:
        url = self.page.url
        title = await self.page.title()
        try:
            text = await self.page.evaluate(
                "() => (document.body ? document.body.innerText : '')"
            )
        except Exception:
            text = ""
        try:
            links = await self.page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]')).slice(0, 50).map(a => ({
                    text: (a.innerText || '').trim().slice(0, 120),
                    href: a.href
                }))"""
            )
        except Exception:
            links = []
        try:
            fields = await self.page.evaluate(
                """() => Array.from(
                    document.querySelectorAll('input,select,textarea,button')
                ).slice(0, 50).map(el => {
                    const tag = el.tagName.toLowerCase();
                    let selector = tag;
                    if (el.id) { selector = '#' + el.id; }
                    else if (el.getAttribute('name')) {
                        selector = tag + '[name="' + el.getAttribute('name') + '"]';
                    }
                    return {
                        tag: tag,
                        type: el.getAttribute('type') || '',
                        selector: selector,
                        text: (
                            el.innerText || el.getAttribute('value') ||
                            el.getAttribute('placeholder') || ''
                        ).trim().slice(0, 80)
                    };
                })"""
            )
        except Exception:
            fields = []
        parts = [f"URL: {url}", f"Title: {title}", "", str(text or "").strip()]
        if links:
            parts.append("\nLinks:")
            parts.extend(f"- {link.get('text', '')}: {link.get('href', '')}" for link in links)
        if fields:
            parts.append("\nForm fields / buttons:")
            parts.extend(
                f"- {field.get('selector', '')} ({field.get('tag', '')} {field.get('type', '')}) "
                f"{field.get('text', '')}".rstrip()
                for field in fields
            )
        return "\n".join(parts)[:max_chars]

    async def current_url(self) -> str:
        return self.page.url if self.page is not None else "about:blank"

    async def close(self) -> None:
        for closer in (self._context, self._browser, self._playwright):
            if closer is None:
                continue
            try:
                await closer.close()
            except Exception:
                pass
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
        self.page = None
        self._context = None
        self._browser = None
        self._playwright = None


class BrowserCrawler:
    def __init__(
        self,
        source: SourceConfig,
        *,
        settings: JarvisSettings | None = None,
        env: Mapping[str, str] | None = None,
        llm: LLMClient | None = None,
        session_factory: Callable[[], Any] | None = None,
        robots_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if source.browser is None:
            raise CrawlError(f"source {source.id!r} has no browser config")
        self.source = source
        self.config: BrowserConfig = source.browser
        self.settings = settings or JarvisSettings()
        self.env = env if env is not None else os.environ
        self.llm = llm
        self.session_factory = session_factory or (lambda: PlaywrightSession())
        self.robots_transport = robots_transport

    # ---- guardrails ------------------------------------------------------

    def _allowed_domains(self) -> list[str]:
        configured = [d.lower().strip() for d in self.config.guardrails.allowed_domains]
        configured = [d for d in configured if d]
        if configured:
            domains = list(configured)
        else:
            host = (urlsplit(self.config.start_url).hostname or "").lower()
            domains = [host] if host else []
        if self.config.search_url and "*" not in domains:
            search_host = (
                urlsplit(self.config.search_url.replace("{query}", "query")).hostname or ""
            ).lower()
            if search_host and search_host not in domains:
                domains.append(search_host)
        return domains

    def _ensure_domain_allowed(self, url: str, allowed_domains: list[str]) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            raise CrawlError(f"URL {url!r} is not an allowed http(s) URL")
        if "*" in allowed_domains:
            return
        host = parts.hostname.lower()
        if not any(host == d or host.endswith("." + d) for d in allowed_domains):
            raise CrawlError(
                f"URL {url!r} is not in allowed_domains ({', '.join(allowed_domains)})"
            )

    async def _ensure_url_allowed(
        self,
        url: str,
        allowed_domains: list[str],
        robots: RobotsChecker,
    ) -> None:
        self._ensure_domain_allowed(url, allowed_domains)
        if self.config.guardrails.respect_robots_txt and not await robots.allowed(url):
            raise CrawlError(f"robots.txt does not allow navigation to {url}")

    def _resolve_credential(self, name: str) -> str:
        env_name = self.config.credentials_env.get(name)
        if not env_name:
            available = ", ".join(sorted(self.config.credentials_env)) or "none"
            raise CrawlError(
                f"unknown credential {name!r}; available credentials: {available}"
            )
        value = self.env.get(env_name)
        if not value:
            raise CrawlError(
                f"environment variable {env_name} is not set "
                f"(required for credential {name!r})"
            )
        return value

    # ---- prompts ---------------------------------------------------------

    def _tool_schemas(self) -> list[dict[str, Any]]:
        return [
            schema
            for name, schema in BROWSER_TOOL_SCHEMA_BY_NAME.items()
            if name != "browser_search" or self.config.search_url
        ]

    def _system_prompt(self, allowed_domains: list[str]) -> str:
        credential_names = ", ".join(sorted(self.config.credentials_env)) or "none"
        schema_text = json.dumps(self.config.output_schema, ensure_ascii=False, indent=2)
        search_hint = ""
        if self.config.search_url:
            search_hint = (
                "- Use browser_search(query) to open the configured search page for a query; "
                "read the returned result links/snapshot and then open relevant links with "
                "browser_goto or browser_click.\n"
            )
        return (
            "You are a browser automation agent extracting structured data from a website.\n"
            f"Goal: {self.config.goal}\n"
            f"Start URL: {self.config.start_url}\n"
            f"Allowed domains: {', '.join(allowed_domains)}. "
            "Never navigate outside these domains.\n"
            f"Available credentials: {credential_names}. Use browser_fill with the credential "
            "parameter to type them; never guess or print credential values.\n"
            "Output schema (the records passed to finish must validate against this JSON Schema):\n"
            f"{schema_text}\n\n"
            "How to work:\n"
            "- Use browser_snapshot to see the current page's visible text, links, "
            "and form fields.\n"
            f"{search_hint}"
            "- Use CSS selectors with browser_click, browser_fill (text or credential), "
            "and browser_press.\n"
            "- Use browser_wait or browser_wait_for when content loads asynchronously.\n"
            "- Stay within the allowed domains and respect robots.txt.\n"
            "- When you have the data, call finish(records) once with the extracted JSON array. "
            "Only include data actually present on the page; do not fabricate records."
        )

    def _initial_prompt(self, snapshot: str) -> str:
        return (
            "The start URL has been opened. Current page snapshot:\n"
            f"{snapshot}\n\n"
            "Extract the data described in the goal, then call finish(records)."
        )

    # ---- tool handling ---------------------------------------------------

    @staticmethod
    def _validate_arguments(name: str, arguments: dict[str, Any]) -> None:
        spec = BROWSER_TOOL_SPECS.get(name)
        if spec is None:
            raise ValueError(f"unknown tool: {name}")
        if not isinstance(arguments, dict):
            raise ValueError("tool arguments must be an object")
        for required in spec.required:
            if required not in arguments:
                raise ValueError(f"missing required argument: {required}")
        unexpected = set(arguments) - set(spec.properties)
        if unexpected:
            raise ValueError(f"unexpected argument(s): {', '.join(sorted(unexpected))}")

    def _validate_records(self, records: Any, schema: dict[str, Any]) -> str | None:
        if not isinstance(records, list):
            return "finish(records) requires records to be a JSON array"
        validator_cls = jsonschema.validators.validator_for(schema)
        errors = sorted(
            validator_cls(schema).iter_errors(records),
            key=lambda error: [str(part) for part in error.absolute_path],
        )
        if not errors:
            return None
        details = []
        for error in errors[:5]:
            path = "/".join(str(part) for part in error.absolute_path) or "(root)"
            details.append(f"{path}: {error.message}")
        return "records do not match output_schema: " + "; ".join(details)

    @staticmethod
    def _sanitize_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(arguments, dict):
            return {}
        if name == "browser_fill" and "credential" in arguments:
            return {
                "selector": arguments.get("selector"),
                "credential": arguments.get("credential"),
            }
        return dict(arguments)

    @staticmethod
    def _append_step(
        steps: list[dict[str, Any]], name: str, arguments: dict[str, Any], content: str
    ) -> None:
        result_text = content if len(content) <= 2000 else content[:2000] + "... (truncated)"
        steps.append({"tool": name, "arguments": arguments, "result": result_text})

    async def _check_current_url(
        self,
        session: Any,
        allowed_domains: list[str],
        robots: RobotsChecker,
    ) -> None:
        current = await session.current_url()
        await self._ensure_url_allowed(current, allowed_domains, robots)

    async def _execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        session: Any,
        allowed_domains: list[str],
        robots: RobotsChecker,
    ) -> dict[str, Any]:
        self._validate_arguments(name, arguments)

        if name == "browser_goto":
            raw_url = arguments["url"]
            if not isinstance(raw_url, str):
                raise ValueError("url must be a string")
            current = await session.current_url()
            base = self.config.start_url if not current or current == "about:blank" else current
            resolved = urljoin(base, raw_url)
            try:
                await self._ensure_url_allowed(resolved, allowed_domains, robots)
            except CrawlError as exc:
                return {"error": str(exc)}
            await session.goto(resolved)
            snapshot = await session.snapshot(max_chars=6000)
            return {"url": resolved, "snapshot": snapshot}

        if name == "browser_search":
            if not self.config.search_url:
                raise ValueError("browser_search is not configured (search_url is not set)")
            query = arguments["query"]
            if not isinstance(query, str) or not query.strip():
                raise ValueError("query must be a non-empty string")
            cleaned_query = query.strip()
            search_url = self.config.search_url.replace(
                "{query}", quote_plus(cleaned_query)
            )
            try:
                await self._ensure_url_allowed(search_url, allowed_domains, robots)
            except CrawlError as exc:
                return {"error": str(exc)}
            await session.goto(search_url)
            await session.wait(1.0)
            snapshot = await session.snapshot(max_chars=10000)
            extract_results = getattr(session, "search_results", None)
            raw_results = (
                await extract_results(max_results=300) if callable(extract_results) else []
            )
            search_base = urlsplit(search_url)
            search_host = (search_base.hostname or "").lower()
            search_path = search_base.path.rstrip("/")

            def is_search_page_link(result: dict[str, Any]) -> bool:
                parsed = urlsplit(str(result.get("url") or ""))
                return (
                    (parsed.hostname or "").lower() == search_host
                    and parsed.path.rstrip("/") == search_path
                )

            raw_results = [
                result
                for result in raw_results
                if not is_search_page_link(result)
            ]
            if raw_results:
                query_tokens = [
                    token for token in cleaned_query.lower().split() if token
                ]

                def relevance(result: dict[str, Any]) -> tuple[int, int]:
                    haystack = f"{result.get('title', '')} {result.get('url', '')}".lower()
                    return (
                        sum(1 for token in query_tokens if token in haystack),
                        len(str(result.get("title") or "")),
                    )

                raw_results = sorted(raw_results, key=relevance, reverse=True)
            return {
                "query": cleaned_query,
                "url": await session.current_url(),
                "results": raw_results[:12],
                "snapshot": snapshot,
            }

        if name == "browser_snapshot":
            max_chars = max(500, min(int(arguments.get("max_chars", 8000)), 20000))
            return {
                "url": await session.current_url(),
                "snapshot": await session.snapshot(max_chars=max_chars),
            }

        if name == "browser_click":
            selector = arguments["selector"]
            if not isinstance(selector, str):
                raise ValueError("selector must be a string")
            await session.click(selector)
            await self._check_current_url(session, allowed_domains, robots)
            return {"ok": True, "url": await session.current_url()}

        if name == "browser_fill":
            selector = arguments["selector"]
            if not isinstance(selector, str):
                raise ValueError("selector must be a string")
            text = arguments.get("text")
            credential = arguments.get("credential")
            if (text is None) == (credential is None):
                return {
                    "error": "'browser_fill' requires exactly one of 'text' or 'credential'"
                }
            if credential is not None:
                value = self._resolve_credential(str(credential))
                await session.fill(selector, value)
            else:
                await session.fill(selector, str(text))
            await self._check_current_url(session, allowed_domains, robots)
            return {"ok": True}

        if name == "browser_press":
            selector = arguments["selector"]
            if not isinstance(selector, str):
                raise ValueError("selector must be a string")
            key = str(arguments.get("key", "Enter"))
            await session.press(selector, key)
            await self._check_current_url(session, allowed_domains, robots)
            return {"ok": True, "url": await session.current_url()}

        if name == "browser_wait":
            seconds = max(0.0, min(float(arguments.get("seconds", 1)), 10.0))
            await session.wait(seconds)
            return {"ok": True}

        if name == "browser_wait_for":
            selector = arguments["selector"]
            if not isinstance(selector, str):
                raise ValueError("selector must be a string")
            timeout_ms = max(1000, min(int(arguments.get("timeout_ms", 10000)), 30000))
            await session.wait_for(selector, timeout_ms=timeout_ms)
            return {"ok": True}

        raise ValueError(f"unknown tool: {name}")

    @staticmethod
    def _assistant_message(response: ChatResponse) -> dict[str, Any]:
        return {
            "role": "assistant",
            "content": response.content,
            "tool_calls": [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": (
                            call.raw_arguments
                            if call.parse_error
                            else json.dumps(call.arguments)
                        ),
                    },
                }
                for call in response.tool_calls
            ],
        }

    # ---- crawl -----------------------------------------------------------

    async def crawl(self) -> CrawlResult:
        allowed_domains = self._allowed_domains()
        self._ensure_domain_allowed(self.config.start_url, allowed_domains)

        robots = RobotsChecker(transport=self.robots_transport)
        try:
            if self.config.guardrails.respect_robots_txt and not await robots.allowed(
                self.config.start_url
            ):
                raise CrawlError(f"robots.txt does not allow {self.config.start_url}")

            llm = self.llm or create_llm_client(self.settings.brain, self.env)
            session = self.session_factory()
            try:
                try:
                    await session.start()
                except CrawlError:
                    raise
                except Exception as exc:
                    raise CrawlError(f"failed to start browser session: {exc}") from exc

                await session.goto(self.config.start_url)
                steps: list[dict[str, Any]] = [
                    {
                        "tool": "browser_goto",
                        "arguments": {"url": self.config.start_url},
                        "result": "ok",
                    }
                ]
                initial_snapshot = await session.snapshot(max_chars=6000)
                llm_session_id = f"browser-{uuid.uuid4().hex}"
                messages: list[dict[str, Any]] = [
                    {"role": "system", "content": self._system_prompt(allowed_domains)},
                    {"role": "user", "content": self._initial_prompt(initial_snapshot)},
                ]

                actions = 0
                max_steps = self.config.guardrails.max_steps
                for _ in range(max_steps):
                    response: ChatResponse = await llm.chat(
                        messages,
                        tools=self._tool_schemas(),
                        session_id=llm_session_id,
                    )
                    if not response.tool_calls:
                        messages.append(
                            {
                                "role": "assistant",
                                "content": response.content or "",
                            }
                        )
                        messages.append(
                            {
                                "role": "user",
                                "content": (
                                    "Continue using the browser tools. When the extraction is "
                                    "complete, call finish(records)."
                                ),
                            }
                        )
                        continue
                    messages.append(self._assistant_message(response))
                    for call in response.tool_calls:
                        actions += 1
                        if actions > max_steps:
                            raise CrawlError(f"browser agent exceeded max_steps ({max_steps})")
                        finish_records = await self._handle_tool_call(
                            call,
                            messages=messages,
                            steps=steps,
                            session=session,
                            allowed_domains=allowed_domains,
                            robots=robots,
                        )
                        if finish_records is not None:
                            capture = RawCapture(
                                endpoint="browser",
                                request_url=self.config.start_url,
                                method="GET",
                                status_code=None,
                                body=finish_records,
                                steps=steps,
                            )
                            return CrawlResult(
                                records=finish_records, raw=[capture], via="browser"
                            )

                raise CrawlError(
                    f"browser agent did not finish within max_steps ({max_steps})"
                )
            finally:
                try:
                    await session.close()
                except Exception:
                    pass
        finally:
            await robots.close()

    async def _handle_tool_call(
        self,
        call: ToolCall,
        *,
        messages: list[dict[str, Any]],
        steps: list[dict[str, Any]],
        session: Any,
        allowed_domains: list[str],
        robots: RobotsChecker,
    ) -> Any:
        """Handle one tool call; returns accepted records if the task is finished."""
        sanitized_args = self._sanitize_arguments(call.name, call.arguments)
        finish_records: Any = None
        if call.parse_error:
            content = json.dumps(
                {"error": f"invalid JSON arguments for {call.name}: {call.parse_error}"}
            )
        elif call.name == "finish":
            try:
                self._validate_arguments("finish", call.arguments)
                records = call.arguments["records"]
            except ValueError as exc:
                content = json.dumps({"error": str(exc)})
            else:
                schema_error = self._validate_records(
                    records, self.config.output_schema
                )
                if schema_error is None:
                    content = json.dumps({"ok": True, "accepted": len(records)})
                    finish_records = records
                else:
                    content = json.dumps({"error": schema_error})
        elif call.name not in BROWSER_TOOL_SPECS:
            content = json.dumps({"error": f"unknown tool: {call.name}"})
        else:
            try:
                payload = await self._execute_tool(
                    call.name,
                    call.arguments,
                    session=session,
                    allowed_domains=allowed_domains,
                    robots=robots,
                )
            except CrawlError:
                raise
            except Exception as exc:
                content = json.dumps(
                    {"error": f"{type(exc).__name__}: {exc}"}, default=str
                )
            else:
                content = json.dumps(payload, ensure_ascii=False, default=str)

        self._append_step(steps, call.name, sanitized_args, content)
        messages.append({"role": "tool", "tool_call_id": call.id, "content": content})
        return finish_records
