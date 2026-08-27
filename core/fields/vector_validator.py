"""VECTOR reduction, turnover hazards and paired vectors (B6.md §6) — pure.

Stage 3 flags VECTOR fields; it does not reject them, because a VECTOR field wrapped in a
``vec_*`` reducer is a perfectly good alpha input (``8.md:190``). The refusal belongs here,
at the pre-simulation gate, which is the first point that can see the *expression* and
therefore the first point that can tell a reduced vector from an unreduced one. Catching it
here costs nothing; catching it at simulation time costs a slot.

Three checks, and each one answers a question the other two cannot:

* **Unreduced VECTOR** — the field appears outside every ``vec_*(...)`` argument list.
  E-10: a field already inside one passes, whichever reducer it is.
* **Reduction on a MATRIX** — a non-VECTOR field is a *direct* argument of a ``vec_*``
  call (E-11). Direct, not merely nested, because ``vec_avg(if_else(m > 0, v, 0))`` is a
  different claim about ``m`` than ``vec_avg(m)`` is, and only the second is what E-11
  describes.
* **Turnover outside the band** — ``8.md:196``. Missing turnover is ``UNKNOWN``, never
  ``HIGH``: §6.2 forbids reading absent metadata as a measurement.

No I/O, no clock (§3.1's purity rule) — which is why ``detect_paired_vectors`` takes
``detected_at`` from the caller instead of asking the system what time it is.
"""
from __future__ import annotations

import re
from collections.abc import Sequence

from .contracts import DataFieldRecord, Hazard, PairedVector, Verdict
from .reason_codes import ReasonCode
from .worldquant_compat import turnover_band

VECTOR_TYPE = "VECTOR"

#: The reducers ``8.md`` names. Any ``vec_*`` call counts as a wrapper for E-10 — this
#: tuple is what the gate *suggests*, not the set it recognises, because refusing an
#: operator merely because this list is short would be an assumption about the platform.
REDUCTION_OPERATORS: tuple[str, ...] = (
    "vec_avg", "vec_count", "vec_median", "vec_sum", "vec_max", "vec_min",
)

#: ``labs.md:3179``. The one pairing the documentation states outright; everything else
#: this module finds is ``INFERRED_NAMING`` and says so.
DOCUMENTED_PAIRS: tuple[tuple[str, str], ...] = (
    ("anl14_recvalue", "anl14_rec_broker"),
)

#: ``(value suffix, key suffix)`` — the naming shape the documented pair exhibits. Kept
#: deliberately short: a looser suffix such as ``id`` would pair half the catalogue on
#: nothing but spelling, and every pair this produces is offered to a human as a guess.
PAIR_SUFFIXES: tuple[tuple[str, str], ...] = (("value", "broker"),)

VECTOR_CITATION = "8.md:190"
TURNOVER_CITATION = "8.md:196"
PAIR_CITATION = "labs.md:3179"

_VEC_CALL = re.compile(r"(?<![\w.])(vec_[A-Za-z0-9_]+)\s*\(")
_TURNOVER_REMEDIES: tuple[str, ...] = ("ts_rank", "ts_decay")


def requires_reduction(field: DataFieldRecord) -> bool:
    """True for a VECTOR field, which is the only kind that needs a ``vec_*`` wrapper."""
    return str(field.type).upper() == VECTOR_TYPE


def reduction_operators() -> tuple[str, ...]:
    """The reducers to suggest in a ``VECTOR_REQUIRES_REDUCTION`` message."""
    return REDUCTION_OPERATORS


class _VecCall:
    """One ``vec_*(...)`` call: where it starts, where it ends, and its direct arguments."""

    __slots__ = ("operator", "start", "end", "args")

    def __init__(self, operator: str, start: int, end: int, args: tuple[tuple[int, int], ...]):
        self.operator = operator
        self.start = start
        self.end = end
        self.args = args


