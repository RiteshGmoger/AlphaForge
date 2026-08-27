import pytest

from core.ai_interface import (
    DENIED_TOOLS,
    PermissionClass,
    RepositoryDescription,
    TOOL_CATALOGUE,
    ToolSurface,
)
from core.ai_interface.tools import QuerySpec


def test_every_catalogued_tool_has_one_permission_and_denials_are_hard():
    assert len({item.permission for item in TOOL_CATALOGUE}) == 3
    surface = ToolSurface()
    for name in DENIED_TOOLS | {"APPROVE_FINAL_SUBMISSION"}:
        result = surface.call(name)
        assert result.error_code == "TOOL_DENIED"
    with pytest.raises(ValueError):
        ToolSurface(permission_config={"shell_execution": PermissionClass.READ})


def test_proposals_are_inert_and_final_submission_is_not_proposable():
    surface = ToolSurface()
    result = surface.call("PAUSE_HYPOTHESIS", {"entity_state": "SCOUTING", "active_work": True, "entity_type": "hypothesis"})
    assert result.ok and result.data.accepted is False
    final = surface.call("APPROVE_FINAL_SUBMISSION", {"entity_state": "NEEDS HUMAN REVIEW"})
    assert final.error_code == "TOOL_DENIED"
    invalid = surface.call("PAUSE_HYPOTHESIS", {"entity_state": "DRAFT"})
    assert invalid.error_code == "PRECONDITION_FAILED"


def test_read_queries_are_typed_audited_and_repository_descriptions_are_safe():
    with pytest.raises(ValueError):
        QuerySpec("fields", filters={"sql": "select *"})
    with pytest.raises(ValueError):
        QuerySpec("fields", fields=("code",))
    events = []
    surface = ToolSurface(
        read_resolvers={
            "query_read_models": lambda **kwargs: {"rows": ()},
            "describe_repository": lambda **kwargs: RepositoryDescription(paths=("core/contracts/dtos.py",)),
        },
        audit=lambda tool, args, result: events.append((tool, result.error_code)),
    )
    query = surface.call("query_read_models", {"spec": QuerySpec("fields")})
    description = surface.call("describe_repository")
    assert query.ok and description.ok
    assert all(".env" not in path for path in description.data.paths)
    assert len(events) == 2
    unsafe = ToolSurface(read_resolvers={"describe_repository": lambda **kwargs: {"contents": ".env=secret"}}).call("describe_repository")
    assert unsafe.error_code == "PRECONDITION_FAILED"
    with pytest.raises(ValueError):
        RepositoryDescription(paths=("config/.env.production",))
    with pytest.raises(ValueError):
        RepositoryDescription(module_docstrings={"module": "API_KEY=must-not-leak"})


def test_tool_result_can_identify_actual_provider_and_model():
    result = ToolSurface()._finish("test", {}, __import__("core.ai_interface").ai_interface.ToolResult("test", True, provider="fixture-provider", model="fixture-model"))
    assert result.provider == "fixture-provider"
    assert result.model == "fixture-model"
