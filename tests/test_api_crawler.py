import asyncio
import time
from datetime import UTC, datetime

import httpx
import pytest
import respx

from jarvis.config.schemas import SourceConfig
from jarvis.crawlers.api import (
    ApiCrawler,
    CrawlError,
    RateLimiter,
    extract_feed_records,
    extract_records,
    parse_feed_document,
)
from jarvis.state import StateStore


def make_source(**api_overrides) -> SourceConfig:
    api = {
        "base_url": "https://api.example.com/v1",
        "timeout_seconds": 5,
        "max_retries": 2,
        "endpoints": [
            {
                "name": "articles",
                "method": "GET",
                "path": "/articles",
                "params": {"limit": 50},
                "auth": {"type": "bearer", "token_env": "EXAMPLE_API_TOKEN"},
                "extract": {
                    "records_path": "$.data.items",
                    "fields": {
                        "title": "$.title",
                        "url": "$.url",
                        "author": "$.author.name",
                    },
                },
            }
        ],
    }
    api.update(api_overrides)
    return SourceConfig.model_validate(
        {"id": "example_news", "name": "Example News", "mode": "api", "api": api}
    )


class TestExtractRecords:
    def test_extracts_fields_from_records_list(self):
        spec = make_source().api.endpoints[0].extract
        payload = {
            "data": {
                "items": [
                    {"title": "One", "url": "u1", "author": {"name": "Ada"}},
                    {"title": "Two", "url": "u2"},
                ]
            }
        }
        records = extract_records(payload, spec)
        assert records == [
            {"title": "One", "url": "u1", "author": "Ada"},
            {"title": "Two", "url": "u2", "author": None},
        ]

    def test_single_object_records_path(self):
        spec = make_source().api.endpoints[0].extract
        spec = spec.model_copy(update={"records_path": "$.data.item"})
        payload = {"data": {"item": {"title": "Only", "url": "u"}}}
        assert extract_records(payload, spec) == [{"title": "Only", "url": "u", "author": None}]

    def test_no_matches_returns_empty(self):
        spec = make_source().api.endpoints[0].extract
        assert extract_records({"data": {"items": []}}, spec) == []
        assert extract_records({}, spec) == []


class TestRateLimiter:
    async def test_spaces_requests(self):
        limiter = RateLimiter(20.0)
        start = time.monotonic()
        await limiter.wait()
        await limiter.wait()
        assert time.monotonic() - start >= 0.035

    async def test_disabled_limiter_returns_immediately(self):
        limiter = RateLimiter(None)
        start = time.monotonic()
        await limiter.wait()
        await limiter.wait()
        assert time.monotonic() - start < 0.02

    async def test_concurrent_waits_are_spaced(self):
        limiter = RateLimiter(20.0)
        start = time.monotonic()
        await asyncio.gather(limiter.wait(), limiter.wait(), limiter.wait())
        elapsed = time.monotonic() - start
        assert 0.08 <= elapsed < 0.5


