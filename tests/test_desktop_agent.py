import copy
import json
from pathlib import Path

import httpx
import pytest
import respx

from jarvis.brain.client import ChatResponse, ToolCall
from jarvis.config.schemas import JarvisSettings
from jarvis.desktop import DesktopAgent, DesktopError, validate_allowed_apps

ROBOTS_ALLOW = "User-agent: *\nAllow: /\n"


class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.last_model_used = "fake-desktop-model"

    async def chat(self, messages, tools=None, session_id=None):
        self.calls.append(
            {
                "messages": copy.deepcopy(messages),
                "tools": tools,
                "session_id": session_id,
            }
        )
        if not self.responses:
            return ChatResponse(content="no more responses", tool_calls=[])
        return self.responses.pop(0)


def tool_call(call_id, name, arguments):
    return ToolCall(id=call_id, name=name, arguments=arguments)


class FakeSession:
    def __init__(self):
        self.url = "about:blank"
        self.actions = []
        self.closed = False
        self.started = False
        self.copied = []
        self.snapshot_text = "Portal page with a search form."
        self.search_results_payload = [
            {
                "title": "Mini PC search filter link",
                "url": "https://search.example.com/find?q=mini+pc",
            },
            {
                "title": "Mini PC buying guide",
                "url": "https://portal.example.com/mini-pc-guide",
            },
        ]
        self.tabs = [{"index": 0, "title": "Portal", "url": "about:blank"}]

    async def start(self):
        self.started = True
        self.actions.append(("start",))

    async def goto(self, url):
        self.actions.append(("goto", url))
        self.url = url

    async def click(self, selector):
        self.actions.append(("click", selector))

    async def fill(self, selector, text):
        self.actions.append(("fill", selector, text))

    async def press(self, selector, key):
        self.actions.append(("press", selector, key))

    async def wait(self, seconds):
        self.actions.append(("wait", seconds))

    async def wait_for(self, selector, timeout_ms=10000):
        self.actions.append(("wait_for", selector, timeout_ms))

    async def current_url(self):
        return self.url

    async def snapshot(self, max_chars=8000):
        return self.snapshot_text[:max_chars]

    async def capture_data(self, *, max_chars=50000, max_links=200):
        self.actions.append(("capture_data",))
        text = self.snapshot_text[:max_chars]
        return {
            "url": self.url,
            "title": "Portal Page",
            "text": text,
            "char_count": len(text),
            "links": [{"text": "Guide", "url": "https://portal.example.com/guide"}][
                :max_links
            ],
            "forms": [],
        }

    async def search_results(self, max_results=300):
        return list(self.search_results_payload)

    async def screenshot(self, path: Path):
        self.actions.append(("screenshot", str(path)))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fake-png")
        return path

    async def list_tabs(self):
        return list(self.tabs)

    async def new_tab(self, url=None):
        self.actions.append(("new_tab", url))
        self.url = url or "about:blank"
        self.tabs.append(
            {"index": len(self.tabs), "title": "New Tab", "url": self.url}
        )
        return len(self.tabs) - 1

    async def select_tab(self, index):
        self.actions.append(("select_tab", index))
        self.url = self.tabs[index]["url"]

    async def copy_text(self, text):
        self.copied.append(text)
        self.actions.append(("copy", text))
        return True

    async def close(self):
        self.closed = True
        self.actions.append(("close",))


def test_allowed_apps_is_brave_only():
    assert validate_allowed_apps(None) == ("Brave Browser",)
    assert validate_allowed_apps(["Brave Browser"]) == ("Brave Browser",)
    with pytest.raises(DesktopError, match="only Brave Browser"):
        validate_allowed_apps(["Notes"])
    with pytest.raises(DesktopError, match="only Brave Browser"):
        validate_allowed_apps(["Brave Browser", "Terminal"])


def test_desktop_agent_rejects_other_apps_and_invalid_search_url(tmp_path: Path):
    with pytest.raises(DesktopError, match="only Brave Browser"):
        DesktopAgent(data_dir=tmp_path, allowed_apps=["Terminal"])
    with pytest.raises(DesktopError, match="placeholder"):
        DesktopAgent(data_dir=tmp_path, search_url="https://portal.example.com/search")


