"""Record normalization and provenance envelopes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any


def normalize_data(data: dict[str, Any]) -> dict[str, Any]:
    """Return a cleaned copy of extracted data with trimmed string values."""
    return _clean_value(data)


def _clean_value(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        return {str(key): _clean_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean_value(item) for item in value]
    return value


def compute_record_id(
    source_id: str, data: dict[str, Any], dedupe_fields: Sequence[str] | None = None
) -> str:
    """Stable record id used as the dedupe/upsert key.

    When dedupe_fields are configured, the id is derived from those fields'
    values (identity-based); missing values fall back to the content hash.
    """
    fields = list(dedupe_fields or [])
    if fields:
        identity: dict[str, Any] = {}
        complete = True
        for field in fields:
            value = data.get(field)
            if value is None or (isinstance(value, str) and not value.strip()):
                complete = False
                break
            identity[field] = value
        if complete:
            canonical = json.dumps(
                {"identity": identity},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                default=str,
            )
            digest = hashlib.sha256(f"{source_id}\n{canonical}".encode()).hexdigest()[:24]
            return f"{source_id}:{digest}"
    canonical = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    digest = hashlib.sha256(f"{source_id}\n{canonical}".encode()).hexdigest()[:24]
    return f"{source_id}:{digest}"


def format_timestamp(value: datetime | str) -> str:
    if isinstance(value, str):
        return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def make_record(
    *,
    source_id: str,
    data: dict[str, Any],
    run_id: str,
    collected_at: datetime | str,
    via: str,
    dedupe_fields: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Wrap normalized data in the standard record envelope with provenance."""
    normalized = normalize_data(data)
    return {
        "id": compute_record_id(source_id, normalized, dedupe_fields=dedupe_fields),
        "source_id": source_id,
        "run_id": run_id,
        "collected_at": format_timestamp(collected_at),
        "via": via,
        "data": normalized,
    }