class TestApiCrawler:
    @respx.mock
    async def test_crawl_extracts_records_and_sends_auth_and_params(self):
        route = respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": {
                        "items": [{"title": "One", "url": "u1", "author": {"name": "Ada"}}]
                    }
                },
            )
        )
        crawler = ApiCrawler(make_source(), env={"EXAMPLE_API_TOKEN": "secret-token"})
        result = await crawler.crawl()

        assert result.via == "api"
        assert result.records == [{"title": "One", "url": "u1", "author": "Ada"}]
        request = route.calls[0].request
        assert request.url.params["limit"] == "50"
        assert request.headers["Authorization"] == "Bearer secret-token"
        assert result.raw[0].endpoint == "articles"
        assert result.raw[0].status_code == 200

    async def test_fetches_endpoints_concurrently_and_preserves_order(self):
        release = asyncio.Event()
        active = 0
        max_active = 0

        async def handler(request: httpx.Request) -> httpx.Response:
            nonlocal active, max_active
            active += 1
            max_active = max(max_active, active)
            if active >= 2:
                release.set()
            await asyncio.wait_for(release.wait(), timeout=1.0)
            active -= 1
            tag = request.url.params["tag"]
            return httpx.Response(200, json={"data": {"items": [{"title": tag}]}})

        source = SourceConfig.model_validate(
            {
                "id": "multi_source",
                "name": "Multi",
                "mode": "api",
                "api": {
                    "base_url": "https://api.example.com/v1",
                    "max_retries": 0,
                    "endpoints": [
                        {
                            "name": "first",
                            "path": "/items",
                            "params": {"tag": "first"},
                            "extract": {
                                "records_path": "$.data.items",
                                "fields": {"title": "$.title"},
                            },
                        },
                        {
                            "name": "second",
                            "path": "/items",
                            "params": {"tag": "second"},
                            "extract": {
                                "records_path": "$.data.items",
                                "fields": {"title": "$.title"},
                            },
                        },
                    ],
                },
            }
        )
        crawler = ApiCrawler(source, env={}, transport=httpx.MockTransport(handler))
        result = await crawler.crawl()
        assert max_active == 2
        assert [record["title"] for record in result.records] == ["first", "second"]
        assert [capture.endpoint for capture in result.raw] == ["first", "second"]

    @respx.mock
    async def test_merges_endpoint_headers_and_api_key_auth(self):
        source = make_source(
            endpoints=[
                {
                    "name": "feed",
                    "path": "/feed",
                    "headers": {"X-Custom": "yes"},
                    "auth": {"type": "api_key", "key_env": "FEED_KEY", "header": "X-Feed-Key"},
                    "extract": {"records_path": "$.items", "fields": {"title": "$.title"}},
                }
            ]
        )
        route = respx.get("https://api.example.com/v1/feed").mock(
            return_value=httpx.Response(200, json={"items": [{"title": "A"}]})
        )
        crawler = ApiCrawler(source, env={"FEED_KEY": "k-123"})
        result = await crawler.crawl()
        assert result.records == [{"title": "A"}]
        assert route.calls[0].request.headers["X-Feed-Key"] == "k-123"
        assert route.calls[0].request.headers["X-Custom"] == "yes"

    @respx.mock
    async def test_basic_auth(self):
        source = make_source(
            endpoints=[
                {
                    "name": "feed",
                    "path": "/feed",
                    "auth": {"type": "basic", "username_env": "U", "password_env": "P"},
                    "extract": {"records_path": "$.items", "fields": {"title": "$.title"}},
                }
            ]
        )
        route = respx.get("https://api.example.com/v1/feed").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        crawler = ApiCrawler(source, env={"U": "user", "P": "pass"})
        await crawler.crawl()
        assert "Basic " in route.calls[0].request.headers["Authorization"]

    async def test_missing_secret_env_var_raises_clear_error(self):
        crawler = ApiCrawler(make_source(), env={})
        with pytest.raises(CrawlError, match="EXAMPLE_API_TOKEN"):
            await crawler.crawl()

    @respx.mock
    async def test_retries_transient_errors_then_succeeds(self):
        route = respx.get("https://api.example.com/v1/articles").mock(
            side_effect=[
                httpx.Response(503),
                httpx.Response(429),
                httpx.Response(200, json={"data": {"items": [{"title": "Recovered"}]}}),
            ]
        )
        source = make_source(max_retries=2)
        crawler = ApiCrawler(source, env={"EXAMPLE_API_TOKEN": "t"}, retry_backoff_seconds=0)
        result = await crawler.crawl()
        assert result.records[0]["title"] == "Recovered"
        assert route.call_count == 3

    @respx.mock
    async def test_retries_422_backpressure_then_succeeds(self):
        route = respx.get("https://api.example.com/v1/articles").mock(
            side_effect=[
                httpx.Response(422, json={"error": "Timeout. Maybe slow down a bit"}),
                httpx.Response(200, json={"data": {"items": [{"title": "Recovered"}]}}),
            ]
        )
        crawler = ApiCrawler(
            make_source(max_retries=1), env={"EXAMPLE_API_TOKEN": "t"}, retry_backoff_seconds=0
        )
        result = await crawler.crawl()
        assert result.records[0]["title"] == "Recovered"
        assert route.call_count == 2

    @respx.mock
    async def test_exhausted_retries_raise_crawl_error(self):
        route = respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(500)
        )
        crawler = ApiCrawler(
            make_source(max_retries=1), env={"EXAMPLE_API_TOKEN": "t"}, retry_backoff_seconds=0
        )
        with pytest.raises(CrawlError, match="500"):
            await crawler.crawl()
        assert route.call_count == 2

    @respx.mock
    async def test_retries_malformed_rss_then_succeeds(self):
        route = respx.get("https://api.example.com/v1/feed").mock(
            side_effect=[
                httpx.Response(200, text=""),
                httpx.Response(200, text=RSS_XML),
            ]
        )
        source = make_custom_source(
            {
                "path": "/feed",
                "extract": {
                    "format": "rss",
                    "fields": {"title": "title", "url": "link"},
                },
            },
            max_retries=1,
        )
        crawler = ApiCrawler(source, env={}, retry_backoff_seconds=0)
        result = await crawler.crawl()
        assert [record["title"] for record in result.records] == ["First story", "Second story"]
        assert route.call_count == 2

    @respx.mock
    async def test_client_error_does_not_retry(self):
        route = respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(404)
        )
        crawler = ApiCrawler(
            make_source(max_retries=3), env={"EXAMPLE_API_TOKEN": "t"}, retry_backoff_seconds=0
        )
        with pytest.raises(CrawlError, match="404"):
            await crawler.crawl()
        assert route.call_count == 1

    @respx.mock
    async def test_non_json_response_raises_crawl_error(self):
        respx.get("https://api.example.com/v1/articles").mock(
            return_value=httpx.Response(200, text="not json")
        )
        crawler = ApiCrawler(make_source(), env={"EXAMPLE_API_TOKEN": "t"})
        with pytest.raises(CrawlError, match="JSON"):
            await crawler.crawl()

    @respx.mock
    async def test_post_endpoint(self):
        source = make_source(
            endpoints=[
                {
                    "name": "search",
                    "method": "POST",
                    "path": "/search",
                    "params": {"q": "news"},
                    "extract": {"records_path": "$.items", "fields": {"title": "$.title"}},
                }
            ]
        )
        route = respx.post("https://api.example.com/v1/search").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        crawler = ApiCrawler(source, env={})
        await crawler.crawl()
        assert route.called