@respx.mock
async def test_agent_uses_brave_tools_and_logs_run(tmp_path: Path):
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    respx.get("https://search.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Searching in Brave.",
                tool_calls=[
                    tool_call("c1", "brave_search", {"query": "mini pc"}),
                    tool_call("c2", "brave_screenshot", {}),
                ],
            ),
            ChatResponse(
                content="Copying and finishing.",
                tool_calls=[
                    tool_call("c3", "brave_copy", {"text": "Mini PC buying guide"}),
                    tool_call("c4", "brave_list_tabs", {}),
                    tool_call("c5", "brave_new_tab", {"url": "https://portal.example.com/news"}),
                    tool_call("c6", "brave_select_tab", {"index": 0}),
                    tool_call(
                        "c7",
                        "finish",
                        {"result": "Found Mini PC buying guide on the search page."},
                    ),
                ],
            ),
        ]
    )
    agent = DesktopAgent(
        data_dir=tmp_path,
        settings=JarvisSettings(),
        llm=llm,
        session_factory=lambda: session,
        start_url="https://portal.example.com/home",
        search_url="https://search.example.com/find?q={query}",
        allowed_domains=["portal.example.com"],
        max_steps=10,
    )
    record = await agent.run("Find mini PC content in Brave and copy it")

    assert record["status"] == "ok"
    assert record["app"] == "Brave Browser"
    assert record["allowed_apps"] == ["Brave Browser"]
    assert record["result"] == "Found Mini PC buying guide on the search page."
    assert record["model"] == "fake-desktop-model"
    assert record["log_path"] and Path(record["log_path"]).exists()
    saved = json.loads(Path(record["log_path"]).read_text(encoding="utf-8"))
    assert saved["goal"] == "Find mini PC content in Brave and copy it"
    assert [step["tool"] for step in saved["steps"]] == [
        "brave_search",
        "brave_screenshot",
        "brave_copy",
        "brave_list_tabs",
        "brave_new_tab",
        "brave_select_tab",
        "finish",
    ]

    assert ("goto", "https://portal.example.com/home") in session.actions
    assert (
        "goto",
        "https://search.example.com/find?q=mini+pc",
    ) in session.actions
    assert session.copied == ["Mini PC buying guide"]
    screenshot_files = list((tmp_path / "desktop" / "screenshots").rglob("*.png"))
    assert len(screenshot_files) == 1
    assert session.closed is True
    assert session.started is True

    tool_message = llm.calls[1]["messages"][-1]
    # The last message after the first batch is the tool result for c2.
    search_messages = [
        msg
        for msg in llm.calls[1]["messages"]
        if msg.get("role") == "tool" and msg.get("tool_call_id") == "c1"
    ]
    assert search_messages
    payload = json.loads(search_messages[0]["content"])
    assert payload["query"] == "mini pc"
    assert [result["title"] for result in payload["results"]] == [
        "Mini PC buying guide"
    ]
    assert "snapshot" in payload

    # Only Brave Browser was allowed and no other app tools exist.
    first_tools = {tool["function"]["name"] for tool in llm.calls[0]["tools"]}
    assert "brave_goto" in first_tools
    assert "brave_search" in first_tools
    assert "brave_copy" in first_tools
    assert not any(name.startswith("desktop_") for name in first_tools)
    assert tool_message["role"] == "tool"


