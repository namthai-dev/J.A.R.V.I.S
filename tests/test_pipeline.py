from datetime import UTC, datetime
from pathlib import Path

import pytest

from jarvis.pipeline.normalize import compute_record_id, make_record, normalize_data
from jarvis.pipeline.store import FilesystemStore, StoreError

COLLECTED_AT = datetime(2026, 12, 14, 12, 0, 0, tzinfo=UTC)


def make_source_record(source_id="example_news", data=None, run_id="run-1", via="api"):
    return make_record(
        source_id=source_id,
        data=data if data is not None else {"title": "Hello", "url": "https://example.com/1"},
        run_id=run_id,
        collected_at=COLLECTED_AT,
        via=via,
    )


class TestNormalize:
    def test_normalize_trims_string_values_recursively(self):
        data = {
            "title": "  Hello  ",
            "nested": {"note": " value\n"},
            "tags": [" a ", "b "],
            "count": 3,
            "missing": None,
        }
        assert normalize_data(data) == {
            "title": "Hello",
            "nested": {"note": "value"},
            "tags": ["a", "b"],
            "count": 3,
            "missing": None,
        }

    def test_record_id_deterministic_and_key_order_independent(self):
        first = compute_record_id("src", {"a": 1, "b": "x"})
        second = compute_record_id("src", {"b": "x", "a": 1})
        assert first == second
        assert compute_record_id("other", {"a": 1, "b": "x"}) != first
        assert compute_record_id("src", {"a": 2, "b": "x"}) != first

    def test_make_record_builds_envelope_with_provenance(self):
        record = make_record(
            source_id="example_news",
            data={"title": " Hello "},
            run_id="run-42",
            collected_at=COLLECTED_AT,
            via="api",
        )
        assert record == {
            "id": compute_record_id("example_news", {"title": "Hello"}),
            "source_id": "example_news",
            "run_id": "run-42",
            "collected_at": "2026-12-14T12:00:00+00:00",
            "via": "api",
            "data": {"title": "Hello"},
        }

    def test_identity_record_id_uses_dedupe_fields(self):
        first = compute_record_id(
            "src",
            {"object_id": "42", "title": "Story", "points": 10},
            dedupe_fields=["object_id"],
        )
        second = compute_record_id(
            "src",
            {"object_id": "42", "title": "Story", "points": 999},
            dedupe_fields=["object_id"],
        )
        assert first == second
        other = compute_record_id(
            "src", {"object_id": "43", "title": "Story"}, dedupe_fields=["object_id"]
        )
        assert other != first
        # missing identity fields fall back to content hash
        fallback = compute_record_id(
            "src", {"title": "No id"}, dedupe_fields=["object_id"]
        )
        assert fallback == compute_record_id("src", {"title": "No id"})

    def test_make_record_accepts_iso_string_timestamp(self):
        record = make_record(
            source_id="src",
            data={"a": 1},
            run_id="r",
            collected_at="2026-12-14T12:00:00+00:00",
            via="browser",
        )
        assert record["collected_at"] == "2026-12-14T12:00:00+00:00"


