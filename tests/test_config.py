from pathlib import Path

import pytest
from pydantic import ValidationError

from jarvis.config.loader import (
    ConfigError,
    delete_source,
    load_settings,
    load_source_file,
    load_sources,
    merge_patch,
    save_settings,
    save_source,
    validate_source_yaml,
)
from jarvis.config.schemas import JarvisSettings, SourceConfig


def api_source_dict(**overrides):
    data = {
        "id": "example_news",
        "name": "Example News API",
        "enabled": True,
        "schedule": "0 */6 * * *",
        "mode": "api",
        "api": {
            "base_url": "https://api.example.com/v1",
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
                            "published_at": "$.publishedAt",
                        },
                    },
                }
            ],
        },
    }
    data.update(overrides)
    return data


def browser_source_dict(**overrides):
    data = {
        "id": "legacy_portal",
        "name": "Legacy Portal (no API)",
        "enabled": True,
        "schedule": "0 8 * * *",
        "mode": "browser",
        "browser": {
            "start_url": "https://portal.example.com/reports",
            "goal": "Open the latest monthly report and extract every row of the table.",
            "credentials_env": {
                "username": "PORTAL_USERNAME",
                "password": "PORTAL_PASSWORD",
            },
            "output_schema": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "date": {"type": "string"},
                        "title": {"type": "string"},
                        "status": {"type": "string"},
                        "url": {"type": "string"},
                    },
                    "required": ["date", "title", "url"],
                },
            },
            "guardrails": {
                "allowed_domains": ["portal.example.com"],
                "max_steps": 30,
                "respect_robots_txt": True,
            },
        },
    }
    data.update(overrides)
    return data


