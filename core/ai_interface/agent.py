"""The assistant loop: retrieve, ask, check the citations, and degrade to rows when nobody answers.

§9.5 names the order and §9.6 names the failure mode, and between them they describe this file:

    retrieval → packet → model → citation check → answer

Every step is somebody else's module. What lives here is the *sequencing*, because the sequence is
the security property: a question that reaches a provider before retrieval has no evidence to be
checked against, so every citation check after it is unfalsifiable rather than merely absent (§9.5,
test 225). :data:`LOOP_ORDER` writes the five steps down so a refactor that drops one leaves a
visible hole rather than a shorter function.

The degradation path is the other half, and §9.6 is unusually blunt about it: "no gateway reachable →
`PROVIDER UNAVAILABLE`, fall back to read-only deterministic queries. **A model outage must never
break the UI**." So :func:`answer` catches *everything* a provider raises. That is deliberate and it
is the one place in B8 where a bare except is right: the alternative is a traceback reaching a
researcher who asked a question about turnover, and the deterministic query engine can still answer
most of what they wanted. The provider's exception is not re-raised and not stored — its *text* is a
foreign string that S-8 says to drop rather than scrub.

:func:`same_schema` is §16.3 rule 2 — "a schema failure is never re-sampled with a looser schema.
Retry the same schema, or fail." Mechanical, by fingerprint, because the rule exists to survive the
good intentions of whoever adds the retry: loosening on retry is how an unparseable answer becomes
an accepted one, and it never looks like a mistake at the time.

:func:`handle_tool` is the loop's half of dispatch. It routes, it never executes, and it returns the
:class:`~.tool_router.Routing` — including on a denial, because S-22 wants the row written and an
exception here is how a denial becomes a `finally` block somebody removes.

Pure: no provider, no store, no clock. The provider is a callable argument, `built_at` and
`requested_at` are caller strings, and `ai_ledger` is what writes anything down.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .citation_validator import Verdict, judge
from .context_builder import build_context, require_retrieval_first
from .contracts import (
    Answer,
    AnswerStatus,
    ContextPacket,
    Evidence,
    QueryResolution,
)
from .errors import SchemaLoosened
from .tool_router import Routing, route

__all__ = [
    "LOOP_ORDER",
    "AgentTurn",
    "answer",
    "degrade",
    "handle_tool",
    "same_schema",
]

#: The loop's steps, in order, in the spec's own terms. §9.5 puts retrieval first; §9.8 fixes the
#: signatures; §9.6 fixes what happens when the fourth step has nobody to talk to.
LOOP_ORDER: tuple[str, ...] = (
    "deterministic retrieval runs first",
    "the packet is built, wrapped and bounded",
    "the packet is checked against this question",
    "a provider is asked, or the turn degrades to PROVIDER_UNAVAILABLE",
    "the answer's citations resolve into the packet, or it is rejected",
)


@dataclass(frozen=True)
class AgentTurn:
    """One turn's identity, separated from its content.

    `ai_tool_call` is keyed by session and turn ordinal, so a turn that cannot say which it is cannot
    be audited. Carried as a value rather than as three arguments threaded through five calls,
    because the failure mode of the latter is an off-by-one in the ordinal that silently merges two
    turns' rows.
    """

    session_id: str
    ordinal: int
    question: str
    requested_at: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "session_id", str(self.session_id))
        object.__setattr__(self, "ordinal", int(self.ordinal))
        object.__setattr__(self, "question", str(self.question))
        object.__setattr__(self, "requested_at", str(self.requested_at))


def degrade(resolution: QueryResolution | None = None) -> Answer:
    """§9.6's fallback: `PROVIDER_UNAVAILABLE`, with the rows if there are rows.

    A status on an answer rather than an exception, which is why `PROVIDER_UNAVAILABLE` is absent
    from `errors.py`. An exception is how a model outage becomes a blank screen, and the UI has
    something worth rendering: the deterministic query still ran, and its rows are what the
    researcher would have got from the read models anyway.
    """
    return Answer(status=AnswerStatus.PROVIDER_UNAVAILABLE, resolution=resolution)


def same_schema(original_fingerprint: str, retry_fingerprint: str) -> str:
    """§16.3 rule 2: a retry gets the same schema, or there is no retry.

    Compared as opaque strings. What the fingerprint is over is the caller's business — a JSON
    schema, a dataclass signature, a version tag — and the rule holds regardless, because the failure
    it prevents is *any* difference introduced between an attempt and its retry.
    """
    if str(original_fingerprint) != str(retry_fingerprint):
        raise SchemaLoosened(
            "a retry was offered a different schema than the attempt it retries: §16.3 says retry "
            "the same schema or fail, because loosening is how an unparseable answer is accepted",
            reason_code="SCHEMA_LOOSENED",
            original=str(original_fingerprint)[:20],
            retry=str(retry_fingerprint)[:20],
        )
    return str(retry_fingerprint)


def handle_tool(
    tool: str,
    turn: AgentTurn,
    *,
    arguments: Mapping[str, Any] | None = None,
    packet: ContextPacket | None = None,
) -> Routing:
    """Route one tool call for this turn. Returns on a denial; never executes anything.

    The `packet_hash` on the row is the packet the model held when it reached for the tool, which is
    what makes "why did it call that" answerable a month later. `None` is honest when the reach
    happened before retrieval — and that combination is itself the signal §9.5 cares about.
    """
    return route(
        tool,
        session_id=turn.session_id,
        turn_ordinal=turn.ordinal,
        requested_at=turn.requested_at,
        arguments=arguments,
        packet_hash=packet.packet_hash if packet is not None else None,
    )


def answer(
    turn: AgentTurn,
    retrieved: Sequence[Evidence],
    *,
    built_at: str,
    provider: Callable[[str, ContextPacket], tuple[str, str]],
    fallback: QueryResolution | None = None,
) -> tuple[Verdict, ContextPacket | None]:
    """§9.8's `answer(question) -> Answer`, as the verdict and the packet it was judged against.

    Both come back because the caller has to write two rows: `ai_context_packet` for the packet and,
    on a rejection, §26.2's `ai.rejected` line with the packet hash. A function returning only the
    answer would leave `ai_ledger` recomputing the packet to audit it, and a recomputed packet is a
    different object that hashes the same only if nothing drifted.

    ``provider`` returns `(text, model_link)`. The link, not the gateway: §9.6 and `FOUNDATION.md`
    8.4 both want the chain link that actually answered, because that is the reproducible half —
    which gateway was asked is routing noise.

    On any provider failure the turn degrades. The packet still comes back: it was built, it is worth
    auditing, and the researcher's fallback rows are more useful alongside the evidence that was
    gathered than without it.
    """
    packet = build_context(turn.question, retrieved, built_at=built_at)
    require_retrieval_first(packet, question=turn.question)
    try:
        text, model_link = provider(turn.question, packet)
    except Exception:  # noqa: BLE001 - §9.6: a model outage must never break the UI
        return (
            Verdict(
                answer=degrade(fallback),
                reason_code="PROVIDER_UNAVAILABLE",
                detail="no gateway answered; deterministic queries continue",
            ),
            packet,
        )
    if not str(model_link).strip():
        return (
            Verdict(
                answer=degrade(fallback),
                reason_code="PROVIDER_UNAVAILABLE",
                detail="a provider that names no link cannot be reproduced from",
            ),
            packet,
        )
    return (judge(text, packet, model_link=str(model_link)), packet)
