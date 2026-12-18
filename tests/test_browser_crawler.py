import copy
import json

import httpx
import pytest
import respx

from jarvis.brain.client import ChatResponse, ToolCall
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.crawlers.base import CrawlError
from jarvis.crawlers.browser import BrowserCrawler

ROBOTS_ALLOW = "User-agent: *\nAllow: /\n"
ROBOTS_BLOCK_SECRET = "User-agent: *\nDisallow: /secret\n"
ROBOTS_BLOCK_ALL = "User-agent: *\nDisallow: /\n"


def browser_source(**browser_overrides) -> SourceConfig:
    browser = {
        "start_url": "https://portal.example.com/reports",
        "goal": "Open the latest monthly report and extract every row (date, title).",
        "credentials_env": {
            "username": "PORTAL_USER",
            "password": "PORTAL_PASS",
        },
        "output_schema": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string"},
                    "title": {"type": "string"},
                },
                "required": ["date", "title"],
            },
        },
        "guardrails": {
            "allowed_domains": ["portal.example.com"],
            "max_steps": 10,
            "respect_robots_txt": True,
        },
    }
    browser.update(browser_overrides)
    return SourceConfig.model_validate(
        {"id": "legacy_portal", "name": "Legacy Portal", "mode": "browser", "browser": browser}
    )


class FakeLLM:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    async def chat(self, messages, tools=None, session_id=None):
        self.calls.append(
            {"messages": copy.deepcopy(messages), "tools": tools, "session_id": session_id}
        )
        if not self.responses:
            return ChatResponse(content="no more responses", tool_calls=[])
        return self.responses.pop(0)


class FakeSession:
    def __init__(self):
        self.url = "about:blank"
        self.started = False
        self.closed = False
        self.actions = []
        self.nav_on_click = None
        self.snapshot_text = "Reports table: 2026-12-01 | Monthly Report"

    async def start(self):
        self.started = True

    async def goto(self, url):
        self.actions.append(("goto", url))
        self.url = url

    async def click(self, selector):
        self.actions.append(("click", selector))
        if self.nav_on_click:
            self.url = self.nav_on_click

    async def fill(self, selector, text):
        self.actions.append(("fill", selector, text))

    async def press(self, selector, key):
        self.actions.append(("press", selector, key))

    async def wait(self, seconds):
        self.actions.append(("wait", seconds))

    async def wait_for(self, selector, timeout_ms=10000):
        self.actions.append(("wait_for", selector, timeout_ms))

    async def snapshot(self, max_chars=8000):
        self.actions.append(("snapshot",))
        return self.snapshot_text[:max_chars]

    async def current_url(self):
        return self.url

    async def close(self):
        self.closed = True


def tool_call(call_id, name, arguments):
    return ToolCall(id=call_id, name=name, arguments=arguments)


@respx.mock
async def test_agent_completes_extraction_flow():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Let me log in.",
                tool_calls=[
                    tool_call(
                        "c1",
                        "browser_fill",
                        {"selector": "#user", "credential": "username"},
                    ),
                    tool_call(
                        "c2",
                        "browser_fill",
                        {"selector": "#pass", "credential": "password"},
                    ),
                    tool_call("c3", "browser_click", {"selector": "#login"}),
                ],
            ),
            ChatResponse(
                content="Extracting rows.",
                tool_calls=[
                    tool_call("c4", "browser_snapshot", {}),
                    tool_call(
                        "c5",
                        "finish",
                        {"records": [{"date": "2026-12-01", "title": "Monthly Report"}]},
                    ),
                ],
            ),
        ]
    )
    source = browser_source()
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={"PORTAL_USER": "alice", "PORTAL_PASS": "s3cret"},
        llm=llm,
        session_factory=lambda: session,
    )
    result = await crawler.crawl()

    assert result.via == "browser"
    assert result.records == [{"date": "2026-12-01", "title": "Monthly Report"}]
    assert len(result.raw) == 1
    capture = result.raw[0]
    assert capture.endpoint == "browser"
    assert capture.request_url == "https://portal.example.com/reports"
    assert capture.body == result.records

    assert session.started is True
    assert session.closed is True
    assert ("goto", "https://portal.example.com/reports") in session.actions
    assert ("fill", "#user", "alice") in session.actions
    assert ("fill", "#pass", "s3cret") in session.actions
    assert ("click", "#login") in session.actions

    # secrets never appear in messages or recorded steps
    serialized_messages = json.dumps(llm.calls[0]["messages"])
    assert "alice" not in serialized_messages
    assert "s3cret" not in serialized_messages
    assert "PORTAL_USER" not in serialized_messages  # only logical credential names are shown
    assert "username" in serialized_messages
    serialized_steps = json.dumps(capture.steps)
    assert "s3cret" not in serialized_steps
    assert "alice" not in serialized_steps
    tool_names = [step["tool"] for step in capture.steps]
    assert "browser_fill" in tool_names
    assert "finish" in tool_names

    # initial prompt includes goal, start url, snapshot, tool schemas
    first_messages = llm.calls[0]["messages"]
    combined = json.dumps(first_messages)
    assert "Open the latest monthly report" in combined
    assert "https://portal.example.com/reports" in combined
    assert "Reports table" in combined
    schema_names = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert {"browser_goto", "browser_snapshot", "browser_fill", "finish"} <= schema_names
    assert "browser_search" not in schema_names
    session_ids = {call["session_id"] for call in llm.calls}
    assert len(session_ids) == 1
    assert next(iter(session_ids)).startswith("browser-")


