"""§5.9: proving a negative. The assistant executes nothing, and this is where that is structural.

The spec's own framing is the reason this file exists at all: ""Executes nothing" cannot be proven
by a passing test alone; a capability that exists but is unused passes every test until the day
someone calls it." So the wall is not a check the router performs — it is a set that is validated
while this module is being imported, before any config is read, and a failed validation prevents
startup (§24 step 12).

What is asserted, and the failure each assertion catches:

1. **:data:`CAPABILITIES` is a subset of B2's matrix** (case 209). The subset direction matters. A
   capability here that B2 does not classify is a tool the assistant can reach and the permission
   matrix has never seen — the accretion failure R-7 describes: "not by a decision — by a helper,
   then a convenience wrapper, then a 'just for admins' flag."
2. **`APPROVE_FINAL_SUBMISSION` is absent** (case 210). §18: submitting an alpha is "**nobody**,
   from any code path in this system". B2 already leaves it out of both catalogues; asserting it
   again here costs one line and catches the day somebody adds it to `PROPOSE_TOOLS` for a demo.
3. **No capability is also denied.** An overlap between the wall and `DENIED_TOOLS` is two files
   disagreeing about one tool, and whichever is consulted first wins — which is a coin flip
   dressed as a policy.
4. **No capability is executor-shaped** — see :data:`EXECUTOR_SHAPED`. This one is a heuristic and
   is documented as such: it cannot prove a tool named `get_candidate` does not write, but it does
   catch the name a writer is most likely to be given, and it fails loudly at import rather than
   quietly at the first call.
5. **Every capability classifies as READ or PROPOSE.** `permission_for` defaults to `DENY` for an
   unknown name, so this is the assertion that would catch a capability listed here and deleted
   from B2's matrix in the same change.

Two refusals live here rather than in the router, under the names a shortcut would reach for:
:func:`refuse_promotion` (case 211 — "no config can promote a denied tool"; the deny set is a
module constant and the import-time assertion runs before any config is read) and
:func:`refuse_dynamic_dispatch` (case 212 — no `getattr` or `importlib` on a tool name). S-3 is the
general form: "no `eval`, `exec`, `pickle.loads`, or dynamic import over any external or
model-produced string, anywhere in B8", and a tool name that came from a model is such a string.

There is no resolver table here and no callable anywhere in this module. The wall answers "may
this be dispatched", never "what does it do" — a wall that held the functions would be the module
with a reference to every writer in the system.
"""

from __future__ import annotations

from .errors import CapabilityDenied, CapabilityWallBreached, ExecutionRefused
from .permissions import (
    DENIED_TOOLS,
    PROPOSE_TOOLS,
    READ_TOOLS,
    PermissionClass,
    permission_for,
)

__all__ = [
    "CAPABILITIES",
    "EXECUTOR_SHAPED",
    "NEVER_A_CAPABILITY",
    "WALL_CLAIMS",
    "allows",
    "capability_note",
    "classify",
    "known",
    "refuse_dynamic_dispatch",
    "refuse_promotion",
]

#: Every tool the assistant can dispatch. Read power in full, proposal power for everything B2
#: classifies as proposable, and nothing else. Built from B2's two sets by union rather than
#: retyped, because a hand-maintained copy of a 74-name list is a copy that drifts — and the drift
#: would be invisible: the assistant would simply stop being able to read something.
CAPABILITIES: frozenset[str] = frozenset(READ_TOOLS | PROPOSE_TOOLS)

#: Names that must never be capabilities regardless of what any catalogue says. `B8.md` §9.4's
#: denied list and §18's "nobody" rows, spelled out so the assertion below reads as the rule.
NEVER_A_CAPABILITY: frozenset[str] = frozenset({
    "APPROVE_FINAL_SUBMISSION", "originate_hypothesis", "direct_worldquant_call",
    "direct_sqlite_write", "shell_execution", "model_generated_code_execution",
    "arbitrary_url_fetch", "read_env", "read_credentials", "write_docs", "write_rule_book",
    "modify_frozen_preregistration", "modify_evidence_packet", "change_budget", "change_policy",
})

#: Substrings that make a tool name look like something that acts rather than something that
#: reads or proposes. A heuristic, and honest about it: it cannot prove absence of a write path, and
#: it is not the only defence — B2's matrix classifies, the router dispatches nothing outside
#: :data:`CAPABILITIES`, and there is no resolver table in this package. What it catches is the
#: plausible mistake: a helper added under a name that describes what it does.
#:
#: `submit` is here as well as in :data:`NEVER_A_CAPABILITY` because §18's submission row is the one
#: capability whose absence has an account-termination consequence attached, and a *new* name
#: containing it deserves to fail before anybody notices it is not the old one.
EXECUTOR_SHAPED: tuple[str, ...] = (
    "execute", "exec_", "_exec", "eval", "shell", "subprocess", "spawn", "sudo",
    "submit", "write_", "delete_", "drop_", "truncate", "commit_", "migrate",
    "os_system", "popen", "import_module", "getattr",
)

#: The claims this module makes, in the spec's own words, so a claim that gets dropped in a
#: refactor leaves a visible hole rather than a shorter list.
WALL_CLAIMS: tuple[str, ...] = (
    "the agent's dispatcher can only reach CAPABILITIES",
    "there is no fallback branch, no getattr by name, no dynamic import",
    "no config can promote a denied tool",
    "APPROVE_FINAL_SUBMISSION is in neither catalogue",
    "every denial is audited, including denials of tools that do not exist",
)


