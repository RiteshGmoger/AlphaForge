from datetime import datetime, timezone

import pytest

from core.plugins import PluginManifest, PluginRegistry, PluginStatus

NOW = datetime(2026, 8, 21, 12, tzinfo=timezone.utc)


class ReferencePlugin:
    manifest = PluginManifest("reference.echo", "1.0.0", description="Trivial interface fixture")
    def run(self, context, payload):
        return {"echo": payload.get("message"), "run_id": context.run_id}


def test_reference_plugin_registers_and_runs_without_core_changes():
    registry = PluginRegistry()
    registry.register(ReferencePlugin())
    result = registry.run("reference.echo", {"message": "hello"}, now=NOW)
    assert result.status == PluginStatus.COMPLETED
    assert result.output["echo"] == "hello"
    assert registry.manifests()[0].name == "reference.echo"


def test_capability_scoping_only_exposes_granted_services():
    class Reader:
        manifest = PluginManifest("reference.reader", "1", capabilities=("query",))
        def run(self, context, payload):
            assert list(context.services) == ["query"]
            return {"value": context.service("query")()}
    registry = PluginRegistry(available_services={"query": lambda: 7, "writer": object()}, allowed_capabilities=frozenset({"query"}))
    registry.register(Reader())
    assert registry.run("reference.reader", now=NOW).output["value"] == 7


def test_unapproved_write_capability_is_rejected():
    class Writer:
        manifest = PluginManifest("reference.writer", "1", capabilities=("writer",))
        def run(self, context, payload): return {}
    with pytest.raises(PermissionError):
        PluginRegistry(available_services={"writer": object()}).register(Writer())


def test_duplicate_and_incompatible_plugins_fail_registration():
    registry = PluginRegistry(); registry.register(ReferencePlugin())
    with pytest.raises(ValueError): registry.register(ReferencePlugin())
    with pytest.raises(ValueError): PluginManifest("reference.bad", "1", api_version="9")


def test_plugin_failure_is_isolated():
    class Broken:
        manifest = PluginManifest("reference.broken", "1")
        def run(self, context, payload): raise RuntimeError("boom")
    registry = PluginRegistry(); registry.register(Broken())
    result = registry.run("reference.broken", now=NOW)
    assert result.status == PluginStatus.FAILED and "boom" in result.error


def test_disable_prevents_execution():
    registry = PluginRegistry(); registry.register(ReferencePlugin()); registry.disable("reference.echo")
    assert registry.run("reference.echo", now=NOW).status == PluginStatus.DISABLED


def test_payload_and_services_are_read_only_views():
    class Mutator:
        manifest = PluginManifest("reference.mutator", "1")
        def run(self, context, payload): payload["x"] = 2
    registry = PluginRegistry(); registry.register(Mutator())
    assert registry.run("reference.mutator", {"x": 1}, now=NOW).status == PluginStatus.FAILED
