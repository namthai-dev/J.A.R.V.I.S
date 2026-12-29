import json
from datetime import UTC, datetime
from pathlib import Path

from jarvis.config.loader import save_settings, save_source
from jarvis.config.schemas import JarvisSettings, SourceConfig
from jarvis.web.i18n import SUPPORTED_LANGUAGES, TRANSLATIONS, translate


def test_translations_have_matching_keys_and_supported_languages():
    assert set(SUPPORTED_LANGUAGES) == {"en", "vi"}
    english = set(TRANSLATIONS["en"])
    vietnamese = set(TRANSLATIONS["vi"])
    assert english == vietnamese
    assert all(TRANSLATIONS["en"][key].strip() for key in english)
    assert all(TRANSLATIONS["vi"][key].strip() for key in vietnamese)


def test_translate_formats_params_and_falls_back():
    assert translate("vi", "sidebar.refresh") == "Làm mới dữ liệu"
    assert (
        translate("en", "sidebar.supervisor_online", running=2, total=3)
        == "Supervisor online · 2/3 workers"
    )
    assert (
        translate("vi", "sidebar.supervisor_online", running=2, total=3)
        == "Supervisor trực tuyến · 2/3 worker"
    )
    assert translate("fr", "sidebar.refresh") == "Refresh data"
    assert translate("vi", "missing.key", default="fallback") == "fallback"
    assert translate("vi", "missing.key") == "missing.key"


def _seed_app_env(tmp_path: Path) -> tuple[Path, Path]:
    config_dir = tmp_path / "config"
    data_dir = tmp_path / "data"
    save_settings(config_dir, JarvisSettings())
    save_source(
        config_dir,
        SourceConfig.model_validate(
            {
                "id": "news",
                "name": "News",
                "mode": "api",
                "api": {
                    "base_url": "https://api.example.com/v1",
                    "endpoints": [
                        {
                            "name": "items",
                            "path": "/items",
                            "extract": {
                                "records_path": "$.items",
                                "fields": {"title": "$.title"},
                            },
                        }
                    ],
                },
            }
        ),
    )
    today = datetime.now(UTC).strftime("%Y-%m-%d")
    insights_dir = data_dir / "insights"
    insights_dir.mkdir(parents=True)
    generated_at = datetime.now(UTC).isoformat()
    (insights_dir / f"insight-{today}.json").write_text(
        json.dumps(
            {
                "id": f"insight-{today}",
                "date": today,
                "status": "ok",
                "generated_at": generated_at,
                "model": "test-model",
                "headline": "Seeded headline",
                "content": "### Seeded headline\n\n- Seeded point",
                "languages": ["en", "vi"],
                "versions": {
                    "en": {
                        "headline": "Seeded headline",
                        "content": "### Seeded headline\n\n- Seeded point",
                        "generated_at": generated_at,
                        "model": "test-model",
                    },
                    "vi": {
                        "headline": "Tiêu đề mẫu",
                        "content": "### Tiêu đề mẫu\n\n- Ý mẫu",
                        "generated_at": generated_at,
                        "model": "test-model",
                    },
                },
                "stats": {
                    "sources": 1,
                    "records_total": 3,
                    "records_in_window": 2,
                    "records_used": 2,
                    "runs_failed": 0,
                },
            }
        ),
        encoding="utf-8",
    )
    return config_dir, data_dir


def test_web_api_serves_translations_and_localized_insight(tmp_path: Path, monkeypatch):
    from starlette.testclient import TestClient

    from jarvis.web.api import app

    config_dir, data_dir = _seed_app_env(tmp_path)
    monkeypatch.setenv("JARVIS_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))
    client = TestClient(app)

    assert client.get("/api/health").json() == {"ok": True}
    i18n_payload = client.get("/api/i18n").json()
    assert i18n_payload["default"] == "en"
    assert set(i18n_payload["languages"]) == {"en", "vi"}
    assert i18n_payload["translations"]["vi"]["sidebar.refresh"] == "Làm mới dữ liệu"

    vi_insight = client.get("/api/insight", params={"language": "vi"}).json()
    assert vi_insight["version"]["headline"] == "Tiêu đề mẫu"
    assert vi_insight["needs_generation"] is False

    en_insight = client.get("/api/insight", params={"language": "en"}).json()
    assert en_insight["version"]["headline"] == "Seeded headline"

    source_yaml = client.get("/api/source-yaml/news").json()
    assert "id: news" in source_yaml["yaml"]
    assert client.get("/api/source-yaml/missing").status_code == 404
