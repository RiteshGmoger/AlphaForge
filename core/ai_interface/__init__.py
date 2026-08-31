"""B2 AI interface exports; no model or network wiring.

**B8 adds modules to this package and re-exports none of them**, which breaks the pattern every other
B8 stage follows (`core/sentinel/__init__.py` re-exports nine pure modules) for one concrete reason:
`from core.ai_interface import propose` already means B2's `tools.propose`, the inert catalogue
helper, and B8's `proposal.propose` is a different function with a different signature. Two functions
with one name on one package surface is a wrong import waiting to happen, and the wrong one here
would be the one that builds a command envelope without §9.3's four checks.

So B8's modules in this package are imported by path — `from core.ai_interface.proposal import
propose`, `from core.ai_interface.query_engine import plan` — and the import line says which layer
the caller is in. `ai_ledger` is not re-exported either, but for the house reason rather than this
one: it is the store seam, following `sentinel_ledger` and the six ledgers before it.
"""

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
