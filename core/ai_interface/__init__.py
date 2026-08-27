"""B2 AI interface exports; no model or network wiring."""

from .permissions import (
    DENIED_TOOLS, PROPOSE_TOOLS, READ_TOOLS, PermissionClass, TOOL_PERMISSIONS,
    assert_deny_immutable, configure_read_tools, permission_for,
)
from .tool_result import ToolResult
from .tools import (
    DEFAULT_SURFACE, QUERYABLE_MODELS, QueryResult, QuerySpec, RepositoryDescription,
    TOOL_CATALOGUE, ToolSpec, ToolSurface, is_secret_path, propose,
)

__all__ = [
    "DENIED_TOOLS", "PROPOSE_TOOLS", "READ_TOOLS", "PermissionClass", "TOOL_PERMISSIONS",
    "assert_deny_immutable", "configure_read_tools", "permission_for", "ToolResult",
    "DEFAULT_SURFACE", "QUERYABLE_MODELS", "QueryResult", "QuerySpec", "RepositoryDescription",
    "TOOL_CATALOGUE", "ToolSpec", "ToolSurface", "is_secret_path", "propose",
]
