"""Control tools exposed to the brain LLM."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import jsonpath_ng
import yaml
from pydantic import ValidationError

from jarvis.brain.client import JARVIS_USER_AGENT
from jarvis.config.loader import (
    ConfigError,
    delete_source,
    load_settings,
    load_sources,
    merge_patch,
    save_settings,
    save_source,
    validate_source_data,
    validate_source_yaml,
)
from jarvis.config.schemas import JarvisSettings
from jarvis.ipc import IPCError
from jarvis.ipc import request as ipc_request
from jarvis.paths import supervisor_socket
from jarvis.pipeline.store import FilesystemStore
from jarvis.runs import RunStore

SOURCE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

_STRING = {"type": "string"}
_INTEGER = {"type": "integer"}
_BOOLEAN = {"type": "boolean"}
_OBJECT = {"type": "object"}


@dataclass(frozen=True)
class ToolSpec:
    description: str
    properties: dict[str, dict[str, Any]]
    required: tuple[str, ...] = ()


TOOL_SPECS: dict[str, ToolSpec] = {
    "list_workers": ToolSpec("List crawl workers currently managed by the supervisor.", {}),
    "list_processes": ToolSpec(
        "List OS processes known to the supervisor (supervisor and worker processes).", {}
    ),
    "get_run_status": ToolSpec(
        "Get the recorded status, counts, and error for a crawl run.",
        {"run_id": _STRING},
        ("run_id",),
    ),
    "read_run_logs": ToolSpec(
        "Read the tail of a crawl run's structured JSON log.",
        {
            "run_id": _STRING,
            "tail": {**_INTEGER, "description": "Number of trailing log lines (default 200)."},
        },
        ("run_id",),
    ),
    "read_records": ToolSpec(
        "Read normalized records stored for a source.",
        {
            "source_id": _STRING,
            "limit": {
                **_INTEGER,
                "description": "Maximum records to return (default 10, max 100).",
            },
            "search": {
                **_STRING,
                "description": "Case-insensitive substring filter over record data.",
            },
            "newest_first": {
                **_BOOLEAN,
                "description": "Return newest records first (default true).",
            },
        },
        ("source_id",),
    ),
    "read_source_config": ToolSpec(
        "Read the YAML configuration of a source.",
        {"source_id": _STRING},
        ("source_id",),
    ),
    "read_settings": ToolSpec("Read the global J.A.R.V.I.S settings.", {}),
    "trigger_worker": ToolSpec(
        "Trigger an immediate crawl for a source on an available worker.",
        {"source_id": _STRING},
        ("source_id",),
    ),
    "trigger_run": ToolSpec(
        "Trigger an immediate crawl on a specific worker instance of a source.",
        {"source_id": _STRING, "instance": _INTEGER},
        ("source_id", "instance"),
    ),
    "spawn_worker": ToolSpec(
        "Spawn additional worker process(es) for a source.",
        {
            "source_id": _STRING,
            "instances": {**_INTEGER, "description": "How many new workers to spawn (default 1)."},
        },
        ("source_id",),
    ),
    "restart_worker": ToolSpec(
        "Restart all workers for a source (reloads the source config).",
        {"source_id": _STRING},
        ("source_id",),
    ),
    "scale_workers": ToolSpec(
        "Set the total number of worker processes for a source.",
        {"source_id": _STRING, "count": _INTEGER},
        ("source_id", "count"),
    ),
    "stop_worker": ToolSpec(
        "Stop all worker processes for a source.",
        {"source_id": _STRING},
        ("source_id",),
    ),
    "add_worker": ToolSpec(
        "Add a new data source. Provide the full source YAML document as a string; it is "
        "validated, saved to config/sources, and workers are spawned if enabled.",
        {"yaml": {**_STRING, "description": "The source configuration YAML document."}},
        ("yaml",),
    ),
    "update_worker": ToolSpec(
        "Patch an existing source configuration (deep-merged into its YAML), validate, save, "
        "and restart or stop its workers. Use null values to remove keys.",
        {
            "source_id": _STRING,
            "patch": {**_OBJECT, "description": "Partial source config to merge."},
        },
        ("source_id", "patch"),
    ),
    "remove_worker": ToolSpec(
        "Stop a source's workers, snapshot its config to history, and delete the source.",
        {"source_id": _STRING},
        ("source_id",),
    ),
    "update_settings": ToolSpec(
        "Patch global settings (deep-merged into config/jarvis.yml), validate, and save.",
        {"patch": {**_OBJECT, "description": "Partial settings to merge."}},
        ("patch",),
    ),
    "discover_urls": ToolSpec(
        "Search Hacker News and GitHub for public URLs, tools, and API resources matching "
        "a query (useful for discovering new tech data sources).",
        {
            "query": _STRING,
            "limit": {
                **_INTEGER,
                "description": "Maximum candidates to return (default 8, max 20).",
            },
        },
        ("query",),
    ),
    "probe_endpoint": ToolSpec(
        "Fetch a public HTTP(S) URL to inspect status, content type, and a preview of the "
        "response, and optionally test a JSONPath expression before configuring a source.",
        {
            "url": _STRING,
            "params": {**_OBJECT, "description": "Optional query parameters to send."},
            "jsonpath": {
                **_STRING,
                "description": "Optional JSONPath to evaluate against a JSON response.",
            },
        },
        ("url",),
    ),
}


class ControlTools:
    def __init__(
        self,
        *,
        config_dir: Path,
        data_dir: Path,
        run_store: RunStore | None = None,
        store: FilesystemStore | None = None,
        env: Mapping[str, str] | None = None,
    ) -> None:
        self.config_dir = Path(config_dir)
        self.data_dir = Path(data_dir)
        self.run_store = run_store or RunStore(self.data_dir)
        self.store = store or FilesystemStore(self.data_dir)
        self.env = env if env is not None else {}
        self.chain_depth = 0

    # ---- tool interface --------------------------------------------------

    def tool_names(self) -> set[str]:
        return set(TOOL_SPECS)

    def tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": spec.description,
                    "parameters": {
                        "type": "object",
                        "properties": spec.properties,
                        "required": list(spec.required),
                    },
                },
            }
            for name, spec in TOOL_SPECS.items()
        ]

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        spec = TOOL_SPECS.get(name)
        if spec is None:
            raise ValueError(f"unknown tool: {name}")
        if not isinstance(arguments, dict):
            raise ValueError("tool arguments must be an object")
        for required in spec.required:
            if required not in arguments:
                raise ValueError(f"missing required argument: {required}")
        unexpected = set(arguments) - set(spec.properties)
        if unexpected:
            raise ValueError(f"unexpected argument(s): {', '.join(sorted(unexpected))}")
        handler = getattr(self, f"_tool_{name}")
        result = handler(**arguments)
        if inspect.isawaitable(result):
            result = await result
        return result

    # ---- helpers ---------------------------------------------------------

    def _validate_source_id(self, source_id: str) -> str:
        if not isinstance(source_id, str) or not SOURCE_ID_PATTERN.match(source_id):
            raise ValueError(f"invalid source_id: {source_id!r}")
        return source_id

    def _source_path(self, source_id: str) -> Path:
        self._validate_source_id(source_id)
        sources_dir = self.config_dir / "sources"
        for suffix in (".yml", ".yaml"):
            candidate = sources_dir / f"{source_id}{suffix}"
            if candidate.exists():
                return candidate
        raise ValueError(f"source {source_id!r} not found")

    async def _call_supervisor(self, action: str, params: dict[str, Any] | None = None) -> Any:
        return await ipc_request(
            supervisor_socket(self.data_dir), action, params or {}, timeout=30.0
        )

    # ---- inspect tools ---------------------------------------------------

    async def _tool_list_workers(self) -> Any:
        return await self._call_supervisor("list_workers")

    async def _tool_list_processes(self) -> Any:
        return await self._call_supervisor("list_processes")

    def _tool_get_run_status(self, run_id: str) -> dict[str, Any]:
        return self.run_store.read_run(run_id)

    def _tool_read_run_logs(self, run_id: str, tail: int = 200) -> dict[str, Any]:
        self.run_store.read_run(run_id)
        tail = max(1, min(int(tail), 2000))
        return {
            "run_id": run_id,
            "log": self.run_store.read_run_logs(run_id, tail=tail),
        }

    def _tool_read_records(
        self,
        source_id: str,
        limit: int = 10,
        search: str | None = None,
        newest_first: bool = True,
    ) -> dict[str, Any]:
        self._validate_source_id(source_id)
        limit = max(1, min(int(limit), 100))
        records = self.store.read_records(
            source_id, limit=limit, search=search, newest_first=bool(newest_first)
        )
        return {
            "source_id": source_id,
            "total": self.store.count(source_id),
            "returned": len(records),
            "records": records,
        }

    def _tool_read_source_config(self, source_id: str) -> dict[str, Any]:
        path = self._source_path(source_id)
        return {
            "source_id": source_id,
            "path": str(path),
            "yaml": path.read_text(encoding="utf-8"),
        }

    def _tool_read_settings(self) -> dict[str, Any]:
        settings = load_settings(self.config_dir)
        return {
            "path": str(self.config_dir / "jarvis.yml"),
            "settings": settings.model_dump(mode="json"),
        }

    # ---- run tools -------------------------------------------------------

    async def _tool_trigger_worker(self, source_id: str) -> Any:
        self._validate_source_id(source_id)
        return await self._call_supervisor(
            "trigger_worker",
            {"source_id": source_id, "chain_depth": self.chain_depth + 1},
        )

    async def _tool_trigger_run(self, source_id: str, instance: int) -> Any:
        self._validate_source_id(source_id)
        return await self._call_supervisor(
            "trigger_run",
            {
                "source_id": source_id,
                "instance": int(instance),
                "chain_depth": self.chain_depth + 1,
            },
        )

    # ---- lifecycle tools -------------------------------------------------

    async def _tool_spawn_worker(self, source_id: str, instances: int = 1) -> Any:
        self._validate_source_id(source_id)
        return await self._call_supervisor(
            "spawn_worker", {"source_id": source_id, "instances": int(instances)}
        )

    async def _tool_restart_worker(self, source_id: str) -> Any:
        self._validate_source_id(source_id)
        return await self._call_supervisor("restart_worker", {"source_id": source_id})

    async def _tool_scale_workers(self, source_id: str, count: int) -> Any:
        self._validate_source_id(source_id)
        return await self._call_supervisor(
            "scale_workers", {"source_id": source_id, "count": int(count)}
        )

    async def _tool_stop_worker(self, source_id: str) -> Any:
        self._validate_source_id(source_id)
        return await self._call_supervisor("stop_worker", {"source_id": source_id})

    # ---- source/settings management tools --------------------------------

    async def _tool_add_worker(self, yaml: str) -> dict[str, Any]:
        source = validate_source_yaml(yaml)
        existing_ids = {s.id for s in load_sources(self.config_dir)}
        if source.id in existing_ids or any(
            (self.config_dir / "sources" / f"{source.id}{suffix}").exists()
            for suffix in (".yml", ".yaml")
        ):
            raise ValueError(
                f"source {source.id!r} already exists; use update_worker to modify it"
            )
        settings = load_settings(self.config_dir)
        if len(existing_ids) >= settings.brain.max_sources:
            raise ValueError(
                f"source limit reached: max_sources is {settings.brain.max_sources}; "
                "remove or replace a source instead of adding another"
            )
        path = save_source(self.config_dir, source)

        spawned: list[dict[str, Any]] = []
        warning: str | None = None
        if source.enabled:
            instances = settings.workers.default_instances
            if instances > 0:
                try:
                    spawned = await self._call_supervisor(
                        "spawn_worker", {"source_id": source.id, "instances": instances}
                    )
                except IPCError as exc:
                    warning = str(exc)
        return {
            "source_id": source.id,
            "path": str(path),
            "spawned": spawned,
            "warning": warning,
        }

    async def _tool_update_worker(self, source_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        self._validate_source_id(source_id)
        if not isinstance(patch, dict):
            raise ValueError("patch must be an object")
        path = self._source_path(source_id)
        try:
            current = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
        if not isinstance(current, dict):
            raise ConfigError(f"{path}: top-level YAML must be a mapping")
        merged = merge_patch(current, patch)
        if merged.get("id") != source_id:
            raise ValueError("source id cannot be changed")
        source = validate_source_data(merged)
        saved_path = save_source(self.config_dir, source)

        warning: str | None = None
        workers_result: Any = None
        action = "restart_worker" if source.enabled else "stop_worker"
        try:
            workers_result = await self._call_supervisor(action, {"source_id": source.id})
        except IPCError as exc:
            warning = str(exc)
        return {
            "source_id": source.id,
            "path": str(saved_path),
            "workers": workers_result,
            "warning": warning,
        }

    async def _tool_remove_worker(self, source_id: str) -> dict[str, Any]:
        self._source_path(source_id)
        warning: str | None = None
        workers_result: Any = None
        try:
            workers_result = await self._call_supervisor(
                "stop_worker", {"source_id": source_id}
            )
        except IPCError as exc:
            warning = str(exc)
        snapshot = delete_source(self.config_dir, source_id)
        return {
            "source_id": source_id,
            "removed": True,
            "snapshot": str(snapshot),
            "workers": workers_result,
            "warning": warning,
        }

    async def _tool_update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ValueError("patch must be an object")
        current = load_settings(self.config_dir).model_dump(mode="json")
        merged = merge_patch(current, patch)
        try:
            settings = JarvisSettings.model_validate(merged)
        except ValidationError as exc:
            raise ConfigError(f"invalid settings config (JarvisSettings): {exc}") from exc
        path = save_settings(self.config_dir, settings)

        warning: str | None = None
        try:
            await self._call_supervisor("reload_settings")
        except IPCError as exc:
            warning = str(exc)
        return {
            "path": str(path),
            "settings": settings.model_dump(mode="json"),
            "warning": warning,
        }

    # ---- discovery tools -------------------------------------------------

    async def _tool_discover_urls(self, query: str, limit: int = 8) -> dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be a non-empty string")
        limit = max(1, min(int(limit), 20))
        headers = {"User-Agent": JARVIS_USER_AGENT, "Accept": "application/json"}
        hn_candidates: list[dict[str, Any]] = []
        gh_candidates: list[dict[str, Any]] = []
        errors: list[str] = []
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0), headers=headers, follow_redirects=True
        ) as client:
            try:
                response = await client.get(
                    "https://hn.algolia.com/api/v1/search",
                    params={
                        "query": query,
                        "tags": "story",
                        "hitsPerPage": min(limit, 10),
                    },
                )
                if response.status_code >= 400:
                    raise RuntimeError(f"HTTP {response.status_code}")
                payload = response.json()
                for hit in payload.get("hits", [])[:limit]:
                    title = hit.get("title")
                    url = hit.get("url") or (
                        f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
                    )
                    if not title or not url:
                        continue
                    hn_candidates.append(
                        {
                            "source": "hacker_news",
                            "title": title,
                            "url": url,
                            "description": None,
                            "homepage": None,
                            "points": hit.get("points"),
                            "stars": None,
                            "language": None,
                            "created_at": hit.get("created_at"),
                            "author": hit.get("author"),
                        }
                    )
            except Exception as exc:
                errors.append(f"hacker_news: {type(exc).__name__}: {exc}")
            try:
                response = await client.get(
                    "https://api.github.com/search/repositories",
                    params={
                        "q": query,
                        "sort": "stars",
                        "order": "desc",
                        "per_page": min(limit, 10),
                    },
                )
                if response.status_code >= 400:
                    raise RuntimeError(f"HTTP {response.status_code}")
                payload = response.json()
                for item in payload.get("items", [])[:limit]:
                    name = item.get("full_name")
                    url = item.get("html_url")
                    if not name or not url:
                        continue
                    gh_candidates.append(
                        {
                            "source": "github",
                            "title": name,
                            "url": url,
                            "description": item.get("description"),
                            "homepage": item.get("homepage") or None,
                            "points": None,
                            "stars": item.get("stargazers_count"),
                            "language": item.get("language"),
                            "created_at": None,
                            "author": None,
                        }
                    )
            except Exception as exc:
                errors.append(f"github: {type(exc).__name__}: {exc}")

        interleaved: list[dict[str, Any]] = []
        for index in range(max(len(hn_candidates), len(gh_candidates))):
            if index < len(hn_candidates):
                interleaved.append(hn_candidates[index])
            if index < len(gh_candidates):
                interleaved.append(gh_candidates[index])
        seen: set[str] = set()
        candidates: list[dict[str, Any]] = []
        for candidate in interleaved:
            url = str(candidate["url"])
            if url in seen:
                continue
            seen.add(url)
            candidates.append(candidate)
            if len(candidates) >= limit:
                break
        return {"query": query, "candidates": candidates, "errors": errors}

    async def _tool_probe_endpoint(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        jsonpath: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        if params is not None and not isinstance(params, dict):
            raise ValueError("params must be an object")
        expression = None
        if jsonpath is not None:
            try:
                expression = jsonpath_ng.parse(jsonpath)
            except Exception as exc:
                raise ValueError(f"invalid JSONPath expression: {jsonpath!r} ({exc})") from exc
        headers = {
            "User-Agent": JARVIS_USER_AGENT,
            "Accept": "application/json, text/plain;q=0.9, */*;q=0.8",
        }
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(15.0), headers=headers, follow_redirects=True
            ) as client:
                response = await client.get(url, params=params or None)
        except httpx.HTTPError as exc:
            raise ValueError(f"request failed: {exc.__class__.__name__}: {exc}") from exc

        result: dict[str, Any] = {
            "url": str(response.url),
            "status_code": response.status_code,
            "content_type": response.headers.get("content-type", ""),
        }
        parsed_json: Any = None
        is_json = False
        try:
            parsed_json = response.json()
            is_json = True
        except ValueError:
            pass
        if is_json:
            if isinstance(parsed_json, list):
                result["top_level"] = "array"
                result["item_count"] = len(parsed_json)
                sample: Any = parsed_json[:1]
                if parsed_json and isinstance(parsed_json[0], dict):
                    result["sample_keys"] = sorted(parsed_json[0].keys())[:50]
            elif isinstance(parsed_json, dict):
                result["top_level"] = "object"
                result["keys"] = sorted(parsed_json.keys())[:50]
                sample = parsed_json
            else:
                result["top_level"] = type(parsed_json).__name__
                sample = parsed_json
            result["preview"] = json.dumps(
                sample, ensure_ascii=False, default=str
            )[:3000]
            if expression is not None:
                matches = expression.find(parsed_json)
                result["jsonpath"] = {
                    "expression": jsonpath,
                    "match_count": len(matches),
                    "preview": json.dumps(
                        [match.value for match in matches[:2]],
                        ensure_ascii=False,
                        default=str,
                    )[:1500],
                }
        else:
            result["preview"] = response.text[:2000]
            if expression is not None:
                result["jsonpath"] = {
                    "expression": jsonpath,
                    "match_count": 0,
                    "error": "response is not JSON",
                }
        return result