@respx.mock
async def test_invalid_finish_returns_validation_error_and_agent_retries():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Finishing.",
                tool_calls=[
                    tool_call("c1", "finish", {"records": [{"title": "Missing date"}]})
                ],
            ),
            ChatResponse(
                content="Retrying with valid data.",
                tool_calls=[
                    tool_call(
                        "c2",
                        "finish",
                        {"records": [{"date": "2026-12-01", "title": "Fixed"}]},
                    )
                ],
            ),
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    result = await crawler.crawl()
    assert result.records == [{"date": "2026-12-01", "title": "Fixed"}]
    second_call_messages = llm.calls[1]["messages"]
    tool_message = second_call_messages[-1]
    assert tool_message["role"] == "tool"
    assert "output_schema" in tool_message["content"]
    assert "date" in tool_message["content"]


@respx.mock
async def test_disallowed_domain_goto_is_blocked_and_reported():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Going elsewhere.",
                tool_calls=[
                    tool_call("c1", "browser_goto", {"url": "https://evil.example.com/data"})
                ],
            ),
            ChatResponse(
                content="Okay, stopping.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    result = await crawler.crawl()
    assert result.records == []
    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert goto_actions == [("goto", "https://portal.example.com/reports")]
    tool_message = llm.calls[1]["messages"][-1]
    assert "allowed" in tool_message["content"].lower()


@respx.mock
async def test_start_url_outside_allowed_domains_fails_before_browser_starts():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    source = browser_source(
        guardrails={
            "allowed_domains": ["other.example.com"],
            "max_steps": 10,
            "respect_robots_txt": True,
        }
    )
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={},
        llm=FakeLLM(),
        session_factory=lambda: session,
    )
    with pytest.raises(CrawlError, match="allowed"):
        await crawler.crawl()
    assert session.started is False


@respx.mock
async def test_robots_disallow_blocks_goto():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_BLOCK_SECRET)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Trying secret page.",
                tool_calls=[tool_call("c1", "browser_goto", {"url": "/secret"})],
            ),
            ChatResponse(
                content="Okay.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    await crawler.crawl()
    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert goto_actions == [("goto", "https://portal.example.com/reports")]
    tool_message = llm.calls[1]["messages"][-1]
    assert "robots" in tool_message["content"].lower()


@respx.mock
async def test_start_url_disallowed_by_robots_fails_before_browser_starts():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_BLOCK_ALL)
    )
    session = FakeSession()
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=FakeLLM(),
        session_factory=lambda: session,
    )
    with pytest.raises(CrawlError, match="robots"):
        await crawler.crawl()
    assert session.started is False


@respx.mock
async def test_click_navigation_to_disallowed_domain_aborts():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    session.nav_on_click = "https://evil.example.com/phish"
    llm = FakeLLM(
        [
            ChatResponse(
                content="Clicking.",
                tool_calls=[tool_call("c1", "browser_click", {"selector": "#ext"})],
            )
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    with pytest.raises(CrawlError, match="allowed"):
        await crawler.crawl()
    assert session.closed is True


@respx.mock
async def test_max_steps_enforced():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[tool_call(f"c{i}", "browser_wait", {"seconds": 0.1})],
            )
            for i in range(5)
        ]
    )
    source = browser_source(
        guardrails={
            "allowed_domains": ["portal.example.com"],
            "max_steps": 2,
            "respect_robots_txt": True,
        }
    )
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    with pytest.raises(CrawlError, match="max_steps"):
        await crawler.crawl()
    assert len(llm.calls) == 2
    assert session.closed is True


@respx.mock
async def test_missing_credential_env_fails_crawl():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[
                    tool_call("c1", "browser_fill", {"selector": "#pass", "credential": "password"})
                ],
            )
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={"PORTAL_USER": "alice"},
        llm=llm,
        session_factory=lambda: session,
    )
    with pytest.raises(CrawlError, match="PORTAL_PASS"):
        await crawler.crawl()
    assert session.closed is True


@respx.mock
async def test_fill_requires_one_of_text_or_credential():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[tool_call("c1", "browser_fill", {"selector": "#q"})],
            ),
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    await crawler.crawl()
    tool_message = llm.calls[1]["messages"][-1]
    assert "credential" in tool_message["content"]
    assert "text" in tool_message["content"]


