"""8.5 versioned infrastructure for trusted AlphaForge Python plugins.

This is not an OS sandbox. Plugins are Python code and must be trusted or run
inside a separately managed process/container sandbox. The host limits the
objects it provides, validates manifests, isolates registration/execution
failures, and never injects write/submission/self-modification services.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

PLUGIN_API_VERSION = "1.0"
_NAME = re.compile(r"^[a-z][a-z0-9_.-]{2,63}$")


class PluginStatus:
    REGISTERED = "REGISTERED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    DISABLED = "DISABLED"


@dataclass(frozen=True)
class PluginManifest:
    name: str
    version: str
    api_version: str = PLUGIN_API_VERSION
    description: str = ""
    capabilities: tuple[str, ...] = ()
    hooks: tuple[str, ...] = ("run",)

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError("plugin name must be a stable lowercase identifier")
        if not self.version.strip():
            raise ValueError("plugin version is required")
        if self.api_version != PLUGIN_API_VERSION:
            raise ValueError(f"unsupported plugin API {self.api_version!r}; expected {PLUGIN_API_VERSION!r}")
        if len(set(self.capabilities)) != len(self.capabilities) or len(set(self.hooks)) != len(self.hooks):
            raise ValueError("plugin capabilities/hooks must be unique")
        if any(not isinstance(value, str) or not value.strip() for value in (*self.capabilities, *self.hooks)):
            raise ValueError("plugin capabilities/hooks must be non-empty strings")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PluginContext:
    run_id: str
    invoked_at: str
    services: Mapping[str, Any]
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def service(self, name: str) -> Any:
        if name not in self.services:
            raise PermissionError(f"plugin service {name!r} was not granted")
        return self.services[name]


@runtime_checkable
class AlphaForgePlugin(Protocol):
    manifest: PluginManifest
    def run(self, context: PluginContext, payload: Mapping[str, Any]) -> Mapping[str, Any]: ...


@dataclass(frozen=True)
class PluginExecutionResult:
    execution_id: str
    plugin_name: str
    plugin_version: str
    status: str
    output: Mapping[str, Any]
    error: str | None
    started_at: str
    finished_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PluginRegistry:
    """Register and run trusted plugins without coupling them to core modules."""

    def __init__(self, *, available_services: Mapping[str, Any] | None = None,
                 allowed_capabilities: frozenset[str] = frozenset()) -> None:
        self._plugins: dict[str, AlphaForgePlugin] = {}
        self._disabled: set[str] = set()
        self._services = dict(available_services or {})
        self._allowed = allowed_capabilities

    def register(self, plugin: AlphaForgePlugin) -> PluginManifest:
        manifest = getattr(plugin, "manifest", None)
        if not isinstance(manifest, PluginManifest):
            raise TypeError("plugin must expose a PluginManifest")
        if not callable(getattr(plugin, "run", None)):
            raise TypeError("plugin must expose run(context, payload)")
        if manifest.name in self._plugins:
            raise ValueError(f"plugin {manifest.name!r} is already registered")
        denied = sorted(set(manifest.capabilities) - self._allowed)
        if denied:
            raise PermissionError(f"plugin requests unapproved capabilities: {denied}")
        missing = sorted(set(manifest.capabilities) - set(self._services))
        if missing:
            raise ValueError(f"plugin capabilities have no host service: {missing}")
        self._plugins[manifest.name] = plugin
        return manifest

    def discover(self, group: str = "alphaforge.plugins") -> tuple[PluginManifest, ...]:
        loaded = []
        points = importlib.metadata.entry_points()
        selected = points.select(group=group) if hasattr(points, "select") else points.get(group, ())
        for point in sorted(selected, key=lambda item: item.name):
            plugin = point.load()
            plugin = plugin() if isinstance(plugin, type) else plugin
            loaded.append(self.register(plugin))
        return tuple(loaded)

    def disable(self, name: str) -> None:
        self._require(name); self._disabled.add(name)

    def enable(self, name: str) -> None:
        self._require(name); self._disabled.discard(name)

    def manifests(self) -> tuple[PluginManifest, ...]:
        return tuple(self._plugins[name].manifest for name in sorted(self._plugins))

    def run(self, name: str, payload: Mapping[str, Any] | None = None,
            *, now: datetime | None = None) -> PluginExecutionResult:
        plugin = self._require(name); stamp = _iso(now or datetime.now(timezone.utc))
        execution_id = hashlib.sha256((name + "|" + plugin.manifest.version + "|" + stamp).encode()).hexdigest()[:24]
        if name in self._disabled:
            return PluginExecutionResult(execution_id, name, plugin.manifest.version, PluginStatus.DISABLED, {}, "plugin is disabled", stamp, stamp)
        granted = {cap: self._services[cap] for cap in plugin.manifest.capabilities}
        context = PluginContext(execution_id, stamp, MappingProxyType(granted), MappingProxyType({"plugin_api_version": PLUGIN_API_VERSION}))
        try:
            value = plugin.run(context, MappingProxyType(dict(payload or {})))
            if not isinstance(value, Mapping):
                raise TypeError("plugin output must be a mapping")
            output = dict(value); status = PluginStatus.COMPLETED; error = None
        except Exception as exc:
            output = {}; status = PluginStatus.FAILED; error = f"{type(exc).__name__}: {exc}"
        return PluginExecutionResult(execution_id, name, plugin.manifest.version, status, MappingProxyType(output), error, stamp, _iso(now or datetime.now(timezone.utc)))

    def _require(self, name: str) -> AlphaForgePlugin:
        try:
            return self._plugins[name]
        except KeyError as exc:
            raise KeyError(f"unknown plugin {name!r}") from exc


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat()
