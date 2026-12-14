"""YAML loading, validation, saving, and history snapshots for configs."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from jarvis.config.schemas import JarvisSettings, SourceConfig


class ConfigError(ValueError):
    """Raised when a config file cannot be read or fails validation."""


def _format_validation_error(exc: ValidationError, what: str) -> str:
    lines = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error.get("loc", ())) or "(root)"
        lines.append(f"  {location}: {error.get('msg', 'invalid value')}")
    return f"invalid {what}:\n" + "\n".join(lines)


def _load_yaml_text(text: str) -> Any:
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML: {exc}") from exc


def _snapshot_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def validate_source_data(data: dict[str, Any]) -> SourceConfig:
    """Validate an already-parsed source mapping."""
    if not isinstance(data, dict):
        raise ConfigError("invalid source config (SourceConfig): top-level must be a mapping")
    try:
        return SourceConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(_format_validation_error(exc, "source config (SourceConfig)")) from exc


def validate_source_yaml(text: str) -> SourceConfig:
    """Parse and validate a source YAML document."""
    data = _load_yaml_text(text)
    return validate_source_data(data)


def load_source_file(path: Path) -> SourceConfig:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read source config {path}: {exc}") from exc
    try:
        return validate_source_yaml(text)
    except ConfigError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def load_sources(config_dir: Path) -> list[SourceConfig]:
    """Load all source configs from <config_dir>/sources/*.yml."""
    sources_dir = config_dir / "sources"
    if not sources_dir.exists():
        return []
    paths = sorted([*sources_dir.glob("*.yml"), *sources_dir.glob("*.yaml")])
    sources: list[SourceConfig] = []
    seen: dict[str, Path] = {}
    for path in paths:
        source = load_source_file(path)
        if source.id in seen:
            raise ConfigError(
                f"duplicate source id '{source.id}' in {seen[source.id]} and {path}"
            )
        seen[source.id] = path
        sources.append(source)
    return sorted(sources, key=lambda s: s.id)


def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _snapshot_file(config_dir: Path, existing: Path, history_subdir: str) -> None:
    if not existing.exists():
        return
    history_dir = config_dir / ".history" / history_subdir
    history_dir.mkdir(parents=True, exist_ok=True)
    target = history_dir / f"{_snapshot_timestamp()}.yml"
    counter = 1
    while target.exists():
        target = history_dir / f"{_snapshot_timestamp()}-{counter}.yml"
        counter += 1
    target.write_text(existing.read_text(encoding="utf-8"), encoding="utf-8")


def save_source(config_dir: Path, source: SourceConfig) -> Path:
    """Validate, snapshot any previous version, and write the source YAML."""
    sources_dir = config_dir / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    path = sources_dir / f"{source.id}.yml"
    _snapshot_file(config_dir, path, f"sources/{source.id}")
    data = source.model_dump(mode="json", exclude_none=True)
    path.write_text(_dump_yaml(data), encoding="utf-8")
    return path


def delete_source(config_dir: Path, source_id: str) -> Path:
    """Snapshot a source config to history, then delete it. Returns the snapshot path."""
    sources_dir = config_dir / "sources"
    candidates = [sources_dir / f"{source_id}.yml", sources_dir / f"{source_id}.yaml"]
    path = next((candidate for candidate in candidates if candidate.exists()), None)
    if path is None:
        raise ConfigError(f"source config not found: {source_id!r}")
    history_dir = config_dir / ".history" / "sources" / source_id
    history_dir.mkdir(parents=True, exist_ok=True)
    snapshot = history_dir / f"{_snapshot_timestamp()}.yml"
    counter = 1
    while snapshot.exists():
        snapshot = history_dir / f"{_snapshot_timestamp()}-{counter}.yml"
        counter += 1
    snapshot.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    path.unlink()
    return snapshot


def load_settings(config_dir: Path) -> JarvisSettings:
    path = config_dir / "jarvis.yml"
    if not path.exists():
        raise ConfigError(f"settings file not found: {path}")
    try:
        data = _load_yaml_text(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read settings file {path}: {exc}") from exc
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: top-level YAML must be a mapping")
    try:
        return JarvisSettings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(
            _format_validation_error(exc, "settings config (JarvisSettings)")
        ) from exc


def save_settings(config_dir: Path, settings: JarvisSettings) -> Path:
    config_dir.mkdir(parents=True, exist_ok=True)
    path = config_dir / "jarvis.yml"
    _snapshot_file(config_dir, path, "jarvis")
    data = settings.model_dump(mode="json", exclude_none=True)
    path.write_text(_dump_yaml(data), encoding="utf-8")
    return path


def merge_patch(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge patch into a copy of base; None values delete keys."""
    result = deepcopy(base)
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_patch(result[key], value)
        elif isinstance(value, dict):
            result[key] = merge_patch({}, value)
        else:
            result[key] = deepcopy(value)
    return result
