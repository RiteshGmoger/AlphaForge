"""The one place a pure gate result becomes a stored row (§5.3, §7.1, §23.1).

`core.gates.engine` decides and `core.b8_store` records, and neither knows the other exists.
That separation is what makes the engine testable without a database and the store testable
without an evidence packet — but it leaves a gap, and this module is the gap, filled once.

Why it is a module and not four lines at each call site:

- **A `GateChainResult` is five gates and a `LadderReport` is nine steps, and both are
  all-or-nothing.** §23.1's boundaries 2 and 3 are per-gate and per-report respectively, so
  persisting a chain is five units of work and persisting its ladder is one more. A caller that
  wrote that loop itself would eventually write it with an early `break` on the first `FAIL` —
  and invariant I3 says every attempt is counted, including the losers.
- **`NotEvaluated` decomposes in exactly one direction.** The store spells the third state as
  three columns; the engine spells it as a type. Two translations of that is two chances for a
  stored `NOT_EVALUATED` to lose its prerequisite, and a third state with no prerequisite is
  indistinguishable on a dashboard from a gate nobody ran.
- **The report hash has to cover the report.** `gt_ladder_report.report_hash` is what makes "is
  this the same ladder run" answerable; computing it from the dataclass here means it covers the
  fields the dataclass has, rather than the fields whichever caller wrote the insert remembered.

Impure only in that it writes: no clock, no provider, no network, no randomness. Every timestamp
is a parameter, for §23.2's reason and for the plainer one that a ledger which read the clock
could not be tested at a boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from ..b8_hash import digest, stored_hash
from .contracts import (
    GATE_ORDER,
    GateChainResult,
    GateEval,
    GateName,
    LadderReport,
    LadderStep,
)
from .not_evaluated import is_not_evaluated

if TYPE_CHECKING:  # pragma: no cover - import cycle only matters to a type checker
    from ..b8_store import B8Store

__all__ = [
    "ChainReceipt",
    "LadderReceipt",
    "gate_eval_row",
    "ladder_report_hash",
    "ladder_step_row",
    "record_chain",
    "record_ladder_report",
    "stored_chain",
]


@dataclass(frozen=True)
class LadderReceipt:
    """What persisting one ladder report did.

    ``written`` is `False` on a replay. It is a separate field from ``report_id`` rather than a
    `None` id, because a replayed report *has* an id — the one it was written under the first
    time — and a caller that needs to cite the report needs that id whether or not this call was
    the one that created it.
    """

    report_id: str
    report_hash: str
    written: bool


@dataclass(frozen=True)
class ChainReceipt:
    """What persisting one gate chain did, gate by gate.

    ``written`` maps gate name to whether *this* call inserted the row. All five keys are always
    present, mirroring `GateChainResult.evaluations`: a receipt that omitted the gates that were
    replays would make "did the chain persist completely" unanswerable from the receipt alone.

    Keys are the gate's `.value` — `"G0"`, not `"GateName.G0"`. `str()` on an enum member renders
    the qualified name, and a receipt keyed that way looks fine in a log line and then fails every
    `receipt.written["G0"]` a caller writes.
    """

    candidate_id: str
    written: Mapping[str, bool]
    ladder: LadderReceipt | None = None

    @property
    def any_written(self) -> bool:
        return any(self.written.values())

    @property
    def fully_replayed(self) -> bool:
        return not self.any_written


# ---------------------------------------------------------------------------
# Row shapes. Separated from the writes so a test can assert the mapping without a database, and
# so a report can render the same shape the store holds.
# ---------------------------------------------------------------------------

def gate_eval_row(
    evaluation: GateEval, *, packet_hash: str, input_hash: str, preregistration_id: str
) -> dict[str, Any]:
    """One `GateEval` as the store's keyword arguments.

    ``trial_count`` defaults to `0` and not to `None`. §7.1 stores it on every row — including
    the gates that do not use it — so that a row can be re-read later to check whether it was
    entitled to its verdict, and a `NULL` there would make that check return "unknown" for four
    gates out of five.

    The evaluation's own ``packet_hash`` and ``input_hash`` win when it carries them. The engine
    fills them for the gates that read a packet; the parameters cover the rest, so a chain
    persists under one input hash without the caller having to patch the dataclasses first.
    """
    return {
        "candidate_id": evaluation.candidate_id,
        "gate": evaluation.gate,
        "verdict": evaluation.verdict,
        "reasons": list(evaluation.reasons),
        "trial_count": 0 if evaluation.trial_count is None else int(evaluation.trial_count),
        "packet_hash": stored_hash(evaluation.packet_hash or packet_hash),
        "input_hash": stored_hash(evaluation.input_hash or input_hash),
        "preregistration_id": preregistration_id,
    }


def ladder_step_row(step: LadderStep) -> dict[str, Any]:
    """One `LadderStep` as the store's step mapping.

    ``decided_at`` on a step is the *grade* it was decided at — `"0.75"`, `"1.0"` — and not a
    timestamp, despite the name it carries in both §6.3 and the schema. Passed through unchanged
    rather than renamed here: the column and the dataclass field agree today, and a translation
    layer that quietly fixed the name would make grepping the spec for `decided_at` land on
    nothing.
    """
    return {
        "step_index": int(step.index),
        "name": step.name,
        "condition_active": step.condition_active,
        "observed": step.observed,
        "required_075": step.required_075,
        "required_085": step.required_085,
        "required_100": step.required_100,
        "verdict": step.verdict,
        "remedy": step.remedy,
        "margin": step.margin,
        "decided_at": step.decided_at,
    }


def ladder_report_hash(report: LadderReport) -> str:
    """§7.1's `report_hash`, over the whole report including all nine steps.

    Covers the steps and not only the summary. `clears_at` and `first_failure` are derived from
    the steps, so a hash over the summary alone would call two runs identical when a rung's
    observed value had changed without moving the grade — which is exactly the change a
    researcher tuning a parameter needs to see.

    A `NotEvaluated` verdict contributes its stored spelling and its reason, never the object: a
    hash over an object identity is a hash that changes on every process restart.
    """
    return digest(
        {
            "candidate_id": report.candidate_id,
            "region": report.region,
            "delay": report.delay,
            "clears_at": report.clears_at,
            "first_failure": report.first_failure,
            "weight_band": report.weight_band,
            "sharpe_base": report.sharpe_base,
            "steps": [
                {
                    "index": int(step.index),
                    "name": step.name,
                    "condition_active": step.condition_active,
                    "observed": step.observed,
                    "required_075": step.required_075,
                    "required_085": step.required_085,
                    "required_100": step.required_100,
                    "verdict": (
                        "NOT_EVALUATED" if is_not_evaluated(step.verdict) else step.verdict
                    ),
                    "not_evaluated_reason": step.not_evaluated_reason,
                    "remedy": step.remedy,
                    "margin": step.margin,
                    "decided_at": step.decided_at,
                }
                for step in report.steps
            ],
        }
    )


# ---------------------------------------------------------------------------
# Writes.
# ---------------------------------------------------------------------------

def record_ladder_report(
    store: "B8Store",
    report: LadderReport,
    *,
    report_id: str | None = None,
    input_hash: str,
    created_at: str,
) -> LadderReceipt:
    """Persist one ladder report and its nine steps (§23.1 boundary 3).

    ``report_id`` defaults to the report hash, which is what makes the write idempotent by
    content: the same ladder run recorded twice collapses, and two genuinely different runs get
    two rows without the caller having to invent an id scheme. A caller with its own id may pass
    one — B7's evidence packets already carry ids and reusing them keeps the two joinable.
    """
    report_hash = ladder_report_hash(report)
    identifier = report_id or report_hash
    written = store.record_ladder(
        report_id=identifier,
        candidate_id=report.candidate_id,
        region=report.region,
        delay=report.delay,
        clears_at=report.clears_at,
        first_failure=report.first_failure,
        weight_band=report.weight_band,
        sharpe_base=report.sharpe_base,
        input_hash=input_hash,
        report_hash=report_hash,
        steps=[ladder_step_row(step) for step in report.steps],
        created_at=created_at,
    )
    return LadderReceipt(report_id=identifier, report_hash=report_hash, written=written)


def record_chain(
    store: "B8Store",
    result: GateChainResult,
    *,
    preregistration_id: str,
    packet_hash: str,
    decided_at: str,
    input_hash: str | None = None,
    include_ladder: bool = True,
) -> ChainReceipt:
    """Persist a whole gate chain, all five gates, plus its ladder if it has one.

    Five writes and not one, because §23.1's boundary 2 is per gate: the atomic unit is "a gate's
    verdict and its row", and batching all five into one transaction would mean a chain that
    failed to store G4 would also lose the G0 that had already been decided. §5.7's journal is
    what makes the window between them survivable.

    Every gate is written, including the ones that ran after ``blocked_at`` and returned
    `NOT_EVALUATED` because the chain had already stopped. Invariant I3 — every attempt counted,
    including the losers — and the practical form of it: a chain stored only up to its first
    failure is indistinguishable from a chain that was cut short by a crash.

    The ladder is written *before* the gates. G4's verdict cites the ladder, and a reader that
    found the citation before the thing cited would have to treat a missing report as ambiguous
    between "not written yet" and "lost". Ordering it first makes the only possible partial state
    a ladder with no chain, which reads unambiguously as an interrupted write.
    """
    resolved_input_hash = input_hash or result.input_hash or ""
    if not resolved_input_hash:
        raise ValueError(
            "a stored gate chain needs the input hash of what it read; "
            "pass input_hash= or use a GateChainResult that carries one"
        )

    ladder_receipt: LadderReceipt | None = None
    if include_ladder and result.ladder is not None:
        ladder_receipt = record_ladder_report(
            store, result.ladder, input_hash=resolved_input_hash, created_at=decided_at
        )

    written: dict[str, bool] = {}
    for evaluation in result.evaluations:
        row = gate_eval_row(
            evaluation,
            packet_hash=packet_hash,
            input_hash=resolved_input_hash,
            preregistration_id=preregistration_id,
        )
        gate = row["gate"]
        key = gate.value if isinstance(gate, GateName) else str(gate)
        written[key] = store.record_gate_eval(decided_at=decided_at, **row)
    return ChainReceipt(
        candidate_id=result.candidate_id, written=written, ladder=ladder_receipt
    )


# ---------------------------------------------------------------------------
# Read back.
# ---------------------------------------------------------------------------

def stored_chain(store: "B8Store", candidate_id: str) -> dict[str, Any]:
    """One candidate's stored chain, keyed by gate, with the gates that are missing named.

    ``missing`` is the load-bearing key. A candidate with three stored gates is not a candidate
    that passed three gates — it is a candidate whose chain was interrupted, and a reader handed
    only the rows that exist would summarise it as though the other two had never been asked for.
    §5.3's five are always five.
    """
    rows = store.gate_evals(candidate_id)
    by_gate: dict[str, dict[str, Any]] = {}
    for row in rows:
        by_gate.setdefault(str(row["gate"]), row)
    return {
        "candidate_id": candidate_id,
        "gates": by_gate,
        "rows": rows,
        "missing": [gate.value for gate in GATE_ORDER if gate.value not in by_gate],
        "blocking": [row for row in rows if row["verdict"] != "PASS"],
    }

