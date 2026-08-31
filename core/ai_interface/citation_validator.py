"""F-34 and F-35: an answer either resolves into the packet it was given, or it is rejected.

S-13's wording is the design: "an uncited answer is **rejected**, not annotated." An annotation is a
footnote a researcher skims past; a rejection is something they have to deal with. So this module
has no "warn" path and no confidence-shaped middle ground — every answer leaves here as either an
`ANSWERED` :class:`~.contracts.Answer` with citations that resolve, or a `REJECTED_UNCITED` one with
no body at all.

Two failures, kept apart because they say different things about the model:

- **No citation** (F-34) — the model did not try. Either it answered from its weights, or it
  answered from the packet without saying which part, and neither is checkable.
- **A citation to something that is not in this packet** (F-35) — the model cited a hash, an
  ordinal, or a source it was not given. That is worse than the first case and looks better, which
  is why :class:`~.errors.CitationMismatch` is a separate class and why :attr:`Verdict.reason_code`
  keeps the distinction for the audit row.

Three shapes of citation are recognised, and all three are checked against the packet rather than
against a regex's opinion: an ordinal (`[2]`), a packet hash (`sha256:` + 64 hex, or the
parenthesised `fp6` prefix that :attr:`~.contracts.Citation.line` renders), and a source name the
packet actually contains. An answer citing `[2]` of a two-document packet resolves; the same answer
against a one-document packet does not, and no amount of well-formed syntax changes that.

The `fp6` form is recognised **only inside parentheses**, which looks fussy and is not: six
characters drawn from `[0-9a-f]` is also the English word "decade", and a validator that read every
such word as a hash claim would reject an answer for using ordinary prose. The parentheses are what
`Citation.line` writes, so the narrow rule matches the form the model was actually shown.

Two doors, for the same reason `tool_router` has two. :func:`validate` raises, for the call site
that wants to stop. :func:`judge` returns a :class:`Verdict` carrying an :class:`Answer`, for the
assistant loop — whose correct behaviour on an uncited answer is to show the researcher a rejection
and write a row, not to unwind into an exception handler that might swallow both.

Pure: no store, no provider. The packet and the model's text are both arguments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..b8_hash import fp6
from .contracts import Answer, AnswerStatus, Citation, ContextPacket
from .errors import AnswerUncited, CitationMismatch

__all__ = [
    "FP6_PATTERN",
    "HASH_PATTERN",
    "ORDINAL_PATTERN",
    "Verdict",
    "cited_hashes",
    "cited_ordinals",
    "judge",
    "refuse_annotation",
    "validate",
]

#: `[2]`, `[2, 3]`, `[2][3]`. Matched loosely on purpose — the strictness is in the resolution step,
#: where an ordinal that is not in the packet fails regardless of how well it was punctuated.
ORDINAL_PATTERN = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")

#: A full digest, with or without B8's `sha256:` prefix. Sixty-four hex characters are not something
#: prose produces by accident, so this one is matched anywhere in the text.
HASH_PATTERN = re.compile(r"\b(?:sha256:)?([0-9a-f]{64})\b")

#: The six-character prefix, recognised only in the parenthesised form
#: :attr:`~.contracts.Citation.line` renders. See the module docstring: unparenthesised, this
#: pattern also matches "decade", and rejecting an answer for using a common word would be a
#: vocabulary problem masquerading as a policy.
FP6_PATTERN = re.compile(r"\(([0-9a-f]{6})\)")


def cited_ordinals(text: str) -> tuple[int, ...]:
    """Every ordinal the answer mentions, in first-seen order and without duplicates."""
    found: list[int] = []
    for group in ORDINAL_PATTERN.findall(str(text)):
        for part in group.split(","):
            value = int(part.strip())
            if value not in found:
                found.append(value)
    return tuple(found)


def cited_hashes(text: str) -> tuple[str, ...]:
    """Every hash claim in the answer: full digests anywhere, `fp6` only in parentheses."""
    found: list[str] = []
    for match in HASH_PATTERN.findall(str(text)) + FP6_PATTERN.findall(str(text)):
        if match not in found:
            found.append(match)
    return tuple(found)


def _hash_forms(packet: ContextPacket) -> frozenset[str]:
    """The tokens that legitimately refer to this packet or to a document inside it."""
    forms = {packet.packet_hash.removeprefix("sha256:"), fp6(packet.packet_hash)}
    for document in packet.documents:
        forms.add(document.content_digest.removeprefix("sha256:"))
        forms.add(fp6(document.content_digest))
    return frozenset(forms)


def validate(text: str, packet: ContextPacket) -> tuple[Citation, ...]:
    """The citations ``text`` resolves to, or a refusal. The raising door.

    Order matters here as much as anywhere in B8. A wrong hash is checked *before* the "no citation"
    case, because a model that cited a packet it was not given has made a specific claim, and
    reporting it as "uncited" would file the more interesting failure under the duller heading.
    """
    body = str(text)
    legitimate = _hash_forms(packet)
    for token in cited_hashes(body):
        if token not in legitimate:
            raise CitationMismatch(
                "the answer cites a hash this packet does not have, which is a citation to "
                "evidence the model was not given (F-35)",
                reason_code="CITATION_PACKET_MISMATCH",
                cited=token[:16],
                packet=fp6(packet.packet_hash),
                documents=len(packet.documents),
            )
    ordinals = cited_ordinals(body)
    sources = tuple(
        document.source for document in packet.documents if document.source and document.source in body
    )
    if not ordinals and not sources:
        raise AnswerUncited(
            "the answer cites nothing in the packet, so it is rejected rather than annotated: a "
            "footnote is something a researcher skims and a rejection is not (F-34, S-13)",
            reason_code="REJECTED_UNCITED",
            packet=fp6(packet.packet_hash),
            documents=len(packet.documents),
        )
    resolved: list[Citation] = []
    for ordinal in ordinals:
        if ordinal < 1 or ordinal > len(packet.documents):
            raise CitationMismatch(
                "the answer cites a document number this packet does not have",
                reason_code="CITATION_ORDINAL_UNKNOWN",
                cited=str(ordinal),
                documents=len(packet.documents),
                packet=fp6(packet.packet_hash),
            )
        resolved.append(packet.citation(ordinal))
    for source in sources:
        for citation in packet.citations:
            if citation.source == source and citation not in resolved:
                resolved.append(citation)
    return tuple(resolved)


@dataclass(frozen=True)
class Verdict:
    """The answer, and why — with the citation failure kept distinguishable in the audit row.

    `Answer` has three statuses and two of these failures share one, so the reason code is what
    survives into `ai_tool_call`'s row and into §26.2's `ai.rejected` line. F-35's second half asks
    for the mismatch to be "audited as a citation failure", and that is only possible if the two are
    still telling apart at the point something writes them down.
    """

    answer: Answer
    reason_code: str = ""
    detail: str = ""

    @property
    def accepted(self) -> bool:
        return self.answer.status is AnswerStatus.ANSWERED

    @property
    def line(self) -> str:
        if self.accepted:
            return self.answer.line
        return f"{self.answer.status.value}: {self.reason_code} {self.detail}".strip()


def judge(text: str, packet: ContextPacket, *, model_link: str) -> Verdict:
    """The non-raising door: §9.8's answer, accepted or rejected, ready to render and to audit.

    A rejection carries no text. That is :class:`~.contracts.Answer`'s own constraint and it is the
    point of S-13 — the temptation is to keep the body "for debugging", and a body kept beside a
    rejection is a body some UI eventually shows with a warning icon next to it.
    """
    try:
        citations = validate(text, packet)
    except (AnswerUncited, CitationMismatch) as failure:
        return Verdict(
            answer=Answer(
                status=AnswerStatus.REJECTED_UNCITED,
                packet_hash=packet.packet_hash,
            ),
            reason_code=failure.reason_code or failure.code,
            detail=str(failure.details.get("cited", ""))[:32],
        )
    return Verdict(
        answer=Answer(
            status=AnswerStatus.ANSWERED,
            text=str(text),
            citations=citations,
            packet_hash=packet.packet_hash,
            model_link=str(model_link),
        ),
        reason_code="",
        detail=f"{len(citations)} citations",
    )


def refuse_annotation(text: str, *, reason: str = "") -> None:
    """The refusal under the name a "just flag it as unsupported" shortcut would reach for (S-13).

    The caller has a plausible answer, no citation, and a UI that could show a warning badge. F-34
    is not about the badge — it is about who carries the burden. An annotated answer puts it on a
    researcher who is reading quickly; a rejection puts it back on the model that made the claim.

    Short, because `B8Error` truncates at `MAX_TEXT_CHARS` and ``reason`` is appended last.
    """
    raise AnswerUncited(
        "an uncited answer is rejected, not annotated: F-34 puts the burden on the model that made "
        "the claim rather than on a researcher reading quickly"
        + (f" (asked because: {reason})" if reason else ""),
        reason_code="REJECTED_UNCITED",
        length=len(str(text)),
    )
