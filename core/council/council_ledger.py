"""The only writer `core.council` has — kept out of the package's public surface on purpose.

`core/council/__init__.py` re-exports the contracts, the quorum reducer and the orchestrator, and
none of this. A caller that wants to persist a council names `council_ledger` in its import line,
where a reviewer reading the diff sees it. The alternative — a `record()` method on `CouncilResult`
— would put a database write one attribute away from every read of a council, and §16.1's rule that
the council decides nothing depends on the council also *doing* nothing.

The write itself is one transaction for the whole run (§23.1 boundary 1), which is the opposite of
the gate ledger's per-gate boundary and for the opposite reason. A gate chain stored up to its
fourth gate is a legible partial state — `missing` names the rest. A council stored with six of nine
seats is not: §6.2 says a `CouncilResult` has nine outcomes or does not exist, so six rows would be
a council that appears to have had six opinions, and nothing in the row set would say otherwise.

Non-idempotent at the deliberation level, idempotent at the write. Running the council again is a
new run with a new `result_id` — §22 calls this out, because the disagreement between two councils
over the same packet is data about the models, not a duplicate. What must not double-count is a
retried *commit* after a crash, and the `result_hash` covering all nine outcomes is what collapses
that.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from ..b8_hash import stored_hash
from .contracts import SEAT_NAMES, CouncilResult, CouncilState
from .quorum import QuorumReport, quorum_report, stored_quorum

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "CouncilReceipt",
    "council_row",
    "council_summary",
    "is_assembled",
    "record_council",
    "seat_rows",
    "stored_council",
    "stored_report",
]


@dataclass(frozen=True)
class CouncilReceipt:
    """What persisting one council did.

    ``written`` is `False` on a replay, and ``result_id`` is populated either way — a replayed
    council has an id, the one it was first written under, and a caller that needs to cite the run
    needs it whether or not this call created the row.

    ``quorum`` is on the receipt because the caller usually wants it immediately and reading it back
    off the row would be a second query returning a string where the enum member was already in
    hand.
    """

    result_id: str
    result_hash: str
    written: bool
    state: str
    quorum: str | None
    seats: int


# ---------------------------------------------------------------------------
# Row shapes. Separated from the write so a test can assert the mapping without a database.
# ---------------------------------------------------------------------------

def seat_rows(result: CouncilResult) -> list[dict[str, Any]]:
    """The nine seat mappings, in canonical order, with derived ordinals.

    `SeatOutcome.as_row` renders each one — including turning every enum member into its value,
    which matters more than it looks: `str()` on an enum gives `"SeatTier.D"`, a string the `TEXT`
    column accepts and every `CHECK` rejects, and the rejection arrives inside the transaction far
    from the mistake.
    """
    rows = [outcome.as_row() for outcome in result.outcomes]
    for row in rows:
        row["packet_hash"] = stored_hash(str(row["packet_hash"]))
    return rows


def council_row(result: CouncilResult, *, created_at: str) -> dict[str, Any]:
    """A whole `CouncilResult` as the store's keyword arguments.

    ``quorum`` goes through `stored_quorum`, which is `None` exactly when the state is not
    `ASSEMBLED`. §8.1's `CHECK` is `(state = 'ASSEMBLED') = (quorum IS NOT NULL)` and this is the
    one place that equivalence is rendered, so a caller cannot store an aborted council carrying a
    conclusion it never reached.

    ``hypothesis_version_id`` is carried through even though nothing in the council reads it. It is
    the join back to the hypothesis the packet was frozen for, and a council row that cannot name
    its hypothesis version is a deliberation about a moving target — B7's packet is pinned to one
    version, and the record has to say which.
    """
    return {
        "result_id": result.result_id,
        "candidate_id": result.candidate_id,
        "packet_hash": stored_hash(result.packet_hash),
        "input_hash": stored_hash(result.input_hash),
        "state": result.state.value,
        "quorum": stored_quorum(result),
        "disagreement": list(result.disagreement),
        "result_hash": result.result_hash,
        "seats": seat_rows(result),
        "created_at": created_at,
        "hypothesis_version_id": result.hypothesis_version_id,
    }


# ---------------------------------------------------------------------------
# Write.
# ---------------------------------------------------------------------------

def record_council(
    store: "B8Store", result: CouncilResult, *, created_at: str
) -> CouncilReceipt:
    """Persist one council: the result row, all nine seats, and the event, atomically.

    Refuses a blank ``result_id`` before touching the store. `CouncilResult.__post_init__` fills it
    from the result hash when the caller leaves it empty, so an empty one here means something
    constructed the dataclass by bypassing `__init__` — and an empty id would satisfy the `TEXT`
    column while colliding with every other council stored the same way.
    """
    if not str(result.result_id or "").strip():
        raise ValueError(
            "a stored council needs a result id; leave it empty and CouncilResult derives it "
            "from the result hash"
        )
    row = council_row(result, created_at=created_at)
    written = store.record_council(**row)
    return CouncilReceipt(
        result_id=result.result_id,
        result_hash=result.result_hash,
        written=written,
        state=result.state.value,
        quorum=row["quorum"],
        seats=len(row["seats"]),
    )


# ---------------------------------------------------------------------------
# Read back.
# ---------------------------------------------------------------------------

def stored_council(store: "B8Store", result_id: str) -> dict[str, Any]:
    """One stored council, with the seats that are missing named.

    ``missing`` mirrors `stored_chain`'s and is load-bearing for the same reason: a council read
    back with seven seat rows is not a council that had seven opinions. `record_council` writes all
    nine atomically so this should always be empty — which is precisely why it is worth asserting
    rather than assuming, since the state it detects is the one that would otherwise be summarised
    as a thin but valid council.

    ``objections`` and ``failures`` are derived here rather than left to the reader. "Which seats
    objected" computed at each call site is computed differently at each call site, and the version
    somebody writes counts `verdict == 'OBJECT'` while forgetting that a seat which never completed
    has no verdict at all.
    """
    header = store.council(result_id)
    seats = store.seat_outcomes(result_id)
    by_name = {str(row["seat_name"]): row for row in seats}
    return {
        "result_id": result_id,
        "council": header,
        "seats": by_name,
        "rows": seats,
        "missing": [name for name in SEAT_NAMES if name not in by_name],
        "objections": [
            row["seat_name"] for row in seats if row.get("verdict") == "OBJECT"
        ],
        "failures": [
            row["seat_name"] for row in seats if row.get("status") != "COMPLETED"
        ],
        "binding_failures": [
            row["seat_name"]
            for row in seats
            if row.get("status") != "COMPLETED" and bool(row.get("binding"))
        ],
    }


def stored_report(result: CouncilResult) -> QuorumReport:
    """The quorum report for a council that has already been assembled.

    Recomputed from the outcomes rather than read off `result.quorum`, so a council whose stored
    verdict disagrees with its own seats is detectable. That mismatch should be impossible — the
    orchestrator computes one and stores the other — and "should be impossible" is the category of
    thing worth being able to check from a row.
    """
    return quorum_report(result)


def is_assembled(result: CouncilResult) -> bool:
    """Whether this council reached a conclusion at all.

    A one-line helper with a reason to exist: the check people write inline is
    `result.quorum is not None`, which is correct today and stops being correct the moment anyone
    stores a quorum on an aborted run. The state is the authority; the quorum follows from it.
    """
    return result.state is CouncilState.ASSEMBLED


def council_summary(result: CouncilResult) -> Mapping[str, Any]:
    """A flat summary for a UI row or a log line, with no verdict-shaped number in it.

    No score, no ratio, no seat count divided by nine. §2.4's "agreement is not truth" is easiest to
    violate in a summary, because a summary is where a percentage looks like a courtesy — and a
    "67% of seats agreed" in a UI is read as a confidence by everyone who sees it.
    """
    report = quorum_report(result)
    return {
        "candidate_id": result.candidate_id,
        "result_id": result.result_id,
        "state": result.state.value,
        "quorum": None if result.quorum is None else result.quorum.value,
        "consensus": report.consensus.value,
        "advises_proceed": report.advises_proceed,
        "escalates": report.escalates,
        "objections": list(report.objections),
        "failed_seats": [outcome.seat_name for outcome in result.failed],
        "disagreement": list(result.disagreement),
        "reasons": list(report.reasons),
    }
