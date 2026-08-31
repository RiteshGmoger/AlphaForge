"""§9.3: the model proposes, a human confirms, the control plane executes — three parties, never two.

The whole of this module is one conversion: a sentence a researcher typed becomes a
:class:`~.contracts.Proposal` wrapping an :class:`~.contracts.InertEnvelope`. Nothing here runs a
command, and there is no code path from a `Proposal` to an execution — the control plane takes the
envelope, a human clicks, and the control plane acts. What this file adds is the four checks that
have to happen *before* a human is shown a button:

1. **The command is proposable at all.** Checked against B2's matrix through
   `capability_wall.classify`, so a `DENY` row and a name nobody defined both refuse here rather
   than being previewed and refused later. §18's "nobody" rows never reach a modal, which matters
   because a modal is a nudge: a proposal a human *cannot* accept still asks them to consider it.
2. **`CREATE_HYPOTHESIS` needs a human author.** This is the one compliance line with account
   termination attached (`2.md:3499`), and it is the reason :class:`~.errors.HypothesisOrigination`
   is its own class. B2 lists the command as proposable and §9.4 forbids the assistant originating
   an idea; both are right, and the resolution is authorship rather than capability — the assistant
   may carry a human's hypothesis forward and may not invent one. B1's gate decides, so the citation
   in the refusal is B1's, not a string retyped here.
3. **B1's compliance gate ran, and its citation travels.** §9.3: "refusal shows the citation". A
   refusal without one is unanswerable — the researcher cannot tell whether the rule is real, which
   over a few weeks turns every refusal into something to be worked around.
4. **The preview has all five keys.** Command, target, before → after, consequences, reversibility
   (§9.3). Enforced by `Proposal`, and built here from separate arguments so a caller cannot pass a
   preview mapping with `before_after` quietly missing.

`accepted` is `Literal[False]` and re-checked at runtime by `InertEnvelope`, per §6.7. The `Literal`
is for the reader and the type checker; the check is for the process.

Pure: no store, no clock, no provider. `ai_ledger` writes the row; the control plane executes.
"""

from __future__ import annotations

from typing import Any, Mapping

from ..compliance.policy_gate import PolicyDecision, human_authored_hypothesis
from .capability_wall import classify, known
from .contracts import InertEnvelope, Proposal
from .errors import CapabilityDenied, ExecutionRefused, HypothesisOrigination
from .permissions import PROPOSE_TOOLS, PermissionClass
from .tool_router import arguments_hash, reason_for

__all__ = [
    "AWAITING_HUMAN",
    "HUMAN_AUTHORED_COMMANDS",
    "PROPOSABLE",
    "check_compliance",
    "envelope_for",
    "preview_for",
    "propose",
    "refuse_self_confirmation",
]

#: The error code an inert envelope carries on the happy path. §9.3's own vocabulary: from the
#: control plane's side, every envelope the AI path produces is an error, and the accept branch is
#: not reachable from here.
AWAITING_HUMAN = "AWAITING_HUMAN_CONFIRMATION"

#: Every command that may be proposed, from B2's matrix rather than retyped. A union with anything
#: would be the accretion R-7 describes; this is a reference.
PROPOSABLE: frozenset[str] = frozenset(PROPOSE_TOOLS)

#: Commands whose subject is an *idea*, and which therefore need a named human author (`2.md:3499`,
#: §9.4). One entry, and it should stay that way: `KILL_HYPOTHESIS` and `REVIVE_HYPOTHESIS` act on a
#: hypothesis that already exists and a human already authored, which is refinement rather than
#: origination — the distinction §9.4 draws in as many words.
HUMAN_AUTHORED_COMMANDS: frozenset[str] = frozenset({"CREATE_HYPOTHESIS"})


def envelope_for(command: str) -> InertEnvelope:
    """An inert envelope for ``command``, or a refusal if it is not proposable.

    The refusal reuses `tool_router.reason_for`, so the sentence a researcher reads when a *proposal*
    is refused is the same sentence they read when a *call* is refused. Two wordings for one policy
    is how a system comes to look as though it has two policies.
    """
    name = str(command).strip()
    permission = classify(name)
    if permission is PermissionClass.READ:
        raise CapabilityDenied(
            f"{name}: that is a read tool, and a read is performed rather than proposed - an "
            "envelope asking a human to confirm a query is a modal with nothing at stake",
            reason_code="TOOL_DENIED",
            tool=name[:60],
            known=True,
            permission=permission.value,
        )
    if permission is not PermissionClass.PROPOSE:
        raise CapabilityDenied(
            f"{name or 'that command'}: {reason_for(name)}",
            reason_code="TOOL_DENIED",
            tool=name[:60],
            known=known(name),
            permission=permission.value,
        )
    return InertEnvelope(command=name, error_code=AWAITING_HUMAN, accepted=False)