class TestSourceSchemas:
    def test_valid_api_source(self):
        source = SourceConfig.model_validate(api_source_dict())
        assert source.id == "example_news"
        assert source.mode == "api"
        endpoint = source.api.endpoints[0]
        assert endpoint.auth.token_env == "EXAMPLE_API_TOKEN"
        assert endpoint.extract.fields["title"] == "$.title"

    def test_valid_browser_source(self):
        source = SourceConfig.model_validate(browser_source_dict())
        assert source.mode == "browser"
        assert source.browser.guardrails.allowed_domains == ["portal.example.com"]

    def test_auto_mode_requires_api_and_browser(self):
        data = api_source_dict(id="auto_src", mode="auto")
        with pytest.raises(ValidationError, match="browser"):
            SourceConfig.model_validate(data)

        data = browser_source_dict(id="auto_src", mode="auto")
        with pytest.raises(ValidationError, match="api"):
            SourceConfig.model_validate(data)

    def test_api_mode_requires_api_section(self):
        data = browser_source_dict(mode="api")
        with pytest.raises(ValidationError, match="api"):
            SourceConfig.model_validate(data)

    def test_browser_mode_requires_browser_section(self):
        data = api_source_dict(mode="browser")
        with pytest.raises(ValidationError, match="browser"):
            SourceConfig.model_validate(data)

    def test_unknown_field_rejected(self):
        data = api_source_dict(unknown_key="nope")
        with pytest.raises(ValidationError):
            SourceConfig.model_validate(data)

    @pytest.mark.parametrize("bad_id", ["Example_News", "has space", "", "-leading", "a/b"])
    def test_invalid_source_id_rejected(self, bad_id):
        with pytest.raises(ValidationError):
            SourceConfig.model_validate(api_source_dict(id=bad_id))

    def test_invalid_cron_rejected(self):
        with pytest.raises(ValidationError, match="schedule"):
            SourceConfig.model_validate(api_source_dict(schedule="not a cron"))

    def test_bearer_auth_requires_token_env(self):
        data = api_source_dict()
        data["api"]["endpoints"][0]["auth"] = {"type": "bearer"}
        with pytest.raises(ValidationError, match="token_env"):
            SourceConfig.model_validate(data)

    def test_api_key_auth_requires_key_env(self):
        data = api_source_dict()
        data["api"]["endpoints"][0]["auth"] = {"type": "api_key"}
        with pytest.raises(ValidationError, match="key_env"):
            SourceConfig.model_validate(data)

    def test_basic_auth_requires_username_and_password_env(self):
        data = api_source_dict()
        data["api"]["endpoints"][0]["auth"] = {"type": "basic", "username_env": "U"}
        with pytest.raises(ValidationError, match="password_env"):
            SourceConfig.model_validate(data)

    def test_invalid_url_rejected(self):
        data = api_source_dict()
        data["api"]["base_url"] = "ftp://example.com"
        with pytest.raises(ValidationError, match="http"):
            SourceConfig.model_validate(data)

    def test_invalid_jsonpath_rejected(self):
        data = api_source_dict()
        data["api"]["endpoints"][0]["extract"]["fields"]["title"] = "$.[bad"
        with pytest.raises(ValidationError, match="JSONPath"):
            SourceConfig.model_validate(data)

    def test_invalid_output_schema_rejected(self):
        data = browser_source_dict()
        data["browser"]["output_schema"] = {"type": "not-a-json-type"}
        with pytest.raises(ValidationError, match="output_schema"):
            SourceConfig.model_validate(data)

    def test_api_requires_at_least_one_endpoint(self):
        data = api_source_dict()
        data["api"]["endpoints"] = []
        with pytest.raises(ValidationError):
            SourceConfig.model_validate(data)

    def test_dedupe_fields_validation(self):
        source = SourceConfig.model_validate(api_source_dict(dedupe_fields=["object_id"]))
        assert source.dedupe_fields == ["object_id"]
        with pytest.raises(ValidationError, match="dedupe_fields"):
            SourceConfig.model_validate(api_source_dict(dedupe_fields=[""]))
        with pytest.raises(ValidationError, match="duplicate"):
            SourceConfig.model_validate(api_source_dict(dedupe_fields=["a", "a"]))

    def test_rss_extract_format(self):
        data = api_source_dict()
        data["api"]["endpoints"][0]["extract"] = {
            "format": "rss",
            "fields": {"title": "title", "url": "link", "published_at": "pubDate"},
        }
        source = SourceConfig.model_validate(data)
        extract = source.api.endpoints[0].extract
        assert extract.format == "rss"
        assert extract.records_path is None

        bad = api_source_dict()
        bad["api"]["endpoints"][0]["extract"] = {
            "format": "rss",
            "fields": {"title": "bad path!"},
        }
        with pytest.raises(ValidationError, match="XML field"):
            SourceConfig.model_validate(bad)

        missing_path = api_source_dict()
        missing_path["api"]["endpoints"][0]["extract"] = {
            "format": "json",
            "fields": {"title": "$.title"},
        }
        with pytest.raises(ValidationError, match="records_path"):
            SourceConfig.model_validate(missing_path)

    def test_pagination_and_incremental_validation(self):
        data = api_source_dict()
        endpoint = data["api"]["endpoints"][0]
        endpoint["pagination"] = {
            "param": "page",
            "start_page": 0,
            "max_pages": 3,
            "stop_on_empty": True,
        }
        endpoint["incremental"] = {
            "param": "numericFilters",
            "template": "{base},created_at_i>{since_unix}",
            "overlap_seconds": 300,
        }
        source = SourceConfig.model_validate(data)
        assert source.api.endpoints[0].pagination.max_pages == 3
        assert source.api.endpoints[0].incremental.overlap_seconds == 300

        for bad_endpoint in (
            {"pagination": {"max_pages": 0}},
            {"incremental": {"param": "q", "template": "no placeholders"}},
            {"incremental": {"param": "q", "template": "{unknown_field}"}},
            {"incremental": {"param": "q", "template": "{since_unix:bad}"}},
        ):
            bad = api_source_dict()
            bad["api"]["endpoints"][0].update(bad_endpoint)
            with pytest.raises(ValidationError):
                SourceConfig.model_validate(bad)


