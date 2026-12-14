"""Shared crawler result types and errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class CrawlError(RuntimeError):
    """Raised when a crawl cannot complete."""


@dataclass
class RawCapture:
    """Raw payload captured from an upstream endpoint or browser session."""

    endpoint: str
    request_url: str
    method: str
    status_code: int | None
    body: Any
    steps: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "endpoint": self.endpoint,
            "request_url": self.request_url,
            "method": self.method,
            "status_code": self.status_code,
            "body": self.body,
        }
        if self.steps:
            data["steps"] = self.steps
        return data


@dataclass
class CrawlResult:
    records: list[dict[str, Any]]
    raw: list[RawCapture] = field(default_factory=list)
    via: str = "api"
    incremental_applied: bool = False