@respx.mock
async def test_disallowed_domain_goto_is_reported_without_navigating(tmp_path: Path):
    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Trying another site.",
                tool_calls=[
                    tool_call(
                        "c1",
                        "brave_goto",
                        {"url": "https://evil.example.com/page"},
                    )
                ],
            ),
            ChatResponse(
                content="Finishing.",
                tool_calls=[tool_call("c2", "finish", {"result": "Blocked as expected"})],
            ),
        ]
    )
    agent = DesktopAgent(
        data_dir=tmp_path,
        settings=JarvisSettings(),
        llm=llm,
        session_factory=lambda: session,
        start_url="https://portal.example.com/home",
        allowed_domains=["portal.example.com"],
    )
    record = await agent.run("Try to open an external site")
    assert record["result"] == "Blocked as expected"
    goto_actions = [action for action in session.actions if action[0] == "goto"]
    assert goto_actions == [("goto", "https://portal.example.com/home")]
    tool_messages = [
        msg
        for msg in llm.calls[1]["messages"]
        if msg.get("role") == "tool" and msg.get("tool_call_id") == "c1"
    ]
    assert "allowed_domains" in tool_messages[0]["content"]


async def test_search_tool_hidden_when_no_search_url(tmp_path: Path):
    session = FakeSession()
    llm = FakeLLM(
        [
            ChatResponse(
                content="Done.",
                tool_calls=[tool_call("c1", "finish", {"result": "ok"})],
            )
        ]
    )
    agent = DesktopAgent(
        data_dir=tmp_path,
        settings=JarvisSettings(),
        llm=llm,
        session_factory=lambda: session,
    )
    await agent.run("Do nothing")
    tool_names = {tool["function"]["name"] for tool in llm.calls[0]["tools"]}
    assert "brave_search" not in tool_names
    assert "brave_goto" in tool_names


@respx.mock
async def test_capture_brave_pages_saves_capture_and_ingests(tmp_path: Path):
    from jarvis.desktop import capture_brave_pages, ingest_brave_capture
    from jarvis.pipeline.store import FilesystemStore

    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    session = FakeSession()
    capture = await capture_brave_pages(
        ["https://portal.example.com/page"],
        data_dir=tmp_path,
        session_factory=lambda: session,
        wait_seconds=0,
        screenshot=True,
    )
    assert capture["app"] == "Brave Browser"
    assert Path(capture["log_path"]).exists()
    page = capture["pages"][0]
    assert page["status"] == "ok"
    assert page["final_url"] == "https://portal.example.com/page"
    assert page["title"] == "Portal Page"
    assert page["text"] == "Portal page with a search form."
    assert page["links"] == [
        {"text": "Guide", "url": "https://portal.example.com/guide"}
    ]
    assert Path(page["screenshot_path"]).exists()
    assert session.closed is True

    ingested = ingest_brave_capture(tmp_path, capture)
    assert ingested == {"new": 1, "updated": 0, "duplicates": 0}
    records = FilesystemStore(tmp_path).read_records("brave_public_capture")
    assert len(records) == 1
    assert records[0]["data"]["title"] == "Portal Page"
    assert records[0]["via"] == "brave_capture"