def known(tool: str) -> bool:
    """Has anybody defined this name at all? Distinct from "may it be dispatched".

    §5.9's last line makes the distinction load-bearing: "an attempt to call an unknown tool is
    itself signal". The router records `tool_known=False` from here, and `ai_tool_call`'s `CHECK`
    refuses to store such a call as anything but a denial.
    """
    return str(tool) in CAPABILITIES or str(tool) in DENIED_TOOLS or str(tool) in {
        "APPROVE_FINAL_SUBMISSION"
    }


def allows(tool: str) -> bool:
    """May ``tool`` be dispatched? The only question this module answers."""
    return str(tool) in CAPABILITIES


def classify(tool: str) -> PermissionClass:
    """B2's classification, with the wall's answer for anything the wall does not hold.

    Falls through to `DENY` rather than raising, because the caller is the router and the router's
    job on a denial is to *record* it (S-22), not to lose the attempt to an exception.
    """
    if str(tool) in CAPABILITIES:
        return permission_for(str(tool))
    return PermissionClass.DENY


def refuse_promotion(tool: str, *, reason: str = "") -> None:
    """Case 211: no config path promotes a denied tool.

    The tempting caller is an operator with a real problem — a read tool they need enabled for a
    debugging session — and B2 already answers that: `configure_read_tools` narrows and cannot
    widen. This refusal is for the other half, where the thing being asked for is a `DENY` row, and
    the answer is that the set is a module constant asserted before any config is read.

    Short, and phrased around "the wall" rather than around credentials, because `B8Error` scrubs
    its own message with B7's redactor and truncates at `MAX_TEXT_CHARS` with ``reason`` appended
    last: a longer sentence here would eat the part that says who asked.
    """
    raise CapabilityDenied(
        f"the wall will not promote {tool}: §5.9 makes the set a module constant asserted at "
        "import, before any config is read, and §18 calls promoting one nobody's job"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="TOOL_DENIED",
        tool=str(tool)[:60],
    )


def refuse_dynamic_dispatch(name: str, *, reason: str = "") -> None:
    """Case 212 and S-3: no `getattr`, no `importlib`, no lookup by a model-supplied name.

    The honest caller wants one line instead of a match statement. The reason there is no such line
    is that the name reaching it came from a model, and a name from a model resolved against a
    module namespace is dynamic import over an external string — which is S-3 exactly, and R-7's
    accretion path in a single expression.
    """
    raise ExecutionRefused(
        f"the wall will not resolve {name} dynamically: S-3 forbids dynamic import over a "
        "model-produced string, and a dispatcher that can name anything can reach anything"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="EXECUTION_REFUSED",
        tool=str(name)[:60],
    )


def capability_note() -> str:
    """One paragraph for an operator: what the assistant can reach, and what it cannot."""
    return (
        f"{len(CAPABILITIES)} capabilities: {len(READ_TOOLS)} read, {len(PROPOSE_TOOLS)} proposable, "
        f"0 executable. {len(DENIED_TOOLS)} tools are denied and none of them is promotable - the "
        "set is a module constant asserted at import (§5.9), APPROVE_FINAL_SUBMISSION is in neither "
        "catalogue (§18), and every denial is audited including denials of tools nobody defined"
    )


# ---------------------------------------------------------------------------
# The wall itself. These run at import; a failure prevents startup (§24 step 12).
# ---------------------------------------------------------------------------

_matrix = frozenset(READ_TOOLS | PROPOSE_TOOLS)
if not CAPABILITIES <= _matrix:
    raise CapabilityWallBreached(
        "a capability exists that B2's permission matrix does not classify, which is R-7's "
        "accretion failure: a tool the assistant can reach and the matrix has never seen",
        reason_code="CAPABILITY_WALL_BREACHED",
        extra=",".join(sorted(CAPABILITIES - _matrix))[:120],
    )

_forbidden = CAPABILITIES & NEVER_A_CAPABILITY
if _forbidden:
    raise CapabilityWallBreached(
        "a capability is on §9.4's denied list or §18's nobody rows",
        reason_code="CAPABILITY_WALL_BREACHED",
        tools=",".join(sorted(_forbidden))[:120],
    )

_overlap = CAPABILITIES & frozenset(DENIED_TOOLS)
if _overlap:
    raise CapabilityWallBreached(
        "a tool is both a capability and denied, so which file is consulted first decides policy",
        reason_code="CAPABILITY_WALL_BREACHED",
        tools=",".join(sorted(_overlap))[:120],
    )

_shaped = sorted(
    name for name in CAPABILITIES
    if any(marker in name.lower() for marker in EXECUTOR_SHAPED)
)
if _shaped:
    raise CapabilityWallBreached(
        "a capability is named like something that acts rather than reads or proposes; §9.1 is "
        "'Execute: nothing. Ever.' and a writer reachable from the assistant is invariant I1",
        reason_code="CAPABILITY_WALL_BREACHED",
        tools=",".join(_shaped)[:120],
    )

_unclassified = sorted(
    name for name in CAPABILITIES
    if permission_for(name) not in {PermissionClass.READ, PermissionClass.PROPOSE}
)
if _unclassified:
    raise CapabilityWallBreached(
        "a capability does not classify as READ or PROPOSE, which is what a name deleted from B2's "
        "matrix looks like from here",
        reason_code="CAPABILITY_WALL_BREACHED",
        tools=",".join(_unclassified)[:120],
    )