def make_custom_source(endpoint: dict, **api_overrides) -> SourceConfig:
    base_endpoint = {
        "name": "items",
        "method": "GET",
        "path": "/items",
        "extract": {"records_path": "$.items", "fields": {"title": "$.title"}},
    }
    base_endpoint.update(endpoint)
    api = {
        "base_url": "https://api.example.com/v1",
        "timeout_seconds": 5,
        "max_retries": 0,
        "endpoints": [base_endpoint],
    }
    api.update(api_overrides)
    return SourceConfig.model_validate(
        {"id": "example_news", "name": "Example News", "mode": "api", "api": api}
    )


class TestPagination:
    @respx.mock
    async def test_fetches_pages_until_empty(self):
        route = respx.get("https://api.example.com/v1/items").mock(
            side_effect=[
                httpx.Response(200, json={"items": [{"title": "A"}, {"title": "B"}]}),
                httpx.Response(200, json={"items": [{"title": "C"}]}),
                httpx.Response(200, json={"items": []}),
            ]
        )
        source = make_custom_source(
            {
                "pagination": {
                    "param": "page",
                    "start_page": 0,
                    "max_pages": 5,
                    "stop_on_empty": True,
                }
            }
        )
        crawler = ApiCrawler(source, env={})
        result = await crawler.crawl()
        assert [r["title"] for r in result.records] == ["A", "B", "C"]
        assert [call.request.url.params["page"] for call in route.calls] == ["0", "1", "2"]
        assert len(result.raw) == 3

    @respx.mock
    async def test_respects_max_pages(self):
        route = respx.get("https://api.example.com/v1/items").mock(
            return_value=httpx.Response(200, json={"items": [{"title": "A"}]})
        )
        source = make_custom_source(
            {"pagination": {"param": "page", "start_page": 1, "max_pages": 2}}
        )
        crawler = ApiCrawler(source, env={})
        result = await crawler.crawl()
        assert len(result.records) == 2
        assert [call.request.url.params["page"] for call in route.calls] == ["1", "2"]


