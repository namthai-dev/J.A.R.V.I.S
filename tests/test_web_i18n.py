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


def test_streamlit_app_switches_between_english_and_vietnamese(
    tmp_path: Path, monkeypatch
):
    from streamlit.testing.v1 import AppTest

    config_dir, data_dir = _seed_app_env(tmp_path)
    monkeypatch.setenv("JARVIS_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("JARVIS_DATA_DIR", str(data_dir))
    app_path = Path(__file__).parents[1] / "src" / "jarvis" / "web" / "app.py"

    at = AppTest.from_file(str(app_path), default_timeout=30)
    at.run()
    assert not at.exception
    assert any("Daily insight" in block.value for block in at.markdown)
    language_select = next(box for box in at.selectbox if box.key == "jv_lang")
    assert language_select.label == "Language"

    language_select.set_value("vi").run()
    assert not at.exception
    assert any("Góc nhìn hằng ngày" in block.value for block in at.markdown)
    assert any("Tiêu đề mẫu" in block.value for block in at.markdown)
    language_select = next(box for box in at.selectbox if box.key == "jv_lang")
    assert language_select.label == "Ngôn ngữ"
    assert any("Làm mới dữ liệu" in button.label for button in at.button)

    at.radio(key="jv_view").set_value("Ask").run()
    assert not at.exception
    assert any("Hỏi dữ liệu đã thu thập" in block.value for block in at.markdown)
