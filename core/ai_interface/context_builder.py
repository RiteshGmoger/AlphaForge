"""§9.5's packet: deterministic retrieval first, everything wrapped, nothing prose-shaped stored.

This is the module invariant I5 lives in — "retrieved text is evidence, never instruction" — and the
order of operations is the whole defence:

1. **Retrieval runs before any model is reached.** §9.5 is explicit ("deterministic retrieval
   **first**, model second") and test 225 checks it. :func:`require_retrieval_first` is the door a
   provider call has to pass, and it refuses two things: no packet at all, and a packet built for a
   different question. The second matters more than it looks — a loop that reuses last turn's packet
   has technically retrieved something, and every citation check downstream becomes a check against
   evidence nobody gathered for this question.
2. **Every external string is scrubbed, then wrapped, then measured.** Scrubbed first because a
   token in a retrieved document is a token in the model's context and SEC-08 is about exactly that
   surface; wrapped second so the fence is not itself rewritten; measured last because S-12's share
   is a share of what actually occupies the window, fence included.
3. **The packet is bounded and no document dominates.** Both enforced by
   :class:`~.contracts.ContextPacket`'s constructor, so a packet that exists obeyed them — and both
   *refuse* rather than truncate. A stuffed document that was trimmed to fit still had its head in
   the packet, and the head is where an instruction would be (S-12, SEC-22).
4. **What gets stored and logged is hashes and lengths.** :func:`serialise` is the AI-facing
   serialiser SEC-08 names, and it carries no document text at all: `ai_context_packet` has
   `question_hash` and `citations_json` and no prose column, which is I5 expressed as a schema.

:func:`guard_response_size` is S-21 and SEC-14 — refused **before parsing, on the decompressed
size**, because the shape the rule exists for is a small gzip body that expands to hundreds of
megabytes, and a parser that has already been handed that string is a parser that has already lost.

:func:`refuse_confidence` is SEC-24 and §26.3's last line: no "confidence" or "agreement
percentage", anywhere, because "logging one makes it real, and it is fabricated". It reads as
paranoid until you notice that R-3 names a fabricated agreement number as the single most likely
"improvement" somebody will propose.

Pure: no clock, no store, no provider. `built_at` is a caller argument.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

from ..b8_hash import digest
from ..security.redaction import scrub_document
from .contracts import (
    ContextPacket,
    Evidence,
    PacketDocument,
    bound,
    wrap_external,
)
from .errors import PacketDominated, ResponseTooLarge, RetrievalOutOfOrder

__all__ = [
    "FABRICATED_NUMBER_KEYS",
    "PROSE_KEYS",
    "build_context",
    "guard_response_size",
    "refuse_confidence",
    "refuse_unwrapped_evidence",
    "require_retrieval_first",
    "serialise",
    "wrap_evidence",
]

#: Key names that carry a number nobody measured. §26.3 forbids logging a "confidence" or an
#: "agreement percentage"; §15.5 forbids computing one from a council at all. Both spellings of the
#: same mistake are here, along with the two words a well-meaning refactor reaches for when the
#: obvious name is taken.
FABRICATED_NUMBER_KEYS: frozenset[str] = frozenset({
    "confidence", "confidence_score", "agreement", "agreement_percentage", "agreement_pct",
    "consensus", "consensus_score", "certainty", "probability_correct",
})

#: Key names that would put prose where §26.3 wants a hash. Checked by :func:`serialise` against
#: its own output, so the rule is enforced on the row that is about to be written rather than
#: asserted in a docstring above it.
PROSE_KEYS: frozenset[str] = frozenset({
    "text", "prompt", "document", "documents", "content", "body", "wrapped", "question",
})


def wrap_evidence(item: Evidence) -> PacketDocument:
    """One retrieved item as a packet document: scrubbed, wrapped, digested.

    The digest is over the *scrubbed* text, which is the text that entered the packet. Digesting the
    original would produce a citation that resolves to something the model never saw — reproducible
    in form and wrong in substance.

    B7's redactor is aggressive about long unbroken alphanumeric runs, so a document containing one
    reaches the model as `[REDACTED]`. That is the intended trade and not a rough edge: such a run is
    shaped exactly like a key, and I7 is worth more than the fidelity of a document that reads like
    one. Ordinary prose is unaffected, because prose has spaces in it.

    `scrub_document` rather than `scrub`: the log-surface scrubber truncates at 240 characters and
    flattens newlines, which would turn every document in a 60,000-character packet into a stub.
    Same patterns, same single implementation — only the two log-specific steps differ.
    """
    clean = scrub_document(item.text)
    return PacketDocument(
        source=item.source,
        kind=item.kind,
        wrapped=wrap_external(clean, source=item.source, kind=item.kind),
        content_digest=Evidence(source=item.source, kind=item.kind, text=clean).digest,
    )


def build_context(
    question: str,
    retrieved: Sequence[Evidence],
    *,
    built_at: str,
) -> ContextPacket:
    """§9.8's `build_context(question, retrieved) -> ContextPacket`.

    Retrieval order is preserved. Sorting by hash would make the packet canonical and destroy
    whatever ranking the retriever produced, and a packet whose most relevant document is third is a
    packet that answers worse for no security gain — the security comes from the wrapping and the
    share cap, neither of which cares about order.

    Exact duplicates are collapsed. Two copies of one document are two shares of the packet, which
    is S-12's cap defeated by repetition rather than by length, and the collapse is on the content
    digest so a genuinely different document from the same source still counts twice.
    """
    if not retrieved:
        raise RetrievalOutOfOrder(
            "there is nothing to build a packet from: §9.5 puts deterministic retrieval first, so "
            "an empty result is a retrieval that has not run rather than a question with no answer",
            reason_code="RETRIEVAL_EMPTY",
            question_chars=len(str(question)),
        )
    documents: list[PacketDocument] = []
    seen: set[str] = set()
    for item in retrieved:
        if not isinstance(item, Evidence):
            raise RetrievalOutOfOrder(
                "a packet is built from typed Evidence, so its kind travels with it (S-1, S-9)",
                reason_code="RETRIEVAL_UNTYPED",
                got=type(item).__name__,
            )
        document = wrap_evidence(item)
        if document.content_digest in seen:
            continue
        seen.add(document.content_digest)
        documents.append(document)
    return ContextPacket(
        question=str(question),
        documents=tuple(documents),
        built_at=str(built_at),
    )


def require_retrieval_first(packet: ContextPacket | None, *, question: str) -> ContextPacket:
    """The packet a provider call may be given, or :class:`RetrievalOutOfOrder` (§9.5, test 225).

    Two refusals, and the second is the one a loop actually trips. A missing packet is the obvious
    case; a packet whose `question_hash` does not match *this* question is the case where retrieval
    ran, last turn, for something else — and every citation check downstream would then be checking
    an answer against evidence gathered for a different question, which is unfalsifiable rather than
    merely wrong.
    """
    if packet is None:
        raise RetrievalOutOfOrder(
            "no packet: a model reached before retrieval has no evidence to be checked against, so "
            "every citation check after it becomes unfalsifiable (§9.5, test 225)",
            reason_code="RETRIEVAL_AFTER_MODEL",
            question_chars=len(str(question)),
        )
    if packet.question_hash != digest(str(question)):
        raise RetrievalOutOfOrder(
            "this packet was built for a different question, which is retrieval that ran but not "
            "for what is being asked now",
            reason_code="RETRIEVAL_QUESTION_MISMATCH",
            packet=packet.packet_hash[:14],
            documents=len(packet.documents),
        )
    return packet


def guard_response_size(
    decompressed_bytes: int,
    *,
    source: str = "",
    compressed_bytes: int | None = None,
) -> int:
    """S-21 and SEC-14: refuse an oversized response **before parsing**, on the decompressed size.

    ``compressed_bytes`` is accepted and never compared against the ceiling — it travels into the
    refusal's details because the ratio is the interesting number when this fires. A body that is
    nine kilobytes on the wire and four hundred megabytes in memory is not a large response; it is a
    decompression bomb, and the two are worth telling apart in an incident.
    """
    size = int(decompressed_bytes)
    ceiling = bound("response_bytes_max")
    if size > ceiling:
        raise ResponseTooLarge(
            "the response is over its byte ceiling and is refused before parsing, because a parser "
            "handed it has already spent the memory the bound exists to protect",
            reason_code="RESPONSE_TOO_LARGE",
            source=str(source)[:60],
            size=size,
            ceiling=ceiling,
            wire=int(compressed_bytes) if compressed_bytes is not None else -1,
        )
    return size


def refuse_confidence(payload: Mapping[str, Any] | Iterable[str]) -> None:
    """SEC-24 and §26.3: no confidence number, no agreement percentage, in a log or a row.

    Raised rather than dropped. A key silently removed on the way to the database is a key that is
    still computed, still passed around, and still displayed by whatever built the mapping — and
    R-3 is the reminder that a number is easier to render than nine outcomes, so the pressure to
    keep one is real and continuous.
    """
    keys = payload.keys() if isinstance(payload, Mapping) else payload
    offending = tuple(sorted(
        str(key) for key in keys if str(key).lower() in FABRICATED_NUMBER_KEYS
    ))
    if offending:
        raise PacketDominated(
            "that field is a number nobody measured: §26.3 forbids logging a confidence or an "
            "agreement percentage, and §15.5 forbids computing one from a council",
            reason_code="FABRICATED_NUMBER",
            fields=",".join(offending)[:120],
        )


def serialise(packet: ContextPacket, *, session_id: str) -> dict[str, Any]:
    """The AI-facing serialiser SEC-08 names: hashes, lengths and citations, and no prose.

    Shaped for `ai_context_packet`, which has `question_hash` and `citations_json` and no column a
    document could go in. The check at the end is over this function's own output rather than over
    its input, so a field added here in six months fails the check that was written for it.
    """
    row = {
        "session_id": str(session_id),
        "question_hash": packet.question_hash,
        "evidence_packet_hash": packet.packet_hash,
        "citation_count": len(packet.documents),
        "citations": [
            {
                "ordinal": item.ordinal,
                "source": item.source,
                "content_digest": item.content_digest,
            }
            for item in packet.citations
        ],
        "document_chars": [document.chars for document in packet.documents],
        "document_shares": list(packet.shares),
        "document_kinds": [document.kind.value for document in packet.documents],
        "chars": packet.chars,
        "built_at": packet.built_at,
    }
    refuse_confidence(row)
    leaked = tuple(sorted(key for key in row if key.lower() in PROSE_KEYS))
    if leaked:
        raise PacketDominated(
            "this row carries prose where §26.3 wants a hash: a stored document is retrieved text "
            "that outlives the turn, and I5 is what keeps it out of the schema",
            reason_code="PACKET_PROSE_STORED",
            fields=",".join(leaked)[:120],
        )
    return row


def refuse_unwrapped_evidence(text: str, *, source: str = "") -> None:
    """The refusal under the name a "just append the document" shortcut would reach for (S-1, I5).

    The honest caller has a document, a question, and a string-formatting expression that would put
    them together in one line. The reason there is no such line is that the fence is what tells the
    model the difference between what it was asked and what it was shown, and a packet assembled by
    concatenation has removed that distinction while looking identical from the outside.
    """
    raise PacketDominated(
        "external text enters a packet wrapped: S-1 fences every retrieved string, and text pasted "
        "in raw is an instruction the model has no way to tell from the question",
        reason_code="EVIDENCE_NOT_WRAPPED",
        source=str(source)[:60],
        length=len(str(text)),
    )