@respx.mock
async def test_capture_brave_pages_reports_robots_and_domain_blocks(tmp_path: Path):
    from jarvis.desktop import capture_brave_pages

    respx.get("https://blocked.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    session = FakeSession()
    capture = await capture_brave_pages(
        [
            "https://blocked.example.com/page",
            "https://other.example.com/page",
        ],
        data_dir=tmp_path,
        session_factory=lambda: session,
        wait_seconds=0,
        allowed_domains=["blocked.example.com", "portal.example.com"],
    )
    statuses = [page["status"] for page in capture["pages"]]
    assert statuses == ["blocked", "blocked"]
    assert "robots.txt" in capture["pages"][0]["error"]
    assert "allowed_domains" in capture["pages"][1]["error"]
    assert not any(action[0] == "goto" for action in session.actions)


def test_detect_browser_challenge_variants():
    from jarvis.desktop import detect_browser_challenge

    assert detect_browser_challenge(
        {
            "url": "https://shopee.vn/verify/traffic/error?home_url=...",
            "title": "Shopee",
            "text": "Page Unavailable",
            "forms": [],
        }
    ) == {
        "type": "verification",
        "reason": "verification challenge URL detected: "
        "https://shopee.vn/verify/traffic/error?home_url=...",
    }
    captcha = detect_browser_challenge(
        {
            "url": "https://www.tiktok.com/@tiktok",
            "title": "TikTok",
            "text": "Drag the slider to fit the puzzle",
            "forms": [],
        }
    )
    assert captcha is not None and captcha["type"] == "captcha"
    widget = detect_browser_challenge(
        {
            "url": "https://portal.example.com",
            "title": "Portal",
            "text": "Please verify",
            "forms": [{"id": "captcha_slide_button", "name": "", "text": ""}],
        }
    )
    assert widget is not None and widget["type"] == "captcha"
    login = detect_browser_challenge(
        {
            "url": "https://portal.example.com",
            "title": "Portal",
            "text": "Page Unavailable. Please log in and try again.",
            "forms": [],
        }
    )
    assert login is not None and login["type"] == "login_wall"
    assert (
        detect_browser_challenge(
            {
                "url": "https://portal.example.com",
                "title": "Portal",
                "text": "Normal public page content",
                "forms": [],
            }
        )
        is None
    )


class ChallengeSession(FakeSession):
    def __init__(self, sequence):
        super().__init__()
        self.sequence = list(sequence)

    async def capture_data(self, *, max_chars=50000, max_links=200):
        self.actions.append(("capture_data",))
        item = self.sequence.pop(0) if len(self.sequence) > 1 else self.sequence[0]
        return dict(item)


@respx.mock
async def test_capture_flags_captcha_as_blocked_without_solving(tmp_path: Path):
    from jarvis.desktop import capture_brave_pages, ingest_brave_capture

    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    challenge_page = {
        "url": "https://portal.example.com/page",
        "title": "Portal",
        "text": "Please complete the CAPTCHA to continue.",
        "char_count": 38,
        "links": [],
        "forms": [{"id": "captcha", "name": "", "text": ""}],
    }
    session = ChallengeSession([challenge_page])
    capture = await capture_brave_pages(
        ["https://portal.example.com/page"],
        data_dir=tmp_path,
        session_factory=lambda: session,
        wait_seconds=0,
    )
    page = capture["pages"][0]
    assert page["status"] == "blocked_captcha"
    assert page["challenge"]["type"] == "captcha"
    assert page["manually_verified"] is False
    assert Path(page["screenshot_path"]).exists()
    assert ingest_brave_capture(tmp_path, capture) == {
        "new": 0,
        "updated": 0,
        "duplicates": 0,
    }


@respx.mock
async def test_capture_manual_verification_waits_then_continues(tmp_path: Path):
    from jarvis.desktop import capture_brave_pages

    respx.get("https://portal.example.com/robots.txt").mock(
        return_value=httpx.Response(200, text=ROBOTS_ALLOW)
    )
    challenge_page = {
        "url": "https://portal.example.com/page",
        "title": "Just a moment...",
        "text": "Security verification",
        "char_count": 19,
        "links": [],
        "forms": [],
    }
    clean_page = {
        "url": "https://portal.example.com/page",
        "title": "Portal Page",
        "text": "Public content after manual verification",
        "char_count": 39,
        "links": [],
        "forms": [],
    }
    session = ChallengeSession([challenge_page, clean_page])
    messages: list[str] = []
    capture = await capture_brave_pages(
        ["https://portal.example.com/page"],
        data_dir=tmp_path,
        session_factory=lambda: session,
        wait_seconds=0,
        manual_verification=True,
        manual_timeout=5,
        poll_interval=0.01,
        notify=messages.append,
    )
    page = capture["pages"][0]
    assert page["status"] == "ok"
    assert page["manually_verified"] is True
    assert page["text"] == "Public content after manual verification"
    assert len(messages) == 2
    assert "Challenge detected" in messages[0]
    assert "Challenge cleared manually" in messages[1]
    assert sum(1 for a in session.actions if a[0] == "capture_data") == 2


async def test_capture_manual_verification_rejects_headless(tmp_path: Path):
    from jarvis.desktop import capture_brave_pages

    with pytest.raises(DesktopError, match="visible Brave"):
        await capture_brave_pages(
            ["https://portal.example.com/page"],
            data_dir=tmp_path,
            headless=True,
            manual_verification=True,
        )
