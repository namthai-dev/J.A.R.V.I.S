"""Structured logging helpers built on structlog."""

from __future__ import annotations

import sys
from typing import Any, TextIO

import structlog


def get_json_logger(stream: TextIO) -> Any:
    """Return a structlog logger writing JSON lines to the given stream."""
    return structlog.wrap_logger(
        structlog.PrintLogger(file=stream),
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(default=str),
        ],
    )


def configure_process_logging(stream: TextIO | None = None) -> Any:
    """Return a JSON-lines logger for a process, writing to stderr by default."""
    return get_json_logger(stream if stream is not None else sys.stderr)
