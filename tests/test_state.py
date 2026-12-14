from pathlib import Path

from jarvis.state import StateStore


def test_state_store_roundtrip_and_isolation(tmp_path: Path):
    store = StateStore(tmp_path)
    assert store.get_last_success("hn", "front_page") is None

    store.set_last_success("hn", "front_page", "2026-12-14T12:00:00+00:00")
    store.set_last_success("hn", "rising", "2026-12-14T13:00:00+00:00")
    store.set_last_success("other", "feed", "2026-12-14T14:00:00+00:00")

    reopened = StateStore(tmp_path)
    assert reopened.get_last_success("hn", "front_page") == "2026-12-14T12:00:00+00:00"
    assert reopened.get_last_success("hn", "rising") == "2026-12-14T13:00:00+00:00"
    assert reopened.get_last_success("other", "feed") == "2026-12-14T14:00:00+00:00"
    assert reopened.get_last_success("hn", "missing") is None

    reopened.set_last_success("hn", "front_page", "2026-12-14T15:00:00+00:00")
    assert store.get_last_success("hn", "front_page") == "2026-12-14T15:00:00+00:00"