class TestIncremental:
    @respx.mock
    async def test_first_run_keeps_base_params_and_records_state(self, tmp_path):
        route = respx.get("https://api.example.com/v1/items").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        source = make_custom_source(
            {
                "params": {"q": "topic:ai stars:>500", "per_page": 3},
                "incremental": {
                    "param": "q",
                    "template": "{base} pushed:>{since_date}",
                    "overlap_seconds": 0,
                },
            }
        )
        state = StateStore(tmp_path)
        crawler = ApiCrawler(source, env={}, state_store=state)
        result = await crawler.crawl()
        assert result.incremental_applied is False
        assert route.calls[0].request.url.params["q"] == "topic:ai stars:>500"
        assert state.get_last_success("example_news", "items") is not None

    @respx.mock
    async def test_second_run_renders_template_with_since_and_overlap(self, tmp_path):
        route = respx.get("https://api.example.com/v1/items").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        source = make_custom_source(
            {
                "params": {"numericFilters": "points>100", "per_page": 3},
                "incremental": {
                    "param": "numericFilters",
                    "template": "{base},created_at_i>{since_unix}",
                    "overlap_seconds": 3600,
                },
            }
        )
        state = StateStore(tmp_path)
        state.set_last_success("example_news", "items", "2026-12-14T12:00:00+00:00")
        crawler = ApiCrawler(source, env={}, state_store=state)
        result = await crawler.crawl()
        assert result.incremental_applied is True
        expected_since = int(
            datetime(2026, 12, 14, 11, 0, tzinfo=UTC).timestamp()
        )
        assert (
            route.calls[0].request.url.params["numericFilters"]
            == f"points>100,created_at_i>{expected_since}"
        )

    @respx.mock
    async def test_date_template_placeholder(self, tmp_path):
        route = respx.get("https://api.example.com/v1/items").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        source = make_custom_source(
            {
                "params": {"q": "topic:ai stars:>500"},
                "incremental": {
                    "param": "q",
                    "template": "{base} pushed:>{since_date}",
                    "overlap_seconds": 0,
                },
            }
        )
        state = StateStore(tmp_path)
        state.set_last_success("example_news", "items", "2026-12-14T12:30:00+00:00")
        crawler = ApiCrawler(source, env={}, state_store=state)
        await crawler.crawl()
        assert (
            route.calls[0].request.url.params["q"]
            == "topic:ai stars:>500 pushed:>2026-12-14"
        )

    @respx.mock
    async def test_invalid_stored_timestamp_raises_crawl_error(self, tmp_path):
        respx.get("https://api.example.com/v1/items").mock(
            return_value=httpx.Response(200, json={"items": []})
        )
        source = make_custom_source(
            {
                "incremental": {
                    "param": "since",
                    "template": "{since_unix}",
                    "overlap_seconds": 0,
                }
            }
        )
        state = StateStore(tmp_path)
        state.set_last_success("example_news", "items", "not-a-timestamp")
        crawler = ApiCrawler(source, env={}, state_store=state)
        with pytest.raises(CrawlError, match="state timestamp"):
            await crawler.crawl()


RSS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Vietnam News</title>
    <item>
      <title>First story</title>
      <link>https://example.com/first</link>
      <pubDate>Mon, 15 Dec 2026 00:00:00 +0000</pubDate>
      <description>Summary one</description>
      <guid>guid-1</guid>
      <category>News</category>
    </item>
    <item>
      <title>Second story</title>
      <link>https://example.com/second</link>
      <pubDate>Mon, 15 Dec 2026 01:00:00 +0000</pubDate>
      <description>Summary two</description>
      <guid>guid-2</guid>
    </item>
  </channel>