class TestSettingsSchema:
    def test_defaults(self):
        settings = JarvisSettings()
        assert settings.brain.model == "auto"
        assert settings.brain.base_url == "https://opencode.ai/inference/go/openai/v1"
        assert settings.brain.check_interval_minutes == 15
        assert settings.workers.max_instances_per_source == 4
        assert settings.brain.discovery_topics
        assert settings.brain.max_sources == 12
        assert settings.brain.max_discovery_calls_per_cycle == 8

    def test_overrides_and_validation(self):
        settings = JarvisSettings.model_validate(
            {"brain": {"check_interval_minutes": 5}, "workers": {"default_instances": 2}}
        )
        assert settings.brain.check_interval_minutes == 5
        assert settings.workers.default_instances == 2

        with pytest.raises(ValidationError):
            JarvisSettings.model_validate({"brain": {"check_interval_minutes": 0}})
        with pytest.raises(ValidationError):
            JarvisSettings.model_validate({"brain": {"max_sources": 0}})
        with pytest.raises(ValidationError):
            JarvisSettings.model_validate({"brain": {"max_discovery_calls_per_cycle": -1}})


class TestLoader:
    def test_validate_source_yaml_returns_model(self):
        source = validate_source_yaml(
            """
id: legacy_portal
name: Legacy Portal
mode: browser
browser:
  start_url: https://portal.example.com/reports
  goal: Extract the rows.
  output_schema:
    type: array
    items:
      type: object
      properties:
        title: {type: string}
      required: [title]
"""
        )
        assert source.id == "legacy_portal"

    def test_validate_source_yaml_reports_clear_error(self):
        with pytest.raises(ConfigError) as exc:
            validate_source_yaml("id: Bad Id\nname: x\nmode: api\n")
        assert "SourceConfig" in str(exc.value) or "id" in str(exc.value)

    def test_validate_source_yaml_reports_yaml_syntax_error(self):
        with pytest.raises(ConfigError, match="YAML"):
            validate_source_yaml("id: [unterminated")

    def test_load_source_file(self, tmp_path: Path):
        path = tmp_path / "example_news.yml"
        path.write_text(
            "id: example_news\n"
            "name: Example News\n"
            "mode: api\n"
            "api:\n"
            "  base_url: https://api.example.com/v1\n"
            "  endpoints:\n"
            "    - name: articles\n"
            "      path: /articles\n"
            "      extract:\n"
            "        records_path: $.items\n"
            "        fields:\n"
            "          title: $.title\n"
        )
        source = load_source_file(path)
        assert source.id == "example_news"

    def test_load_sources_loads_sorted_and_detects_duplicates(self, tmp_path: Path):
        config_dir = tmp_path
        sources_dir = config_dir / "sources"
        sources_dir.mkdir()
        import yaml

        (sources_dir / "b.yml").write_text(yaml.safe_dump(api_source_dict(id="b_src")))
        (sources_dir / "a.yml").write_text(yaml.safe_dump(api_source_dict(id="a_src")))
        sources = load_sources(config_dir)
        assert [s.id for s in sources] == ["a_src", "b_src"]

        (sources_dir / "dup.yml").write_text(yaml.safe_dump(api_source_dict(id="a_src")))
        with pytest.raises(ConfigError, match="duplicate"):
            load_sources(config_dir)

    def test_save_source_snapshots_previous_version(self, tmp_path: Path):
        config_dir = tmp_path
        source = SourceConfig.model_validate(api_source_dict())
        path = save_source(config_dir, source)
        assert path == config_dir / "sources" / "example_news.yml"
        assert load_source_file(path).name == "Example News API"

        updated = SourceConfig.model_validate(api_source_dict(name="Renamed API"))
        save_source(config_dir, updated)
        assert load_source_file(path).name == "Renamed API"

        history_files = sorted((config_dir / ".history" / "sources" / "example_news").glob("*.yml"))
        assert len(history_files) == 1
        assert "Example News API" in history_files[0].read_text()

    def test_delete_source_snapshots_and_removes(self, tmp_path: Path):
        config_dir = tmp_path
        source = SourceConfig.model_validate(api_source_dict())
        path = save_source(config_dir, source)
        snapshot = delete_source(config_dir, "example_news")
        assert not path.exists()
        assert snapshot.exists()
        assert "Example News API" in snapshot.read_text()
        with pytest.raises(ConfigError, match="not found"):
            delete_source(config_dir, "example_news")

    def test_load_settings_reads_file(self, tmp_path: Path):
        (tmp_path / "jarvis.yml").write_text(
            "brain:\n  model: custom-model\n  check_interval_minutes: 10\n"
            "workers:\n  default_instances: 2\n"
        )
        settings = load_settings(tmp_path)
        assert settings.brain.model == "custom-model"
        assert settings.brain.check_interval_minutes == 10
        assert settings.workers.default_instances == 2

    def test_load_settings_missing_file_errors(self, tmp_path: Path):
        with pytest.raises(ConfigError, match="jarvis.yml"):
            load_settings(tmp_path)

    def test_load_settings_invalid_file_errors(self, tmp_path: Path):
        (tmp_path / "jarvis.yml").write_text("brain:\n  check_interval_minutes: -3\n")
        with pytest.raises(ConfigError):
            load_settings(tmp_path)

    def test_save_settings_snapshots_previous(self, tmp_path: Path):
        initial = JarvisSettings()
        save_settings(tmp_path, initial)
        path = tmp_path / "jarvis.yml"
        assert path.exists()
        assert load_settings(tmp_path) == initial

        changed = JarvisSettings.model_validate({"brain": {"check_interval_minutes": 30}})
        save_settings(tmp_path, changed)
        assert load_settings(tmp_path).brain.check_interval_minutes == 30
        history_files = list((tmp_path / ".history" / "jarvis").glob("*.yml"))
        assert len(history_files) == 1


