"""Hardening tests for the bounded AI surface (B2 §9).

These cover the boundaries the original B2 tests asserted only by example: the
permission classes must partition the catalogue, the credential denylist must
match by shape rather than by a handful of literal names, and the convenience
``propose`` helper must still be audited.
"""

import pytest

from core.ai_interface import (
    DEFAULT_SURFACE, DENIED_TOOLS, PROPOSE_TOOLS, READ_TOOLS, PermissionClass,
    RepositoryDescription, TOOL_CATALOGUE, TOOL_PERMISSIONS, ToolSurface,
    configure_read_tools, is_secret_path, permission_for, propose,
)
from core.contracts.commands import B6_HUMAN_ONLY_COMMANDS, COMMAND_SPECS, validate


def test_permission_classes_partition_the_catalogue():
    assert READ_TOOLS.isdisjoint(PROPOSE_TOOLS)
    assert READ_TOOLS.isdisjoint(DENIED_TOOLS)
    assert PROPOSE_TOOLS.isdisjoint(DENIED_TOOLS)
    assert len(TOOL_CATALOGUE) == len(TOOL_PERMISSIONS)
    assert len({item.name for item in TOOL_CATALOGUE}) == len(TOOL_CATALOGUE)
    assert len(READ_TOOLS) == 53, "B2 §9.2 lists 53 READ tools"


def test_every_command_is_proposable_except_the_human_only_one():
    human_only = {"APPROVE_FINAL_SUBMISSION", *B6_HUMAN_ONLY_COMMANDS}
    assert PROPOSE_TOOLS == set(COMMAND_SPECS) - human_only
    for name in human_only:
        assert permission_for(name) is PermissionClass.DENY
    assert all(COMMAND_SPECS[name].ai_may_propose for name in PROPOSE_TOOLS)
    # An unlisted tool name is denied rather than defaulting open.
    assert permission_for("exfiltrate_everything") is PermissionClass.DENY


def test_final_submission_is_human_only_but_not_unreachable_for_a_human():
    """The AI can never propose it; a human operator must still be able to pass validation."""
    payload = {"all_checks_visible": True, "human_identity": "operator", "entity_type": "submission_candidate"}
    automation = validate("APPROVE_FINAL_SUBMISSION", payload, "NEEDS HUMAN REVIEW")
    assert not automation and automation.error_code == "COMPLIANCE_REFUSED"
    assert automation.citation == "2.md:3499"
    human = validate("APPROVE_FINAL_SUBMISSION", {**payload, "actor_type": "HUMAN"}, "NEEDS HUMAN REVIEW")
    assert human.allowed
    # …and the AI surface still refuses it regardless of the payload.
    assert ToolSurface().call("APPROVE_FINAL_SUBMISSION", {**payload, "actor_type": "HUMAN"}).error_code == "TOOL_DENIED"


@pytest.mark.parametrize("path", [
    ".env", ".env.staging", "config/.env.local.bak", "credential.txt",
    "credential.txt.backup", "keys/id_rsa", "keys/id_ed25519.pub", "certs/server.pem",
    "certs/server.pem.bak", "secrets.yaml", "app/api_key.json", ".netrc",
    ".aws/credentials", ".ssh/config", ".git/config", "auth/token.txt",
])
def test_secret_paths_are_refused_by_shape(path):
    assert is_secret_path(path)
    with pytest.raises(ValueError):
        RepositoryDescription(paths=(path,))


@pytest.mark.parametrize("path", [
    "core/contracts/dtos.py", "docs/backend/B2.md", "gui/alphaforge_ui/shell.py",
    "constants/data_fields_cache_USA_1_TOP3000.json",
])
def test_ordinary_source_paths_are_still_describable(path):
    assert not is_secret_path(path)
    assert RepositoryDescription(paths=(path,)).paths == (path,)


def test_repository_description_refuses_a_credential_keyed_docstring():
    with pytest.raises(ValueError):
        RepositoryDescription(module_docstrings={".env": "harmless text"})
    with pytest.raises(ValueError):
        RepositoryDescription(module_docstrings={"core/x.py": "-----BEGIN RSA PRIVATE KEY-----"})


def test_propose_helper_is_audited_and_inert():
    before = len(DEFAULT_SURFACE.audit_events)
    result = propose("PAUSE_HYPOTHESIS", {"entity_state": "SCOUTING", "active_work": True})
    assert result.ok and result.error_code is None
    assert result.data.accepted is False
    assert result.data.error_code == "AWAITING_HUMAN_CONFIRMATION"
    assert len(DEFAULT_SURFACE.audit_events) == before + 1
    assert DEFAULT_SURFACE.audit_events[-1]["permission"] == "PROPOSE"


def test_denied_calls_are_audited_too_because_an_attempt_is_signal():
    surface = ToolSurface()
    surface.call("shell_execution", {"cmd": "rm -rf /"})
    assert surface.audit_events[-1] == {
        "tool": "shell_execution", "permission": "DENY",
        "arguments": {"cmd": "rm -rf /"}, "ok": False, "error_code": "TOOL_DENIED",
    }


def test_config_can_narrow_reads_but_never_widen_or_promote():
    narrowed = configure_read_tools({"get_program", "get_audit_log"})
    assert narrowed["get_program"] is PermissionClass.READ
    assert narrowed["get_candidate"] is PermissionClass.DENY
    assert narrowed["shell_execution"] is PermissionClass.DENY
    surface = ToolSurface(permission_config=narrowed)
    assert surface.call("get_candidate").error_code == "TOOL_DENIED"
    with pytest.raises(ValueError):
        configure_read_tools({"shell_execution"})
    with pytest.raises(ValueError):
        ToolSurface(permission_config={"originate_hypothesis": "PROPOSE"})
    with pytest.raises(ValueError):
        ToolSurface(permission_config={"get_program": "PROPOSE"})
    with pytest.raises(ValueError):
        ToolSurface(permission_config={"not_a_tool": "READ"})


def test_query_read_models_requires_a_known_model_and_carries_no_statements():
    from core.ai_interface.tools import QuerySpec

    assert QuerySpec("candidates", filters={"turnover_min": 0.10}).limit == 100
    with pytest.raises(ValueError):
        QuerySpec("arbitrary_table")
    with pytest.raises(ValueError):
        QuerySpec("candidates", filters={"name": "x'; DROP TABLE alphas;--"})
    with pytest.raises(ValueError):
        QuerySpec("candidates", limit=5000)
    surface = ToolSurface(read_resolvers={"query_read_models": lambda **kwargs: {"rows": ()}})
    assert surface.call("query_read_models", {"spec": {"model": "candidates"}}).error_code == "PRECONDITION_FAILED"