def preview_for(
    command: str,
    *,
    target: str,
    before: str,
    after: str,
    consequences: str,
    reversibility: str,
) -> dict[str, str]:
    """§9.3's five keys, built from five arguments.

    Separate arguments rather than a mapping, because a mapping is a thing a caller assembles and a
    missing key is a thing an assembly loop drops silently. Here a missing one is a `TypeError` at
    the call site, which is a hundred lines closer to the mistake.

    `before` and `after` are joined here so the arrow is one module's decision and reads the same in
    every modal. A blank `after` is still a refusal — `Proposal` checks the joined value is not just
    punctuation, because "→" alone previews nothing.
    """
    joined = f"{str(before).strip()} -> {str(after).strip()}".strip()
    return {
        "command": str(command).strip(),
        "target": str(target).strip(),
        "before_after": "" if joined in {"->", "", "-> "} else joined,
        "consequences": str(consequences).strip(),
        "reversibility": str(reversibility).strip(),
    }


def check_compliance(decision: PolicyDecision | None) -> str | None:
    """B1's citation if the gate refused, ``None`` if it allowed or was not applicable.

    A `WARNING` is not a refusal. B1 uses that status for things needing human justification —
    unusual lookbacks, a third dataset category — and a proposal is precisely a request for human
    attention, so converting a warning into a refusal here would remove the human from the one
    decision they were being asked to make.
    """
    if decision is None:
        return None
    if decision.allowed:
        return None
    raise ExecutionRefused(
        f"B1's compliance gate refused this proposal: {decision.reason}",
        reason_code="COMPLIANCE_REFUSED",
        citation=str(decision.citation)[:60],
    )


def propose(
    command: str,
    *,
    target: str,
    before: str,
    after: str,
    consequences: str,
    reversibility: str,
    arguments: Mapping[str, Any] | None = None,
    authored_by: str = "model",
    author_id: str | None = None,
    decision: PolicyDecision | None = None,
) -> Proposal:
    """§9.8's `propose(text) -> CommandEnvelope`, with the four checks §9.3 puts before a human.

    `authored_by` defaults to `"model"` — the pessimistic default, so a call site that forgot to
    thread authorship through refuses a `CREATE_HYPOTHESIS` instead of accepting one. Defaulting to
    `"human"` would make the compliance line depend on every caller remembering it, which is the
    shape of every authorisation bug ever written.

    `decision` is B1's gate result, run by the caller because which check applies depends on the
    command — `sweep_bounded` for an `AUTHORIZE_SWEEP`, `test_period_frozen` for a
    `FREEZE_PREREGISTRATION`. Passing it in keeps this module from growing a table mapping commands
    to gate methods, which would be a second copy of B1's policy with none of its citations.
    """
    envelope = envelope_for(command)
    if envelope.command in HUMAN_AUTHORED_COMMANDS:
        authored = human_authored_hypothesis(author_id, authored_by=str(authored_by))
        if not authored.allowed:
            raise HypothesisOrigination(
                "the assistant may refine a human's hypothesis and may not originate one: "
                f"{authored.reason}",
                reason_code="HYPOTHESIS_ORIGINATION_DENIED",
                command=envelope.command[:40],
                citation=str(authored.citation)[:40],
                authored_by=str(authored_by)[:20],
            )
    citation = check_compliance(decision)
    return Proposal(
        envelope=envelope,
        arguments_hash=arguments_hash(arguments) or "",
        preview=preview_for(
            envelope.command,
            target=target,
            before=before,
            after=after,
            consequences=consequences,
            reversibility=reversibility,
        ),
        compliance_citation=citation,
    )


def refuse_self_confirmation(command: str, *, reason: str = "") -> None:
    """The refusal under the name an "auto-confirm the safe ones" shortcut would reach for (§9.3).

    The argument for it is always good: the researcher confirmed twelve of these already, the
    thirteenth is identical, and the modal is friction. What the modal actually is, though, is the
    only place the second party exists — and §9.3's three parties collapse into two the moment the
    proposer can also accept. A `Proposal` has no accept method for the same reason.

    Short, because `B8Error` truncates at `MAX_TEXT_CHARS` and ``reason`` is appended last.
    """
    raise ExecutionRefused(
        f"nothing here confirms {command}: §9.3 has three parties - the model proposes, the human "
        "confirms, the control plane executes - and a proposer that confirms is two of them"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="EXECUTION_REFUSED",
        command=str(command)[:60],
        proposable=len(PROPOSABLE),
    )