class TestMergePatch:
    def test_merges_nested_dicts(self):
        base = {"brain": {"model": "a", "cooldown_seconds": 30}, "workers": {"autostart": True}}
        result = merge_patch(base, {"brain": {"cooldown_seconds": 5}})
        assert result == {
            "brain": {"model": "a", "cooldown_seconds": 5},
            "workers": {"autostart": True},
        }

    def test_none_removes_key(self):
        base = {"a": 1, "b": 2}
        assert merge_patch(base, {"b": None}) == {"a": 1}

    def test_does_not_mutate_inputs(self):
        base = {"a": {"x": 1}}
        patch = {"a": {"y": 2}}
        merge_patch(base, patch)
        assert base == {"a": {"x": 1}}
        assert patch == {"a": {"y": 2}}


def test_browser_search_url_validation():
    base = {
        "id": "search_source",
        "name": "Search Source",
        "mode": "browser",
        "browser": {
            "start_url": "https://example.com",
            "goal": "Search and extract",
            "output_schema": {"type": "array", "items": {"type": "object"}},
        },
    }
    valid = SourceConfig.model_validate(
        {**base, "browser": {**base["browser"], "search_url": "https://example.com/search?q={query}"}}
    )
    assert valid.browser is not None
    assert valid.browser.search_url == "https://example.com/search?q={query}"

    with pytest.raises(ValidationError, match="placeholder"):
        SourceConfig.model_validate(
            {**base, "browser": {**base["browser"], "search_url": "https://example.com/search"}}
        )
    with pytest.raises(ValidationError):
        SourceConfig.model_validate(
            {**base, "browser": {**base["browser"], "search_url": "ftp://example.com/?q={query}"}}
        )