class TestFilesystemStore:
    def test_store_writes_records_and_dedupes(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        first = make_source_record(data={"title": "A", "url": "u1"})
        second = make_source_record(data={"title": "B", "url": "u2"})
        result = store.store([first, second])
        assert result.new == 2
        assert result.duplicates == 0
        assert store.read_records("example_news") == [first, second]

        duplicate = make_source_record(data={"title": "A", "url": "u1"}, run_id="run-2")
        fresh = make_source_record(data={"title": "C", "url": "u3"}, run_id="run-2")
        result = store.store([duplicate, fresh])
        assert result.new == 1
        assert result.duplicates == 1
        stored = store.read_records("example_news")
        assert len(stored) == 3
        assert stored[-1]["data"]["title"] == "C"

    def test_dedupe_persists_across_store_instances(self, tmp_path: Path):
        record = make_source_record()
        FilesystemStore(tmp_path).store([record])

        again = FilesystemStore(tmp_path).store([make_source_record()])
        assert again.new == 0
        assert again.duplicates == 1
        assert len(FilesystemStore(tmp_path).read_records("example_news")) == 1

    def test_read_records_search_limit_and_newest_first(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        store.store(
            [
                make_source_record(data={"title": "Alpha News", "url": "u1"}),
                make_source_record(data={"title": "Beta Report", "url": "u2"}),
                make_source_record(data={"title": "Gamma Alpha", "url": "u3"}),
            ]
        )
        matches = store.read_records("example_news", search="alpha")
        assert [r["data"]["title"] for r in matches] == ["Alpha News", "Gamma Alpha"]

        assert len(store.read_records("example_news", limit=2)) == 2
        newest = store.read_records("example_news", limit=2, newest_first=True)
        assert [r["data"]["title"] for r in newest] == ["Gamma Alpha", "Beta Report"]

    def test_unknown_source_reads_empty(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        assert store.read_records("nope") == []
        assert store.count("nope") == 0

    def test_counts_lists_sources(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        store.store([make_source_record(source_id="a", data={"x": 1})])
        store.store(
            [
                make_source_record(source_id="b", data={"x": 1}),
                make_source_record(source_id="b", data={"x": 2}),
            ]
        )
        assert store.counts() == {"a": 1, "b": 2}

    def test_identity_upsert_updates_existing_record(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        first = make_record(
            source_id="hn",
            data={"object_id": "1", "title": "Story", "points": 10},
            run_id="r1",
            collected_at=COLLECTED_AT,
            via="api",
            dedupe_fields=["object_id"],
        )
        result = store.store([first])
        assert (result.new, result.updated, result.duplicates) == (1, 0, 0)

        updated_data = make_record(
            source_id="hn",
            data={"object_id": "1", "title": "Story", "points": 99},
            run_id="r2",
            collected_at="2026-12-14T13:00:00+00:00",
            via="api",
            dedupe_fields=["object_id"],
        )
        result = store.store([updated_data])
        assert (result.new, result.updated, result.duplicates) == (0, 1, 0)
        records = store.read_records("hn")
        assert len(records) == 1
        assert records[0]["data"]["points"] == 99
        assert records[0]["run_id"] == "r2"
        assert records[0]["collected_at"] == "2026-12-14T13:00:00+00:00"

        identical = make_record(
            source_id="hn",
            data={"object_id": "1", "title": "Story", "points": 99},
            run_id="r3",
            collected_at="2026-12-14T14:00:00+00:00",
            via="api",
            dedupe_fields=["object_id"],
        )
        result = store.store([identical])
        assert (result.new, result.updated, result.duplicates) == (0, 0, 1)
        assert store.read_records("hn")[0]["run_id"] == "r2"

    def test_mixed_batch_counts_are_consistent(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        base = make_record(
            source_id="hn",
            data={"object_id": "1", "title": "Story", "points": 1},
            run_id="r1",
            collected_at=COLLECTED_AT,
            via="api",
            dedupe_fields=["object_id"],
        )
        store.store([base])
        batch = [
            make_record(
                source_id="hn",
                data={"object_id": "1", "title": "Story", "points": 2},
                run_id="r2",
                collected_at=COLLECTED_AT,
                via="api",
                dedupe_fields=["object_id"],
            ),
            make_record(
                source_id="hn",
                data={"object_id": "1", "title": "Story", "points": 2},
                run_id="r2",
                collected_at=COLLECTED_AT,
                via="api",
                dedupe_fields=["object_id"],
            ),
            make_record(
                source_id="hn",
                data={"object_id": "2", "title": "New", "points": 5},
                run_id="r2",
                collected_at=COLLECTED_AT,
                via="api",
                dedupe_fields=["object_id"],
            ),
        ]
        result = store.store(batch)
        assert (result.new, result.updated, result.duplicates) == (1, 1, 1)

    def test_corrupt_record_line_raises(self, tmp_path: Path):
        store = FilesystemStore(tmp_path)
        store.store([make_source_record()])
        records_file = tmp_path / "records" / "example_news" / "records.jsonl"
        with records_file.open("a", encoding="utf-8") as handle:
            handle.write("{not json}\n")
        with pytest.raises(StoreError):
            store.read_records("example_news")