@respx.mock
async def test_relative_urls_resolve_and_default_allowed_domain_is_start_host():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Opening latest.",
                tool_calls=[tool_call("c1", "browser_goto", {"url": "/latest"})],
            ),
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    source = browser_source(
        guardrails={
            "allowed_domains": [],
            "max_steps": 10,
            "respect_robots_txt": True,
        }
    )
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    await crawler.crawl()
    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert goto_actions == [
        ("goto", "https://portal.example.com/reports"),
        ("goto", "https://portal.example.com/latest"),
    ]


@respx.mock
async def test_non_http_goto_rejected():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content=None,
                tool_calls=[
                    tool_call("c1", "browser_goto", {"url": "javascript:alert(1)"})
                ],
            ),
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    crawler = BrowserCrawler(
        browser_source(),
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    await crawler.crawl()
    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert goto_actions == [("goto", "https://portal.example.com/reports")]
    tool_message = llm.calls[1]["messages"][-1]
    assert "error" in tool_message["content"]


class SearchFakeSession(FakeSession):
    def __init__(self):
        super().__init__()
        self.search_results_payload = [
            {
                "title": "Unrelated navigation link",
                "url": "https://portal.example.com/about",
            },
            {
                "title": "Mini PC buying guide",
                "url": "https://portal.example.com/mini-pc-guide",
            },
            {
                "title": "Mini PC search filter",
                "url": "https://search.example.com/find?q=mini+pc",
            },
        ]

    async def search_results(self, max_results=60):
        self.actions.append(("search_results", max_results))
        return list(self.search_results_payload)


@respx.mock
async def test_browser_search_tool_renders_query_and_returns_result_links():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    respx.get("https://search.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = SearchFakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Searching.",
                tool_calls=[
                    tool_call("c1", "browser_search", {"query": "mini pc & laptop"})
                ],
            ),
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    source = browser_source(
        start_url="https://portal.example.com/search",
        search_url="https://search.example.com/find?q={query}",
        goal="Search for mini PC reviews and extract the best result links.",
        guardrails={
            "allowed_domains": ["portal.example.com"],
            "max_steps": 10,
            "respect_robots_txt": True,
        },
    )
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    result = await crawler.crawl()
    assert result.records == []

    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert goto_actions == [
        ("goto", "https://portal.example.com/search"),
        ("goto", "https://search.example.com/find?q=mini+pc+%26+laptop"),
    ]
    tool_message = llm.calls[1]["messages"][-1]
    payload = json.loads(tool_message["content"])
    assert payload["query"] == "mini pc & laptop"
    assert payload["url"] == "https://search.example.com/find?q=mini+pc+%26+laptop"
    assert payload["results"][0]["title"] == "Mini PC buying guide"
    assert payload["results"][1]["title"] == "Unrelated navigation link"
    assert "snapshot" in payload
    first_tools = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert "browser_search" in first_tools


@respx.mock
async def test_wildcard_allowed_domains_permits_external_goto():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    respx.get("https://external.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Opening result.",
                tool_calls=[
                    tool_call(
                        "c1",
                        "browser_goto",
                        {"url": "https://external.example.com/article"},
                    )
                ],
            ),
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c2", "finish", {"records": []})],
            ),
        ]
    )
    source = browser_source(
        guardrails={
            "allowed_domains": ["*"],
            "max_steps": 10,
            "respect_robots_txt": True,
        }
    )
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    await crawler.crawl()
    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert ("goto", "https://external.example.com/article") in goto_actions


@respx.mock
async def test_search_host_is_automatically_allowed_but_other_domains_still_blocked():
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    respx.get("https://search.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = SearchFakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Testing boundaries.",
                tool_calls=[
                    tool_call("c1", "browser_search", {"query": "mini pc"}),
                    tool_call(
                        "c2",
                        "browser_goto",
                        {"url": "https://blocked.example.com/page"},
                    ),
                ],
            ),
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c3", "finish", {"records": []})],
            ),
        ]
    )
    source = browser_source(
        start_url="https://portal.example.com/search",
        search_url="https://search.example.com/find?q={query}",
        guardrails={
            "allowed_domains": ["portal.example.com"],
            "max_steps": 10,
            "respect_robots_txt": True,
        },
    )
    crawler = BrowserCrawler(
        source,
        settings=JarvisSettings(),
        env={},
        llm=llm,
        session_factory=lambda: session,
    )
    await crawler.crawl()
    goto_actions = [a for a in session.actions if a[0] == "goto"]
    assert ("goto", "https://search.example.com/find?q=mini+pc") in goto_actions
    assert ("goto", "https://blocked.example.com/page") not in goto_actions
    tool_messages = [
        message
        for message in llm.calls[1]["messages"]
        if message.get("role") == "tool"
    ]
    blocked_payload = json.loads(tool_messages[-1]["content"])
    assert "allowed_domains" in blocked_payload["error"]
