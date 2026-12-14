"""Normalization, dedupe, and filesystem storage."""

from jarvis.pipeline.normalize import compute_record_id, make_record, normalize_data
from jarvis.pipeline.store import FilesystemStore, StoreError, StoreResult

__all__ = [
    "FilesystemStore",
    "StoreError",
    "StoreResult",
    "compute_record_id",
    "make_record",
    "normalize_data",
]
