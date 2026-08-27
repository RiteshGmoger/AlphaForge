"""Typed, inert AI tool catalogue. No tool performs I/O in B2."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from ..contracts.commands import command_envelope, validate
from ..contracts.dtos import READ_MODEL_DTOS
from .permissions import PermissionClass, TOOL_PERMISSIONS, permission_for
from .tool_result import ToolResult

#: The only read models ``query_read_models`` may name. A free-text model name is
#: how a typed query quietly becomes an arbitrary one.
QUERYABLE_MODEL_ALIASES: frozenset[str] = frozenset({
    "programs", "hypotheses", "hypothesis_versions", "preregistrations", "experiment_rounds",
    "template_families", "candidates", "campaigns", "batches", "children", "queue",
    "reservations", "reconciliation", "evidence_packets", "record_sets", "councils",
    "model_reviews", "gate_decisions", "attempt_ledger", "budget_states", "family_history",
    "fields", "field_crowding", "funnel", "failures", "lessons", "audit", "knowledge",
})
QUERYABLE_MODELS: frozenset[str] = frozenset(
    item.__name__.removesuffix("DTO").lower() for item in READ_MODEL_DTOS
) | QUERYABLE_MODEL_ALIASES


@dataclass(frozen=True)
class QuerySpec:
    model: str
    filters: Mapping[str, Any] = field(default_factory=dict)
    fields: tuple[str, ...] = ()
    limit: int = 100
    sort: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.model or self.limit < 1 or self.limit > 1000:
            raise ValueError("QuerySpec requires a model and a limit between 1 and 1000")
        if self.model.lower() not in QUERYABLE_MODELS:
            raise ValueError(f"unknown read model: {self.model}")
        forbidden = {"sql", "query", "code", "raw_sql", "expression"}
        keys = set(self.filters) | set(self.fields)
        if keys & forbidden:
            raise ValueError("QuerySpec cannot carry raw SQL, code, or executable expressions")
        # Values are inspected too: a filter value is not a place to smuggle a
        # statement even though B2 executes nothing.
        statements = ("select ", "insert ", "update ", "delete ", "drop ", "union ", ";--", "/*")
        for candidate in list(self.filters.values()) + list(self.fields) + list(self.sort):
            text = str(candidate).lower()
            if any(marker in text for marker in statements):
                raise ValueError("QuerySpec values cannot contain statements")


@dataclass(frozen=True)
class QueryResult:
    model: str
    rows: tuple[Mapping[str, Any], ...] = ()
    shown_to_user: bool = True
    citations: tuple[str, ...] = ()


#: Directory segments that never appear in a repository description.
SECRET_DIRECTORIES: frozenset[str] = frozenset({".git", ".ssh", ".aws", ".gnupg", ".azure", ".kube"})
#: Basename substrings that mark credential material.
SECRET_SUBSTRINGS: tuple[str, ...] = ("credential", "secret", "password", "passwd", "apikey", "api_key", "token", "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")
#: Basenames that are credential stores outright.
SECRET_BASENAMES: frozenset[str] = frozenset({".netrc", ".npmrc", ".pypirc", ".htpasswd", ".pgpass", ".dockercfg", "keyring"})
#: Extensions that carry keys or certificates.
SECRET_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".asc", ".gpg", ".crt", ".cer", ".der", ".ppk")


def is_secret_path(path: str) -> bool:
    """True when a path must never appear in a repository description (invariant I7).

    Matches by shape rather than by an exact-name list, so ``.env.staging``,
    ``credential.txt.backup``, ``keys/id_rsa`` and ``.aws/credentials`` are all
    refused instead of only the handful of literal names.
    """
    normalised = str(path).replace("\\", "/").strip()
    segments = [part for part in normalised.split("/") if part not in {"", "."}]
    if any(segment.lower() in SECRET_DIRECTORIES for segment in segments):
        return True
    basename = (segments[-1] if segments else normalised).lower()
    if basename.startswith(".env"):
        return True
    if basename in SECRET_BASENAMES:
        return True
    if any(marker in basename for marker in SECRET_SUBSTRINGS):
        return True
    # Strip trailing backup/copy suffixes before checking extensions, so
    # ``server.pem.bak`` is refused as readily as ``server.pem``.
    stem = basename
    for trailing in (".bak", ".backup", ".old", ".orig", ".save", ".copy", "~"):
        if stem.endswith(trailing):
            stem = stem[: -len(trailing)]
    return stem.endswith(SECRET_SUFFIXES)


@dataclass(frozen=True)
class RepositoryDescription:
    """Code structure only: no file contents or credential material."""

    paths: tuple[str, ...] = ()
    symbols: tuple[str, ...] = ()
    module_docstrings: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        offending = tuple(path for path in self.paths if is_secret_path(path))
        if offending:
            raise ValueError(f"sensitive credential paths are excluded from repository descriptions: {offending}")
        sensitive_markers = ("api_key=", "api-key=", "apikey=", "secret=", "password=", "token=", "-----begin")
        if any(marker in text.lower() for text in self.module_docstrings.values() for marker in sensitive_markers):
            raise ValueError("credential material is excluded from repository descriptions")
        if any(is_secret_path(name) for name in self.module_docstrings):
            raise ValueError("sensitive credential paths are excluded from repository descriptions")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    permission: PermissionClass
    description: str
    mutates: bool = False


TOOL_CATALOGUE = tuple(
    ToolSpec(name, permission_for(name), "typed AlphaForge tool", permission_for(name) is not PermissionClass.READ)
    for name in sorted(TOOL_PERMISSIONS)
)


class ToolSurface:
    """Policy-only dispatcher; callers supply read resolvers, never raw execution."""

    def __init__(self, *, read_resolvers: Mapping[str, Callable[..., Any]] | None = None,
                 audit: Callable[[str, Mapping[str, Any], ToolResult], None] | None = None,
                 permission_config: Mapping[str, PermissionClass | str] | None = None) -> None:
        self.read_resolvers = dict(read_resolvers or {})
        self.audit = audit
        self.audit_events: list[dict[str, Any]] = []
        self.permissions = dict(TOOL_PERMISSIONS)
        if permission_config:
            from .permissions import assert_deny_immutable
            assert_deny_immutable(permission_config)
            for name, value in permission_config.items():
                if name not in self.permissions:
                    raise ValueError(f"unknown tool: {name}")
                if self.permissions[name] is PermissionClass.DENY:
                    continue
                requested = PermissionClass(value)
                current = self.permissions[name]
                if current is PermissionClass.READ and requested not in {PermissionClass.READ, PermissionClass.DENY}:
                    raise ValueError("READ tools may only be narrowed")
                if current is PermissionClass.PROPOSE and requested is not PermissionClass.PROPOSE:
                    raise ValueError("PROPOSE permissions are fixed in B2")
                self.permissions[name] = requested

    def _finish(self, tool: str, arguments: Mapping[str, Any], result: ToolResult) -> ToolResult:
        self.audit_events.append({
            "tool": tool,
            "permission": self.permissions.get(tool, PermissionClass.DENY).value,
            "arguments": dict(arguments),
            "ok": result.ok,
            "error_code": result.error_code,
        })
        if self.audit:
            self.audit(tool, arguments, result)
        return result

    def call(self, tool: str, arguments: Mapping[str, Any] | None = None) -> ToolResult:
        args = dict(arguments or {})
        permission = self.permissions.get(tool, PermissionClass.DENY)
        if permission is PermissionClass.DENY:
            return self._finish(tool, args, ToolResult.denied(tool))
        if permission is PermissionClass.READ:
            if tool == "query_read_models":
                spec = args.get("spec")
                if not isinstance(spec, QuerySpec):
                    return self._finish(tool, args, ToolResult.invalid(tool, "query_read_models requires QuerySpec"))
            resolver = self.read_resolvers.get(tool)
            if resolver is None:
                return self._finish(tool, args, ToolResult(tool, False, error_code="NOT_FOUND"))
            try:
                data = resolver(**args)
            except Exception as exc:
                return self._finish(tool, args, ToolResult(tool, False, data={"reason": str(exc)}, error_code="NOT_FOUND"))
            if tool == "describe_repository" and not isinstance(data, RepositoryDescription):
                return self._finish(
                    tool,
                    args,
                    ToolResult.invalid(tool, "describe_repository resolver must return RepositoryDescription"),
                )
            return self._finish(tool, args, ToolResult(tool, True, data=data))
        if tool == "APPROVE_FINAL_SUBMISSION":
            return self._finish(tool, args, ToolResult.denied(tool, "final submission is human-only"))
        command = validate(tool, args, args.get("entity_state"))
        if not command:
            return self._finish(tool, args, ToolResult.invalid(tool, command.reason, citation=command.citation))
        preview = command_envelope(tool, args, args.get("entity_state"), command_id=args.get("command_id", "ai-preview"), entity_id=args.get("entity_id"))
        # The call itself succeeded; the *envelope* carries
        # AWAITING_HUMAN_CONFIRMATION. Keeping ``error_code`` clear here means
        # ``ok`` and ``error_code`` never contradict each other.
        return self._finish(tool, args, ToolResult(tool, True, data=preview))


#: Module-level surface used by :func:`propose`, so a proposal made through the
#: convenience helper is still audited (spec §9.6) instead of being discarded with
#: a throwaway instance.
DEFAULT_SURFACE = ToolSurface()


def propose(command: str, payload: dict[str, Any] | None = None, *, surface: ToolSurface | None = None) -> ToolResult:
    """Create an inert human-confirmation preview after deterministic validation.

    The returned ``data`` is the ``CommandEnvelope`` with ``accepted=False``; the
    call is recorded on ``surface.audit_events``.
    """
    return (surface or DEFAULT_SURFACE).call(command, payload or {})