</rss>
"""

ATOM_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Atom News</title>
  <entry>
    <title>Atom story</title>
    <link href="https://example.com/atom-story"/>
    <updated>2026-12-15T00:00:00Z</updated>
    <id>tag:example.com,2026:atom-story</id>
    <summary>Atom summary</summary>
  </entry>
</feed>
"""


class TestFeedParsing:
    def test_parses_rss_items(self):
        items = parse_feed_document(RSS_XML)
        assert len(items) == 2
        assert items[0]["title"] == "First story"
        assert items[0]["link"] == "https://example.com/first"
        assert items[0]["category"] == "News"
        spec = make_custom_source(
            {
                "extract": {
                    "format": "rss",
                    "fields": {
                        "title": "title",
                        "url": "link",
                        "published_at": "pubDate",
                        "summary": "description",
                        "guid": "guid",
                        "category": "category",
                    },
                }
            }
        ).api.endpoints[0].extract
        records = extract_feed_records(items, spec)
        assert records[0] == {
            "title": "First story",
            "url": "https://example.com/first",
            "published_at": "Mon, 15 Dec 2026 00:00:00 +0000",
            "summary": "Summary one",
            "guid": "guid-1",
            "category": "News",
        }
        assert records[1]["category"] is None

    def test_parses_atom_entries_and_link_href(self):
        items = parse_feed_document(ATOM_XML)
        assert len(items) == 1
        assert items[0]["link"] == "https://example.com/atom-story"
        spec = make_custom_source(
            {
                "extract": {
                    "format": "atom",
                    "fields": {
                        "title": "title",
                        "url": "link",
                        "published_at": "updated",
                        "guid": "id",
                        "summary": "summary",
                    },
                }
            }
        ).api.endpoints[0].extract
        records = extract_feed_records(items, spec)
        assert records == [
            {
                "title": "Atom story",
                "url": "https://example.com/atom-story",
                "published_at": "2026-12-15T00:00:00Z",
                "guid": "tag:example.com,2026:atom-story",
                "summary": "Atom summary",
            }
        ]

    def test_invalid_xml_raises_crawl_error(self):
        with pytest.raises(CrawlError, match="RSS"):
            parse_feed_document("<rss><channel>")

    @respx.mock
    async def test_crawler_fetches_rss_feed(self):
        respx.get("https://feeds.example.com/rss").mock(
            return_value=httpx.Response(
                200, text=RSS_XML, headers={"content-type": "application/xml"}
            )
        )
        source = SourceConfig.model_validate(
            {
                "id": "vn_news",
                "name": "Vietnam News",
                "mode": "api",
                "api": {
                    "base_url": "https://feeds.example.com",
                    "endpoints": [
                        {
                            "name": "rss",
                            "path": "/rss",
                            "extract": {
                                "format": "rss",
                                "fields": {
                                    "title": "title",
                                    "url": "link",
                                    "published_at": "pubDate",
                                },
                            },
                        }
                    ],
                },
            }
        )
        result = await ApiCrawler(source, env={}).crawl()
        assert [record["title"] for record in result.records] == [
            "First story",
            "Second story",
        ]
        assert result.raw[0].endpoint == "rss"
        assert len(result.raw[0].body) == 2


@respx.mock
async def test_crawler_follows_redirects():
    respx.get("https://api.example.com/v1/old").mock(
        return_value=httpx.Response(
            302, headers={"Location": "https://api.example.com/v1/items"}
        )
    )
    route = respx.get("https://api.example.com/v1/items").mock(
        return_value=httpx.Response(200, json={"items": [{"title": "Moved"}]})
    )
    source = make_custom_source({"path": "/old"})
    result = await ApiCrawler(source, env={}).crawl()
    assert result.records == [{"title": "Moved"}]
    assert route.called