def _vec_calls(expr: str) -> tuple[_VecCall, ...]:
    """Every ``vec_*`` call in ``expr`` with a balanced-paren argument span.

    An unbalanced expression is not rejected here: expression syntax is the simulator's
    business, and a gate that refuses a typo with a *vector* reason code would send the
    caller to fix the wrong thing. The span simply runs to the end of the text.
    """
    calls: list[_VecCall] = []
    for match in _VEC_CALL.finditer(expr):
        open_at = match.end() - 1
        depth = 0
        close_at = len(expr)
        arg_start = open_at + 1
        args: list[tuple[int, int]] = []
        for index in range(open_at, len(expr)):
            char = expr[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    close_at = index
                    args.append((arg_start, index))
                    break
            elif char == "," and depth == 1:
                args.append((arg_start, index))
                arg_start = index + 1
        calls.append(_VecCall(match.group(1), open_at + 1, close_at, tuple(args)))
    return tuple(calls)


def _occurrences(expr: str, field_id: str) -> tuple[int, ...]:
    """Where ``field_id`` appears as a whole identifier, not as part of a longer name."""
    pattern = re.compile(rf"(?<![\w.]){re.escape(field_id)}(?![\w.])")
    return tuple(match.start() for match in pattern.finditer(expr))


def _is_direct_argument(expr: str, call: _VecCall, position: int) -> bool:
    """True when ``position`` sits at the top level of one of ``call``'s arguments."""
    for start, end in call.args:
        if not start <= position < end:
            continue
        depth = 0
        for index in range(start, position):
            if expr[index] == "(":
                depth += 1
            elif expr[index] == ")":
                depth -= 1
        if depth == 0:
            return True
    return False


def unreduced_vectors(expr: str, fields: Sequence[DataFieldRecord]) -> tuple[str, ...]:
    """VECTOR ids used outside every ``vec_*`` argument list, in ``fields`` order."""
    calls = _vec_calls(expr)
    offending: list[str] = []
    for field in fields:
        if not requires_reduction(field):
            continue
        positions = _occurrences(expr, field.field_id)
        if not positions:
            continue
        if any(
            not any(call.start <= position < call.end for call in calls)
            for position in positions
        ):
            offending.append(field.field_id)
    return tuple(offending)


def invalid_reductions(expr: str, fields: Sequence[DataFieldRecord]) -> tuple[str, ...]:
    """Non-VECTOR ids passed straight into a ``vec_*`` call (E-11), in ``fields`` order."""
    calls = _vec_calls(expr)
    offending: list[str] = []
    for field in fields:
        if requires_reduction(field):
            continue
        positions = _occurrences(expr, field.field_id)
        if any(
            _is_direct_argument(expr, call, position)
            for call in calls for position in positions
        ):
            offending.append(field.field_id)
    return tuple(offending)


def validate_expression(expr: str, fields: Sequence[DataFieldRecord]) -> Verdict:
    """The pre-simulation gate: one verdict for one expression.

    Unreduced vectors are reported before invalid reductions. The order is fixed rather
    than incidental so the same expression always yields the same reason code, and the
    unreduced case comes first because it is the failure stage 3 already annotated —
    the caller has been told to expect it.
    """
    text = str(expr)
    unreduced = unreduced_vectors(text, fields)
    if unreduced:
        return Verdict(False, ReasonCode.VECTOR_REQUIRES_REDUCTION.value, {
            "field_id": unreduced[0], "field_ids": unreduced,
            "required_wrapper": "vec_*", "suggested": REDUCTION_OPERATORS,
            "citation": VECTOR_CITATION,
        })
    invalid = invalid_reductions(text, fields)
    if invalid:
        return Verdict(False, ReasonCode.INVALID_REDUCTION_ON_MATRIX.value, {
            "field_id": invalid[0], "field_ids": invalid,
            "citation": VECTOR_CITATION,
        })
    return Verdict(True, "", {"citation": VECTOR_CITATION})


def turnover_hazard(field: DataFieldRecord) -> Hazard | None:
    """``8.md:196``'s band, and the honest answer when turnover was never reported.

    ``LOW`` and ``HIGH`` are separate kinds because the remedies differ in direction: a
    field that barely moves is a different problem from one that churns, and collapsing
    both into ``HIGH`` would put a wrong word in front of a human.
    """
    low, high = turnover_band()
    if field.turnover is None:
        return Hazard("UNKNOWN", field.field_id, None, (low, high),
                      _TURNOVER_REMEDIES, TURNOVER_CITATION)
    observed = float(field.turnover)
    if observed < low:
        return Hazard("LOW", field.field_id, observed, (low, high),
                      _TURNOVER_REMEDIES, TURNOVER_CITATION)
    if observed > high:
        return Hazard("HIGH", field.field_id, observed, (low, high),
                      _TURNOVER_REMEDIES, TURNOVER_CITATION)
    return None


def _stem(field_id: str, suffix: str) -> str | None:
    """``anl14_rec_broker`` + ``broker`` → ``anl14rec``; ``None`` if the suffix is absent.

    Underscores are stripped before the comparison because the documented pair does not
    place them consistently — ``anl14_recvalue`` against ``anl14_rec_broker`` — and a
    heuristic that insisted on matching punctuation would find nothing at all.
    """
    normalised = re.sub(r"[^a-z0-9]", "", field_id.lower())
    if not normalised.endswith(suffix) or len(normalised) == len(suffix):
        return None
    return normalised[: -len(suffix)]


def _pair_orientation(first: str, second: str) -> tuple[str, str] | None:
    """Which id is the value vector and which is the key, by name only.

    ``anl14_recvalue`` ↔ ``anl14_rec_broker`` is the shape: the two vectors correspond
    positionally, one carrying the measurement and one the key it belongs to. Naming is
    weak evidence, which is exactly why the pair this returns is labelled
    ``INFERRED_NAMING`` and never ``DOCUMENTED``.
    """
    for value_suffix, key_suffix in PAIR_SUFFIXES:
        for candidate_value, candidate_key in ((first, second), (second, first)):
            value_stem = _stem(candidate_value, value_suffix)
            key_stem = _stem(candidate_key, key_suffix)
            if value_stem is not None and value_stem == key_stem:
                return candidate_value, candidate_key
    return None


def detect_paired_vectors(
    fields: Sequence[DataFieldRecord], *, detected_at: str = "",
) -> tuple[PairedVector, ...]:
    """Vectors that only mean something read together, documented ones first.

    ``detected_at`` is the caller's timestamp. This module has no clock (§3.1), and a
    "detected at" that the module invented would make two identical runs disagree.
    """
    stamp = str(detected_at)
    by_id = {field.field_id: field for field in fields}
    found: list[PairedVector] = []
    seen: set[tuple[str, str]] = set()

    for value_id, key_id in DOCUMENTED_PAIRS:
        if value_id in by_id and key_id in by_id:
            seen.add((value_id, key_id))
            found.append(PairedVector(
                value_field_id=value_id,
                key_field_id=key_id,
                evidence="DOCUMENTED",
                confidence_basis=f"{PAIR_CITATION} positional correspondence",
                detected_at=stamp,
            ))

    vectors = [field.field_id for field in fields if requires_reduction(field)]
    for index, first in enumerate(vectors):
        for second in vectors[index + 1:]:
            oriented = _pair_orientation(first, second)
            if oriented is None or oriented in seen:
                continue
            seen.add(oriented)
            found.append(PairedVector(
                value_field_id=oriented[0],
                key_field_id=oriented[1],
                evidence="INFERRED_NAMING",
                confidence_basis="name similarity only; no documentation",
                detected_at=stamp,
            ))
    return tuple(found)


def orphaned_pairs(
    pairs: Sequence[PairedVector], surviving_ids: Sequence[str],
) -> tuple[PairedVector, ...]:
    """E-34: pairs where exactly one half survived the funnel.

    A value vector without its key is not half-useful, it is unusable — the numbers no
    longer say what they are about. The funnel surfaces these rather than dropping the
    survivor silently, because the human choosing a shortlist is the one who can decide
    whether to re-admit the key or abandon the pair.
    """
    alive = set(surviving_ids)
    return tuple(
        pair for pair in pairs
        if (pair.value_field_id in alive) != (pair.key_field_id in alive)
    )


__all__ = [
    "DOCUMENTED_PAIRS", "PAIR_CITATION", "PAIR_SUFFIXES", "REDUCTION_OPERATORS",
    "TURNOVER_CITATION", "VECTOR_CITATION", "VECTOR_TYPE", "detect_paired_vectors",
    "invalid_reductions", "orphaned_pairs", "reduction_operators", "requires_reduction",
    "turnover_hazard", "unreduced_vectors", "validate_expression",
]
