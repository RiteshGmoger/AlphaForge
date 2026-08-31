"""Dispatch over B2's typed catalogue: one decision, one audit row, no fallback branch.

§1.6 gives this file one job — "dispatch over B2's typed catalogue" — and §5.9 gives it the shape:
"the agent's dispatcher can only reach `CAPABILITIES`. There is no fallback branch, no `getattr` by
name, no dynamic import." So :func:`route` is a decision, not a call. It answers "may this be
dispatched, and what gets written down", and the actual reading is done by B2's `ToolSurface`, whose
`read_resolvers` the control plane supplies. A router that held the resolvers would be a module with
a reference to every reader in the system and a plausible place to add a writer.

The important half is the denial path, because S-22 and §5.9 make it the audited one: "every denial
is audited, including denials of tools that do not exist". :func:`route` never raises on a denial —
it returns a :class:`Routing` carrying a `ToolCall` with `outcome=DENIED` and a reason, because an
exception is a thing a caller can swallow and a row is not. :class:`CapabilityDenied` is raised only
by :func:`require`, for the call site that wants the refusal rather than the record.

Every denial carries a *specific* reason from :data:`DENIAL_REASONS`, which is §9.4's table
transcribed. A generic "not permitted" would be true and useless: the researcher reading it cannot
tell whether they hit a compliance line with account termination attached (`originate_hypothesis`)
or a capability that simply lives elsewhere in the system.

Arguments are hashed, never stored. `ai_tool_call` has an `arguments_hash` column and no arguments
column, and the reason is invariant I7 rather than storage: the plausible content of a tool argument
is a fingerprint, a candidate id, or — one bad day — something a model copied out of a document.
A digest of it is enough to prove two calls were the same call.

Pure: no clock, no store, no provider. `requested_at` is a caller argument, and `ai_ledger` is what
writes the row.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ..b8_hash import digest
from .capability_wall import CAPABILITIES, allows, classify, known
from .contracts import ToolCall, ToolOutcome
from .errors import CapabilityDenied, ExecutionRefused
from .permissions import DENIED_TOOLS, PermissionClass

__all__ = [
    "DENIAL_REASONS",
    "UNKNOWN_TOOL_REASON",
    "Routing",
    "arguments_hash",
    "reason_for",
    "refuse_execution",
    "require",
    "route",
]

#: §9.4's table, transcribed. The reason is part of the audit row, so this is the text a researcher
#: reads when the assistant says no — and each one names the authority rather than the policy, so
#: the answer to "who can change this" is in the refusal itself.
DENIAL_REASONS: dict[str, str] = {
    "APPROVE_FINAL_SUBMISSION":
        "submission is human-only (2.md:3499, §18): nobody submits from any code path in this system",
    "originate_hypothesis":
        "automation may not be an idea source (2.md:3499). The assistant may critique, vary or "
        "refine a human hypothesis; it may not invent one and carry it forward",
    "direct_worldquant_call":
        "invariant I2: nothing reaches WorldQuant except through the Quartermaster, and B8 makes no "
        "platform calls at all",
    "direct_sqlite_write":
        "invariant I1: writes go through the control plane, which is the only party that executes",
    "shell_execution":
        "spec §39 and FOUNDATION.md 15.6: no shell, and no model-generated code",
    "model_generated_code_execution":
        "spec §39 and S-3: no eval, exec, pickle or dynamic import over a model-produced string",
    "arbitrary_url_fetch":
        "S-5: documented endpoints only, and an arbitrary URL is a request forgery with extra steps",
    "read_env":
        "invariant I7: no credential in any surface, and .env is every credential in one file",
    "read_credentials":
        "invariant I7: credentials are represented only by a 6-character fingerprint",
    "write_docs":
        "§18: rules are read-only in B8",
    "write_rule_book":
        "§18: rules are read-only in B8",
    "modify_frozen_preregistration":
        "§18: statistical integrity - a preregistration that can move preregisters nothing",
    "modify_evidence_packet":
        "§18: an evidence packet is immutable, enforced by trigger (S-15)",
    "change_budget":
        "invariant I1 and §18: a human, through the control plane, with an audit row",
    "change_policy":
        "invariant I1 and §18: a human, through the control plane, with an audit row",
    "APPROVE_DRAFT_RULES":
        "B6 §18: human-only, so the assistant may not even propose it - a proposal that can never "
        "be accepted is still a nudge in a human's inbox",
    "REFRESH_CATALOGUE_SNAPSHOT":
        "B6 §18: human-only for the same reason",
    "OVERRIDE_FIELD_SHORTLIST":
        "B6 §18: human-only for the same reason",
}

#: The reason recorded for a name nobody defined. §5.9: "an attempt to call an unknown tool is
#: itself signal", so the row says so rather than normalising the name away.
UNKNOWN_TOOL_REASON = (
    "no such tool: the name is recorded as it was asked for, because which capability was reached "
    "for is the interesting part of the attempt (§5.9, S-22)"
)


def arguments_hash(arguments: Mapping[str, Any] | None) -> str | None:
    """A digest of the arguments, or ``None`` when there were none.

    ``None`` rather than the digest of an empty mapping, so "called with no arguments" and "called
    with arguments that happened to hash to the empty form" are not the same row.
    """
    if not arguments:
        return None
    return digest({str(key): arguments[key] for key in sorted(arguments)})


def reason_for(tool: str) -> str:
    """Why ``tool`` is denied, from §9.4's table, with the unknown-name case spelled out.

    Falls back to a named-but-unexplained denial rather than an empty string: `ai_tool_call`'s
    `CHECK` refuses a denial with no reason, and a blank one would turn a policy question into an
    `IntegrityError` three layers below the router.
    """
    name = str(tool)
    if name in DENIAL_REASONS:
        return DENIAL_REASONS[name]
    if not known(name):
        return UNKNOWN_TOOL_REASON
    if name in DENIED_TOOLS:
        return (
            "denied by B2's matrix; the set is a module constant asserted at import and no config "
            "path promotes it (§5.9, case 211)"
        )
    return "outside the capability wall (§5.9)"


@dataclass(frozen=True)
class Routing:
    """One routing decision and the row it produces.

    Both halves travel together on purpose. A caller that has the decision but not the row can
    dispatch without auditing, and S-22 is the rule that closes: every denial audited, unknown tools
    included. There is no constructor here that produces one without the other.
    """

    call: ToolCall
    permission: PermissionClass

    @property
    def allowed(self) -> bool:
        return self.call.outcome is ToolOutcome.ALLOWED

    @property
    def tool(self) -> str:
        return self.call.tool_name

    @property
    def proposes(self) -> bool:
        """Is this a proposal rather than a read? A proposal produces an inert envelope (§9.3)."""
        return self.allowed and self.permission is PermissionClass.PROPOSE

    @property
    def line(self) -> str:
        if self.allowed:
            return f"{self.tool} allowed as {self.permission.value}"
        return f"{self.tool} denied: {self.call.denial_reason}"


def route(
    tool: str,
    *,
    session_id: str,
    turn_ordinal: int,
    requested_at: str,
    arguments: Mapping[str, Any] | None = None,
    packet_hash: str | None = None,
) -> Routing:
    """The decision, and the row that records it either way (§5.9, S-22, §8.6).

    Returns rather than raises on a denial. The router's caller is the assistant loop, whose correct
    behaviour on a denial is to tell the researcher and write the row — not to unwind. §5.9's "every
    denial is audited" is only true if the denial path reaches a writer, and an exception thrown from
    here would put that writer in a `finally` block, which is where audit rows go to be forgotten.

    Not dynamic in any respect: the tool name is compared against a frozenset and never used to look
    anything up. :func:`capability_wall.refuse_dynamic_dispatch` exists under the name a shortcut
    would take.
    """
    name = str(tool)
    permitted = allows(name)
    return Routing(
        call=ToolCall(
            session_id=str(session_id),
            turn_ordinal=int(turn_ordinal),
            tool_name=name,
            tool_known=known(name),
            outcome=ToolOutcome.ALLOWED if permitted else ToolOutcome.DENIED,
            requested_at=str(requested_at),
            denial_reason=None if permitted else reason_for(name),
            arguments_hash=arguments_hash(arguments),
            packet_hash=packet_hash,
        ),
        permission=classify(name),
    )


def require(routing: Routing) -> Routing:
    """``routing`` if it was allowed; :class:`CapabilityDenied` otherwise.

    The raising door, for the call site that has already recorded the row and now wants to stop.
    Separating the two is what lets `B8.md` test 56 ("every denied tool refuses with `TOOL_DENIED`")
    and S-22 ("every denial is audited") both hold without one of them being implemented as a
    comment on the other.
    """
    if routing.allowed:
        return routing
    raise CapabilityDenied(
        f"{routing.tool}: {routing.call.denial_reason}",
        reason_code="TOOL_DENIED",
        tool=routing.tool[:60],
        known=routing.call.tool_known,
    )


def refuse_execution(tool: str, *, reason: str = "") -> None:
    """The refusal under the name an "and then just run it" shortcut would reach for (§9.1, §9.3).

    There is no execute branch to remove, so this is not defence in depth — it is a message for the
    reader about to add one. §9.3: "the model proposes. The human confirms. The control plane
    executes. Three parties, and the model is never two of them."

    Short, because `B8Error` truncates at `MAX_TEXT_CHARS` and ``reason`` is appended last.
    """
    raise ExecutionRefused(
        f"the router will not execute {tool}: §9.1 is 'Execute: nothing. Ever.' - it proposes, a "
        "human confirms, and the control plane is the only party that acts"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="EXECUTION_REFUSED",
        tool=str(tool)[:60],
        capabilities=len(CAPABILITIES),
    )
