"""B8 S12: §33's integration tests — I-01…I-32 and §33.1's pairs P-1…P-8.

Every test here drives a **real SQLite database** in `tmp_path`, the real ledgers, and the §3.2
fixtures. No network, no SDK, no model provider, no clock beyond the fixed timestamps below. That
is not a purity flourish: §33's opening line makes it the definition of the suite, and a test that
reached a provider would be measuring the provider's mood rather than B8's wiring.

**What an integration test proves here that a unit test cannot.** The stage suites each assert one
module's contract against in-memory objects. These assert the *seams*: that the hash a council
computed is the hash a gate ledger stored, that a `NOT_EVALUATED` survives a round trip through
SQLite as itself rather than as `0`, that a `FATAL` decision produces two journal rows and not one,
and that the caps in §5.8 are enforced by a database trigger after the application check has been
bypassed. Each of those is a claim about two modules agreeing, and neither module's own tests can
make it.

**Three rules the file follows throughout.**

- *Refusals are asserted with `pytest.raises` or against a named unknown, never against a log line*
  (§34's preamble). A log line can be deleted and a test that greps one still passes.
- *The slice test asserts shape, not the spec's illustrative numbers* (§33.2, U-18). `86,995 → ~15`
  is an illustration; a test that pinned `15` would break the day the platform adds a dataset and
  teach nobody anything when it did.
- *Pairs are written as pairs* (§33.1). Half A proves the mechanism fires; half B proves the honest
  alternative still survives. "Don't know" and "no" sharing a code path is the single failure mode
  §33.1 exists to catch, and only the pair can catch it.

Where a spec row cannot be honestly closed by a test in this repository — I-30's pre-B8 migration
number, I-31's live UI screens, and the human-judgement rows of §36 — the test asserts the part that
is checkable *and its docstring says which part is not*, rather than asserting something adjacent and
letting a green tick imply the rest.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from dataclasses import fields as dataclass_fields
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

import pytest

from core.ai_interface import ai_ledger as ai
from core.ai_interface import capability_wall
from core.ai_interface.agent import AgentTurn, answer, handle_tool
from core.ai_interface.contracts import (
    UNTRUSTED_LABEL,
    AnswerStatus,
    Evidence,
    EvidenceKind,
    Filter,
    FilterOp,
    SortDirection,
    ToolOutcome,
    TypedQuery,
)
from core.ai_interface.errors import CapabilityDenied, HypothesisOrigination
from core.ai_interface.permissions import DENIED_TOOLS, PermissionClass
from core.ai_interface.proposal import (
    AWAITING_HUMAN,
    HUMAN_AUTHORED_COMMANDS,
    PROPOSABLE,
    envelope_for,
    propose,
)
from core.b8_errors import CapExceeded
from core.b8_hash import raw_digest, stored_hash, strip_prefix
from core.b8_store import MIGRATIONS, SCHEMA_VERSION, B8Store, StoreRefused
from core.contracts.commands import B6_HUMAN_ONLY_COMMANDS, COMMAND_SPECS
from core.contracts.dtos import (
    RECORD_SET_NAMES,
    ControlTowerDTO,
    RecordSetAvailability,
    SubmissionBoardDTO,
    weight_verdict,
)
from core.council import (
    SEATS,
    CouncilPlan,
    CouncilState,
    QuorumVerdict,
    SeatOpinion,
    SeatStatus,
    SeatVerdict,
    council_result_hash,
    run_council,
)
from core.council.council_ledger import council_row, record_council, stored_council
from core.gates import (
    INSUFFICIENT_TRIALS,
    MINIMUM_TRIALS_FOR_DEFLATION,
    GateName,
    GateVerdict,
    SubUniverseAgreement,
    WeightVerdict,
    band_for,
    compute_subuniverse,
    evaluate_gates,
    evaluate_ladder,
    gate_input_hash,
    is_not_evaluated,
)
from core.gates.gate_ledger import ladder_report_hash, record_chain, stored_chain
from core.judges import (
    Decision,
    DecisionUnjournalled,
    Severity,
    Signal,
    TrialVerdict,
    classify_severity,
    judge_trial,
    severity_for,
    trial_decision,
)
from core.judges.decision_journal import (
    IDEMPOTENT_ACTIONS,
    NON_IDEMPOTENT_ACTIONS,
    act,
    carry_out,
    decide,
    is_idempotent,
    journal_history,
    pending_decisions,
)
from core.judges.severity import ThresholdSource
from core.readmodels import (
    NO_EVENTS_DETAIL,
    ReadModels,
    cursor_for,
    differing,
    fingerprint,
    quarantine,
    rebuild,
    replay,
    require_enabled,
    staleness,
    verify,
)
from core.readmodels import readmodel_ledger as rm
from core.readmodels.errors import ReplayMismatch
from core.readmodels.provider import PROTOCOL_METHODS, UI_UNKNOWN
from core.readmodels.readmodel_ledger import events_from, provider_for
from core.security import security_ledger as sec
from core.security.contracts import CooldownReason, ModelEndpoint
from core.security.errors import PoolExhausted
from core.sentinel import (
    FindingKind,
    JobReading,
    RateReading,
    RequestAction,
    SlotReading,
    StorageReading,
    SweepInput,
    UnknownStateReading,
    refuse_to_act,
    set_baseline,
    sweep_and_report,
)
from core.sentinel.errors import SentinelWouldAct
from core.sentinel.sentinel_ledger import findings_for, sweep_and_record
from core.strategy import MultiplierRead, assess_bucket
from core.strategy.strategy_ledger import record_score, scores_for
from core.submission import (
    INVALIDATING_FIELDS,
    Approval,
    ApprovalInvalidated,
    MissingEvidence,
    bind_approval,
    build_board,
    build_tag_checklist,
    check_item,
    complete_checklist,
    revalidate,
    validate_approval,
)
from core.submission.submission_ledger import (
    binding_now,
    open_checklist,
    record_approval,
    record_checklist_completion,
)
from core.sweep import (
    CANDIDATES_PER_VERSION,
    CAP_CITATION,
    ROUNDS_WITHOUT_REAUTH,
    VARIANTS_PER_ROUND,
    ReauthorisationRequired,
    enumerate_sweep,
)
from core.sweep.sweep_ledger import counts_for, round_history, sweep as sweep_round
from storage.trial_record_storage import _MIGRATIONS, TrialRecord, TrialRecordStorage
from tests.fixtures.b8_events import ALPHA_ID, DAY_ID, clean_stream, gapped_stream
from tests.fixtures.b8_ladder import (
    BASE_DELAY,
    BASE_REGION,
    BASE_UNIVERSE,
    WEIGHT_BAND_CASES,
    evidence_for,
    failing_metrics,
    passing_metrics,
    report_for,
    subuniverse_for,
)
from tests.fixtures.b8_packets import (
    all_missing_packet,
    complete_packet,
    local_only_packet,
    partial_packet,
    warning_packet,
)
from tests.fixtures.b8_providers import delegates

#: One timestamp per role, all fixed. §23.2 forbids a clock inside a transaction and §5.7 needs a
#: rebuild to reproduce a hash, so every `*_at` in this file is passed in. A `now()` anywhere here
#: would make the determinism family flaky in a way that looked like a real determinism bug.
DECIDED_AT = "2026-08-31T12:00:00+00:00"
ACTED_AT = "2026-08-31T12:00:05+00:00"
LATER = "2026-08-31T13:00:00+00:00"
CANDIDATE = "cand-integration-001"
VERSION = "hv-integration-001"
HUMAN = "ritesh"

#: The rationale a §9.6 checklist needs. `RATIONALE_MIN_CHARS` is the floor, and a string built to
#: clear it by one character would make the test fail for the wrong reason if the floor moved.
RATIONALE = (
    "Preregistered mean-reversion on illiquid US names; the sub-universe agreement and the "
    "8-10% weight note are both on the board, and the OS battery pre-checks are recorded."
)


@pytest.fixture()
def store(tmp_path) -> B8Store:
    """A real SQLite file, not `:memory:`.

    §33 says "real SQLite in `tmp_path`" and the difference is load-bearing twice: SEC-07 scans the
    database *file* as bytes, and the two-process determinism tests need a path a second interpreter
    can open. An in-memory store would quietly turn both into no-ops.
    """
    made = B8Store(tmp_path / "b8.sqlite3")
    yield made
    made.close()


def says(verdict: SeatVerdict, *, model_link: str | None = None, reason: str = "as recorded"):
    """A seat worker answering with one verdict. The council's only input is opinions."""

    def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        return SeatOpinion(verdict=verdict, reason=reason, model_link=model_link)

    return worker


def dies(exc: type[Exception] = RuntimeError, message: str = "provider unavailable"):
    """A seat worker that raises. `run_council` turns this into a `FAILED` outcome, not a crash.

    Used for the outage family. Raising is the honest simulation of a gateway that is down: the
    council must record a seat that could not answer, and `FAILED` with no verdict is that record.
    """

    def worker(packet, packet_hash):  # noqa: ANN001 - the SeatWorker signature
        raise exc(message)

    return worker


def plan(**overrides) -> CouncilPlan:
    """All nine seats supporting, then whatever the caller changes.

    Supporting everywhere is the only default from which one changed seat reaches one §5.2 row.
    """
    workers = {seat.name: says(SeatVerdict.SUPPORT) for seat in SEATS}
    disabled = overrides.pop("disabled", {})
    timeout = overrides.pop("timeout_seconds", 5.0)
    workers.update(overrides)
    return CouncilPlan(workers=workers, disabled=disabled, timeout_seconds=timeout)


def council_for(packet, **overrides):
    """One council over a real `EvidencePacket`, with a clock that never advances.

    The packet is B7's frozen artefact rather than a stand-in, because the seam this file tests is
    precisely that `EvidencePacket.packet_hash` is what the council binds each seat to.
    """
    return run_council(
        overrides.pop("candidate_id", CANDIDATE),
        packet,
        packet.packet_hash,
        plan(**overrides),
        monotonic=lambda: 0.0,
        hypothesis_version_id=overrides.pop("hypothesis_version_id", VERSION),
    )


def full_evidence(step: int | None = None, **overrides):
    """Evidence that reaches G4 — the ladder fixture plus the four figures G2 and G3 need.

    `evidence_for` carries what the *ladder* needs. G2 wants a deflated Sharpe and a PBO figure and
    G3 wants cross-region consistency, fleet correlation and crowding; those are B6's and B7's
    measurements, not B1's thresholds, so they are supplied here rather than baked into a fixture
    whose subject is the ladder.
    """
    fields: dict[str, Any] = {
        "deflated_sharpe": 1.9,
        "probability_of_backtest_overfitting": 0.10,
        "cross_region_consistent": True,
        "fleet_correlation": 0.20,
        "crowding": 0.10,
    }
    fields.update(overrides)
    return evidence_for(step, candidate_id=CANDIDATE, **fields)


def chain_for(step: int | None = None, *, trials: int = 4, **overrides):
    """The gate chain over :func:`full_evidence`, at enough trials for G2 to be defined."""
    return evaluate_gates(CANDIDATE, full_evidence(step, **overrides), trials)


def prereg(grid: dict[str, Any], *, version_id: str = VERSION) -> dict[str, Any]:
    """A frozen preregistration, in the mapping shape the store hands back."""
    return {
        "hypothesis_version_id": version_id,
        "state": "FROZEN",
        "fields": {
            "simulation_config": {
                "type": "REGULAR",
                "instrumentType": "EQUITY",
                "region": BASE_REGION,
                "universe": "TOP3000",
                "delay": 1,
                "language": "FASTEXPR",
                "expression": "rank(close)",
                "neutralization": "INDUSTRY",
                "decay": 5,
                "truncation": 0.08,
                "pasteurization": "ON",
                "nanHandling": "OFF",
                "visualization": False,
            },
            "sweep_grid": grid,
        },
    }


#: The one gateway these tests select keys from. §23.4's pool is per `(gateway, model)`, so a test
#: about exhaustion has to name both or it is a test about one row of a wider pool.
CLAUDE = ModelEndpoint(gateway="claude", model="opus")

#: Timestamps for the Sentinel family. Its watches compare an observation against `now`, so a
#: reading's age is the difference between two constants here rather than the age of the test run.
SWEPT_AT = "2026-08-31T12:04:00+00:00"
AN_HOUR_EARLIER = "2026-08-31T11:00:00+00:00"
DAYS_EARLIER = "2026-08-28T00:00:00+00:00"
SENTINEL_WINDOW = 300


def sentinel_readings(**overrides: Any) -> SweepInput:
    """One reading set covering the three problems I-20 names, plus two healthy rows.

    The healthy rows are the half that makes the finding count meaningful: three findings out of
    three problems and two clean readings is a sweep that discriminated, and three findings out of
    five problems would be the same number for the wrong reason.
    """
    fields: dict[str, Any] = {
        "now": SWEPT_AT,
        "window_seconds": SENTINEL_WINDOW,
        "jobs": (
            JobReading(
                job_id="job-stuck", state="LEASED",
                progress_at=AN_HOUR_EARLIER, heartbeat_at=AN_HOUR_EARLIER,
                lease_expires_at="2026-08-31T13:00:00+00:00", checkpoint_step=3,
            ),
            JobReading(job_id="job-live", state="RUNNING", progress_at="2026-08-31T12:03:00+00:00"),
        ),
        "slots": (
            SlotReading(
                slot_id="slot-leaked", status="RESERVED", reservation_key="key-1",
                reservation_live=False, held_since=AN_HOUR_EARLIER,
            ),
            SlotReading(slot_id="slot-busy", status="running", reservation_live=True),
        ),
        "unknown_states": (
            UnknownStateReading(
                idempotency_key="idem-aged", opened_at=DAYS_EARLIER, reason_code="TIMEOUT",
            ),
        ),
        "storage": (StorageReading(target="b8.db", measured=8_000_000.0, unit="bytes"),),
        "baselines": (
            set_baseline("b8.db", SENTINEL_WINDOW, measured=8_000_000.0, unit="bytes", now=SWEPT_AT),
        ),
    }
    fields.update(overrides)
    return SweepInput(**fields)


def turn_for(question: str, *, ordinal: int = 1) -> AgentTurn:
    """One assistant turn. `session_id` is fixed so `store.tool_calls` reads one session's audit."""
    return AgentTurn(
        session_id="session-integration",
        ordinal=ordinal,
        question=question,
        requested_at=DECIDED_AT,
    )


def register_key(
    store: B8Store,
    fingerprint_six: str,
    *,
    endpoint: ModelEndpoint = CLAUDE,
    **overrides: Any,
) -> str:
    """One key in the pool, by fingerprint only.

    Six hex characters, never a credential: §7.3's `sec_key_usage` holds `fp6` and nothing else, and
    a test that put a key-shaped string here would be asserting I7 against a violation of it.

    `endpoint` defaults to :data:`CLAUDE` because most tests need one gateway. I-29 needs two, since
    "every gateway is exhausted" is not the same claim as "one gateway is exhausted twice".
    """
    fields: dict[str, Any] = {
        "in_flight": 0, "concurrency": 4, "rpm_used": 0, "rpm_limit": 60, "health": "HEALTHY",
    }
    fields.update(overrides)
    store.observe_key(
        gateway=endpoint.gateway, model=endpoint.model, fingerprint=fingerprint_six,
        updated_at=DECIDED_AT, rpm_limit_source=ThresholdSource.MEASURED, **fields,
    )
    return fingerprint_six


def test_i01_the_clean_path_runs_end_to_end_through_one_database(store: B8Store) -> None:
    """I-01: council → gates → judge → board → approval, one candidate, real transactions.

    The assertions that matter are the joins, not the verdicts. `record_council` must store the same
    `result_hash` the pure orchestrator computed; `record_chain` must store five gate rows because
    §5.3 keeps the masked gates rather than dropping them; the judgement must cite the council row it
    read; and the approval must bind to the *packet hash the council saw*, which is the one field
    that makes "approved on this evidence" a checkable statement rather than a timestamp.
    """
    packet = complete_packet()
    result = council_for(packet)
    assert result.state is CouncilState.ASSEMBLED
    assert result.quorum is QuorumVerdict.ADVISORY_CLEAR
    receipt = record_council(store, result, created_at=DECIDED_AT)
    assert stored_council(store, receipt.result_id)["council"]["result_hash"] == result.result_hash
    assert len(store.seat_outcomes(receipt.result_id)) == len(SEATS)

    chain = chain_for()
    assert chain.blocked_at is None
    chain_receipt = record_chain(
        store, chain,
        preregistration_id="prereg-fixture-001",
        packet_hash=packet.packet_hash,
        decided_at=DECIDED_AT,
    )
    assert len(store.gate_evals(CANDIDATE)) == 5
    assert chain_receipt.ladder is not None
    assert store.ladder_steps(chain_receipt.ladder.report_id)

    judgement = judge_trial(result, chain)
    decision = trial_decision(judgement)
    decided = decide(store, decision, decided_at=DECIDED_AT)
    assert decided.state == "DECIDED"
    acted = act(store, decided.journal_id, action_taken=decision.decision, acted_at=ACTED_AT)
    assert acted.state == "ACTED"

    board = build_board(
        CANDIDATE, chain.ladder,
        available_record_sets=[ref.name for ref in packet.record_sets],
    )
    assert board.ladder is chain.ladder
    approval = bind_approval(
        HUMAN, CANDIDATE,
        expression_hash="sha256:" + "e1" * 32,
        configuration_hash="sha256:" + "c1" * 32,
        rule_version="B1-2026.08",
        evidence_packet_hash=packet.packet_hash,
        approved_at=LATER,
    )
    record_approval(store, approval, recorded_at=LATER)
    stored = store.approvals(CANDIDATE)
    assert len(stored) == 1
    assert strip_prefix(stored[0]["evidence_packet_hash"]) == packet.packet_hash
    assert packet.packet_hash == result.packet_hash
    assert stored[0]["user_identity"] == HUMAN


def test_i02_two_processes_agree_on_the_result_hash_and_the_ladder(store: B8Store) -> None:
    """I-02: the same candidate in two OS processes, identical `result_hash` and `LadderReport`.

    A second interpreter, not a second call. `PYTHONHASHSEED` differs between processes by default,
    so an implementation that let a `set` iteration order or a `dict` ordering leak into hash material
    passes in-process and fails here — which is the only place it can be caught (A-11: a monkeypatched
    `sha256` survives one process and cannot survive two).
    """
    packet = complete_packet()
    mine = {
        "council": council_for(packet).result_hash,
        "ladder": ladder_report_hash(report_for(None)),
        "gates": gate_input_hash(full_evidence(), MINIMUM_TRIALS_FOR_DEFLATION),
        "packet": packet.packet_hash,
    }
    program = (
        "import json;"
        "from tests.test_b8_integration import council_for, full_evidence;"
        "from tests.fixtures.b8_ladder import report_for;"
        "from tests.fixtures.b8_packets import complete_packet;"
        "from core.council import council_result_hash;"
        "from core.gates import gate_input_hash;"
        "from core.gates.gate_ledger import ladder_report_hash;"
        "p = complete_packet();"
        "print(json.dumps({'council': council_for(p).result_hash,"
        " 'ladder': ladder_report_hash(report_for(None)),"
        " 'gates': gate_input_hash(full_evidence(), 2), 'packet': p.packet_hash}))"
    )
    finished = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, check=True,
    )
    assert json.loads(finished.stdout.strip().splitlines()[-1]) == mine


def test_i03_every_provider_down_leaves_the_binding_layer_intact(store: B8Store) -> None:
    """I-03 and §30.2: all model seats fail; the deterministic seats still answer.

    The four binding seats are the deterministic ones, so a total provider outage cannot touch them —
    that separation *is* I1, expressed as an availability property rather than a policy. The quorum
    reads `INCOMPLETE_EVIDENCE`, which is the third state and not a rejection, and the candidate is
    still fully evaluable: the gate chain never asked a model anything.
    """
    packet = complete_packet()
    down = {seat.name: dies() for seat in SEATS if not seat.deterministic}
    result = council_for(packet, **down)
    assert result.quorum is QuorumVerdict.INCOMPLETE_EVIDENCE
    failed = {out.seat_name for out in result.outcomes if out.status is SeatStatus.FAILED}
    assert failed == set(down)
    binding = [out for out in result.outcomes if out.binding]
    assert binding and all(out.status is SeatStatus.COMPLETED for out in binding)
    assert all(out.model_link is None for out in binding)

    record_council(store, result, created_at=DECIDED_AT)
    chain = chain_for()
    assert chain.blocked_at is None
    judgement = judge_trial(result, chain)
    assert judgement.quorum == QuorumVerdict.INCOMPLETE_EVIDENCE.value
    assert judgement.verdict.name in {"KEEP", "UNRESOLVED"}


def test_i05_an_all_missing_packet_evaluates_to_gaps_not_to_failures(store: B8Store) -> None:
    """I-05: nineteen `MISSING` sets — the council still runs, the dependent gates are gaps.

    E-21's packet, through the whole chain. The claim being tested is that absence propagates as
    absence: G1 has no Sharpe so it is `NOT_EVALUATED`, and the board *enumerates what is missing*
    rather than showing an empty screen. A chain that reported `FAIL` here would be asserting a
    research finding about an alpha nobody measured.
    """
    packet = all_missing_packet()
    result = council_for(packet)
    assert result.state is CouncilState.ASSEMBLED
    record_council(store, result, created_at=DECIDED_AT)

    blank = replace(
        full_evidence(),
        metrics=replace(passing_metrics(), sharpe=None, fitness=None),
        available_record_sets=(),
        deflated_sharpe=None,
        probability_of_backtest_overfitting=None,
        coverage_unknown=True,
    )
    chain = evaluate_gates(CANDIDATE, blank, 1)
    assert chain.blocked_at is None
    verdicts = {found.gate: found.verdict for found in chain.evaluations}
    assert is_not_evaluated(verdicts[GateName.G1])
    assert is_not_evaluated(verdicts[GateName.G2])

    record_chain(
        store, chain, preregistration_id="prereg-fixture-001",
        packet_hash=packet.packet_hash, decided_at=DECIDED_AT,
    )
    packet_gaps = tuple(
        MissingEvidence(
            what=name,
            why="the evidence packet records this item as missing",
            blocks=("evidence completeness",),
        )
        for name in packet.missing_evidence
    )
    board = build_board(CANDIDATE, chain.ladder, available_record_sets=(), missing=packet_gaps)
    assert board.missing, "an empty board is not an answer about a packet with no evidence"
    named = {found.what for found in board.missing}
    assert any("daily-pnl" in str(found) for found in named)


def test_i06_a_warning_bearing_packet_keeps_the_alpha_and_keeps_the_text(store: B8Store) -> None:
    """I-06 and §32 case 113: a `WARNING` is a success with a reservation, and the text survives.

    Two different surfaces, one fact. The platform's complaint lives in the packet's `facts` — inside
    the hash, so it cannot be edited after the council saw it — and the same string has to be readable
    by the Prosecutor's input and by the board. A `WARNING` collapsed to `FAIL` loses an alpha; a
    `WARNING` collapsed to `COMPLETE` loses the only durable record of why a human should look.
    """
    packet = warning_packet()
    message = packet.facts["platform_message"]
    assert "LOW_COVERAGE" in message
    result = council_for(packet, prosecutor=says(SeatVerdict.CONCERN, reason=message))
    assert result.quorum in {QuorumVerdict.ADVISORY_CLEAR, QuorumVerdict.DISAGREEMENT}
    receipt = record_council(store, result, created_at=DECIDED_AT)
    reasons = [str(row["reason"]) for row in store.seat_outcomes(receipt.result_id)]
    assert any("LOW_COVERAGE" in found for found in reasons)

    chain = chain_for(warnings=(message,))
    assert chain.blocked_at is None, "a reservation is not a rejection"
    board = build_board(
        CANDIDATE, chain.ladder,
        available_record_sets=[ref.name for ref in packet.record_sets],
    )
    assert board.ladder is not None and board.ladder.first_failure is None


# =============================================================================
# Gates and the difference between "don't know" and "no" (I-04, I-07, I-08, P-1, P-2, P-4)
# =============================================================================

def test_i04_and_p02_one_trial_is_a_gap_and_enough_trials_is_a_verdict(store: B8Store) -> None:
    """I-04 and P-2 together, because the two are one seam read twice.

    A deflated Sharpe needs a trial count to deflate against, so at one trial G2 is
    `INSUFFICIENT_TRIALS` — a `NotEvaluated`, not a `FAIL`. That distinction is the whole test: a
    `FAIL` ends the candidate, and what actually happened is that nobody has measured enough yet.
    So `blocked_at` stays `None`, a sweep is authorised, and the same evidence at
    `MINIMUM_TRIALS_FOR_DEFLATION` produces a real verdict.

    The round trip is the third assertion. A `NOT_EVALUATED` that came back out of SQLite as `0`
    would read as a failing measurement, and the stored row is where that would happen.
    """
    thin = evaluate_gates(CANDIDATE, full_evidence(), 1)
    thin_g2 = next(found for found in thin.evaluations if found.gate is GateName.G2)
    assert is_not_evaluated(thin_g2.verdict)
    assert thin_g2.verdict.reason == INSUFFICIENT_TRIALS
    assert thin_g2.verdict.prerequisite == f"trial_count>={MINIMUM_TRIALS_FOR_DEFLATION} (saw 1)"
    assert thin.blocked_at is None, "a gap is not a block; nothing has failed yet"

    # G1 says the word: the answer to one trial is more trials, not a verdict.
    thin_g1 = next(found for found in thin.evaluations if found.gate is GateName.G1)
    assert thin_g1.verdict is GateVerdict.SWEEP

    record_chain(
        store, thin, preregistration_id="prereg-fixture-001",
        packet_hash=complete_packet().packet_hash, decided_at=DECIDED_AT,
    )
    stored = next(row for row in store.gate_evals(CANDIDATE) if row["gate"] == GateName.G2.value)
    assert stored["verdict"] == "NOT_EVALUATED"
    assert stored["trial_count"] == 1

    # The gap authorises measurement rather than ending the candidate.
    variants = enumerate_sweep("decay", prereg({"decay": [5, 20, 60]}))
    receipt = sweep_round(store, variants, authorised_at=ACTED_AT)
    assert receipt.written
    assert counts_for(store, VERSION).candidates_used == 3

    # Half B: the same evidence, enough trials, and now G2 answers.
    enough = evaluate_gates(CANDIDATE, full_evidence(), MINIMUM_TRIALS_FOR_DEFLATION)
    enough_g2 = next(found for found in enough.evaluations if found.gate is GateName.G2)
    assert not is_not_evaluated(enough_g2.verdict)
    assert enough_g2.verdict is GateVerdict.PASS
    assert enough_g2.input_hash != thin_g2.input_hash, "the trial count is inside the input hash"


def test_p01_thin_evidence_and_a_refutation_do_not_share_a_path(store: B8Store) -> None:
    """P-1: "don't know" routes to more measurement and "no" routes to a rejection.

    Asserted on the *same gate* so the comparison is real. G4 is the ladder gate: with no Sharpe at
    all it is `NOT_EVALUATED` ("the ladder cleared no grade it could measure"), and with a measured
    Sharpe below B1's 0.75 grade it is `FAIL` naming the step. An implementation that treated a
    missing metric as a failing one produces `FAIL` twice here, and neither half alone catches it —
    which is why §33.1 asks for the pair.

    The consequence is asserted as well as the verdict: `blocked_at` is `None` for the gap and names
    G4 for the refutation, and the two land as different rows in one database.
    """
    unmeasured = replace(full_evidence(), metrics=replace(passing_metrics(), sharpe=None))
    gap = evaluate_gates("cand-gap", replace(unmeasured, candidate_id="cand-gap"), 2)
    gap_g4 = next(found for found in gap.evaluations if found.gate is GateName.G4)
    assert is_not_evaluated(gap_g4.verdict)
    assert gap.blocked_at is None
    assert gap.ladder is not None and gap.ladder.first_failure is None

    refuted = replace(full_evidence(), metrics=replace(passing_metrics(), sharpe=0.05))
    clear = evaluate_gates("cand-clear", replace(refuted, candidate_id="cand-clear"), 2)
    clear_g4 = next(found for found in clear.evaluations if found.gate is GateName.G4)
    assert clear_g4.verdict is GateVerdict.FAIL
    assert clear.blocked_at is GateName.G4
    assert clear.ladder is not None and clear.ladder.first_failure == 3

    for chain in (gap, clear):
        record_chain(
            store, chain, preregistration_id="prereg-fixture-001",
            packet_hash=complete_packet().packet_hash, decided_at=DECIDED_AT,
        )
    verdicts = {
        candidate: next(
            row["verdict"] for row in store.gate_evals(candidate)
            if row["gate"] == GateName.G4.value
        )
        for candidate in ("cand-gap", "cand-clear")
    }
    assert verdicts == {"cand-gap": "NOT_EVALUATED", "cand-clear": "FAIL"}


@pytest.mark.parametrize(("name", "observed", "expected"), WEIGHT_BAND_CASES)
def test_i07_the_weight_band_survives_metric_to_ladder_to_board_to_dto(
    store: B8Store, name: str, observed: float, expected: str
) -> None:
    """I-04's sibling I-07: one weight, four surfaces, and `WARN_OS` never becoming `PASS`.

    §30.4's must-not column. The band is computed once by `band_for`, carried by the ladder report,
    turned into a sentence by the board, and re-derived by the DTO — and the DTO is the interesting
    one, because `SubmissionBoardDTO.__post_init__` *refuses* a verdict that does not match its
    observation. A UI that wanted to show `PASS` over an 8–10% weight cannot construct the object.

    The boundary cases come from the fixture rather than from literals here: 0.08 is `WARN_OS` and
    0.10 is `FAIL_IS`, and a `>` in place of a `>=` moves both.
    """
    metrics = passing_metrics(max_weight=observed)
    assert band_for(observed) is WeightVerdict(expected)
    assert weight_verdict(observed) is WeightVerdict(expected)

    report = evaluate_ladder(
        metrics, BASE_REGION, BASE_DELAY, candidate_id=CANDIDATE, universe=BASE_UNIVERSE,
    )
    assert report.weight_band is WeightVerdict(expected)

    board = build_board(CANDIDATE, report, available_record_sets=())
    assert board.weight_band is WeightVerdict(expected)
    sentences = " | ".join(board.reasons)
    if expected == "WARN_OS":
        assert "passes the submission gate" in sentences
        assert "fails the mandatory OS Weight test" in sentences
        assert "pre-check, not a result" in sentences, "§3.1: only the platform reports an OS test"

    dto = SubmissionBoardDTO(candidate_id=CANDIDATE, weight_observed=observed)
    assert dto.weight_verdict is WeightVerdict(expected)
    with pytest.raises(ValueError):
        SubmissionBoardDTO(
            candidate_id=CANDIDATE, weight_observed=observed,
            weight_verdict=WeightVerdict.FAIL_IS if expected != "FAIL_IS" else WeightVerdict.PASS,
        )


def test_i08_the_sub_universe_conflict_keeps_both_values_everywhere_it_appears(
    store: B8Store,
) -> None:
    """I-08: two documented formulae disagree, and nothing along the path picks a winner.

    §4.3's conflict is a fact about the rule book, not a defect in the alpha, so the honest handling
    is to carry both numbers and say they disagree. `documented_conflict` stays `True` and neither
    `form_a_value` nor `form_b_value` is dropped.

    **What this test does not assert.** No live surface computes both values today: `evaluate_gates`
    calls `compute_subuniverse` without `universe_is_largest`, so step 8 arrives `NOT_EVALUATED`
    unless a caller supplies the result — which is what happens here — and the gate ledger stores the
    step's observed value without the two formulae. On the UI side the real provider leaves
    `subuniverse_formulas` **empty** rather than inventing them, and only the fixture board carries
    both forms plus the CONFLICT warning. Both halves are asserted below as they actually are; the
    missing piece is a surface that measures `universe_is_largest`, and that is a backend gap for a
    human, not something a test can close.
    """
    metrics = passing_metrics()
    result = subuniverse_for(metrics)
    assert result.agreement is SubUniverseAgreement.CONFLICT
    assert result.documented_conflict is True
    assert result.form_a_value is not None and result.form_b_value is not None
    assert result.form_a_value != result.form_b_value
    assert result.ratio_source, "a fixed ratio without its source is an unattributable number"

    report = evaluate_ladder(
        metrics, BASE_REGION, BASE_DELAY, candidate_id=CANDIDATE,
        universe=BASE_UNIVERSE, subuniverse=result,
    )
    step = report.step(8)
    assert step.verdict is not None and step.observed is not None

    chain = replace(chain_for(), ladder=report, subuniverse=result)
    receipt = record_chain(
        store, chain, preregistration_id="prereg-fixture-001",
        packet_hash=complete_packet().packet_hash, decided_at=DECIDED_AT,
    )
    assert receipt.ladder is not None
    rows = {row["step_index"]: row for row in store.ladder_steps(receipt.ladder.report_id)}
    assert rows[8]["observed"] == step.observed

    # And the two UI readings: the fixture says both forms and warns; the real one says nothing.
    from gui.alphaforge_ui.fixtures import FixtureReadModelProvider

    fixture_board = FixtureReadModelProvider().submission_board()
    assert set(("form_a", "form_b")) <= set(fixture_board.subuniverse_formulas)
    assert "CONFLICT" in str(fixture_board.subuniverse_formulas.get("warning", ""))
    real_board = provider_for(store, delegates=delegates(), updated_at=DECIDED_AT).submission_board(
        CANDIDATE
    )
    assert real_board.subuniverse_formulas == {}, (
        "an unmeasured pair of formulae is empty, never a plausible-looking one (§11.2)"
    )


def test_p04_an_unavailable_multiplier_is_unscored_and_a_read_one_scores(store: B8Store) -> None:
    """P-4: a bucket whose `pyramidMultiplier` could not be read has no score, not a score of 1.0.

    F-20. Half A reads `None` from the platform and the score is `None` all the way into the row —
    `combined_multiplier` and `score` are both SQL `NULL`, so a later `AVG()` cannot silently count
    a guess. Half B reads a real multiplier and produces a real number, which is what makes half A a
    statement about the missing read rather than about a broken scorer.
    """
    read_at = DECIDED_AT
    absent = assess_bucket(
        ["fnd6_absent"], BASE_REGION, 1, candidate_id="cand-unscored",
        reads=(MultiplierRead(field_id="fnd6_absent", multiplier=None, read_at=read_at,
                              category="Fundamental"),),
        already_submitted=1, dataset_category="Fundamental",
    )
    assert absent.terms.pyramid_multiplier is None
    assert absent.score is None
    assert any("unscored rather than scored at 1.0" in found for found in absent.reasons)

    scored = assess_bucket(
        ["fnd6_read"], BASE_REGION, 1, candidate_id="cand-scored",
        reads=(MultiplierRead(field_id="fnd6_read", multiplier=1.5, read_at=read_at,
                              category="Fundamental"),),
        already_submitted=1, dataset_category="Fundamental",
    )
    assert scored.score is not None and scored.score > 0

    for score in (absent, scored):
        assert record_score(store, score, computed_at=read_at).written
    stored = {
        candidate: scores_for(store, candidate)[0]
        for candidate in ("cand-unscored", "cand-scored")
    }
    assert stored["cand-unscored"]["score"] is None
    assert stored["cand-unscored"]["combined_multiplier"] is None
    assert stored["cand-scored"]["score"] == pytest.approx(scored.score)
    assert stored["cand-scored"]["combined_multiplier"] == pytest.approx(1.5)


# =============================================================================
# The sweep ladder, and the two layers that enforce §5.8's caps (I-09, I-10)
# =============================================================================

def _grid(values: list[int], *, version_id: str = VERSION) -> Any:
    """One round's worth of variants, enumerated from a frozen preregistration.

    Distinct values per round, because a variant hash is derived from the configuration and two
    rounds sweeping the same twelve decays would collide on the second insert. A test that reused a
    grid would be asserting a uniqueness constraint while believing it was asserting a cap.
    """
    return enumerate_sweep("decay", prereg({"decay": values}, version_id=version_id))


def test_i09_three_rounds_then_a_refusal_and_the_reauthorisation_is_recorded(
    store: B8Store,
) -> None:
    """I-09: round 1 → 2 → 3 → refused at 4, and the caps hold when the ledger is bypassed.

    Four variants a round, not twelve, so the *rounds* cap is the one that fires. Three rounds of
    twelve is already `CANDIDATES_PER_VERSION`, and a fourth round would then be refused for
    exhausting the version's candidates — a true refusal at the wrong gate, which would leave
    §5.8's re-authorisation rung untested while the test went green.

    The refusal is not a failure state: `sweep_round(..., reauthorisation=True)` is accepted
    immediately afterwards, and the accepted round carries the flag in the ledger. That is the whole
    of §5.8's design — the cap stops an unattended process, and a human's re-authorisation is what
    clears it, recorded as such rather than as an ordinary round.
    """
    for ordinal, values in enumerate(([5, 10, 15, 20], [25, 30, 35, 40], [45, 50, 55, 60]), 1):
        variants = _grid(values)
        assert variants.count == 4
        receipt = sweep_round(store, variants, authorised_at=ACTED_AT)
        assert receipt.written
        assert receipt.round_ordinal == ordinal
        assert counts_for(store, VERSION).rounds_since_authorisation == ordinal

    fourth = _grid([65, 70, 75, 80])
    with pytest.raises(ReauthorisationRequired) as refused:
        sweep_round(store, fourth, authorised_at=ACTED_AT)
    assert refused.value.reason_code == "REAUTHORISATION_REQUIRED"
    assert refused.value.details["rounds_since_authorisation"] == str(ROUNDS_WITHOUT_REAUTH)
    assert refused.value.details["limit"] == str(ROUNDS_WITHOUT_REAUTH)
    assert refused.value.details["citation"] == CAP_CITATION
    assert [row["round_ordinal"] for row in store.rounds(VERSION)] == [1, 2, 3], "nothing written"

    reauthorised = sweep_round(store, fourth, authorised_at=ACTED_AT, reauthorisation=True)
    assert reauthorised.round_ordinal == 4
    assert reauthorised.reauthorisation is True
    assert counts_for(store, VERSION).rounds_since_authorisation == 0
    history = round_history(store, VERSION)
    assert [row["round_ordinal"] for row in history] == [1, 2, 3, 4]
    assert [bool(row["reauthorisation"]) for row in history] == [False, False, False, True]

    # The trigger layer, on its own version so the candidate cap is not what refuses. Twelve
    # variants through the ledger, the thirteenth around it: §5.8 calls the caps prohibitions, and a
    # prohibition enforced only by the code path that can be skipped is a convention.
    other = "hv-integration-trigger"
    wide = sweep_round(store, _grid(list(range(1, 13)), version_id=other), authorised_at=ACTED_AT)
    assert store.variant_count(wide.round_id) == VARIANTS_PER_ROUND
    connection = store.connect()
    try:
        with pytest.raises(sqlite3.IntegrityError) as tripped:
            connection.execute(
                "INSERT INTO sw_sweep_variant(round_id, variant_ordinal, variant_hash,"
                " hypothesis_version_id, parameters_json, enumerated_at) VALUES(?, ?, ?, ?, ?, ?)",
                (wide.round_id, VARIANTS_PER_ROUND + 1, "sha256:" + "f0" * 32, other, "{}", ACTED_AT),
            )
    finally:
        connection.close()
    assert "CAP_EXCEEDED:" in str(tripped.value)
    assert str(VARIANTS_PER_ROUND) in str(tripped.value)
    assert CAP_CITATION in str(tripped.value)
    assert store.variant_count(wide.round_id) == VARIANTS_PER_ROUND


def test_i09_a_reauthorisation_does_not_buy_past_the_version_candidate_cap(
    store: B8Store,
) -> None:
    """The other half of I-09's "caps enforced": re-authorising clears one cap, not all three.

    Three rounds of twelve exhausts `CANDIDATES_PER_VERSION`, and `reauthorisation=True` — the flag
    that legitimately clears the rounds cap — must not clear this one. If it did, §5.8's candidate
    budget would be a speed limit rather than a total, and the way to sweep forever would be to keep
    re-authorising.
    """
    for ordinal in (1, 2, 3):
        values = list(range(1 + (ordinal - 1) * 12, 1 + ordinal * 12))
        sweep_round(store, _grid(values), authorised_at=ACTED_AT, reauthorisation=ordinal > 1)
    assert counts_for(store, VERSION).candidates_used == CANDIDATES_PER_VERSION

    with pytest.raises(CapExceeded) as refused:
        sweep_round(store, _grid([99]), authorised_at=ACTED_AT, reauthorisation=True)
    assert refused.value.details["cap"] == "candidates_per_version"
    assert refused.value.details["limit"] == str(CANDIDATES_PER_VERSION)
    assert refused.value.details["used"] == str(CANDIDATES_PER_VERSION)
    assert refused.value.details["citation"] == CAP_CITATION
    assert counts_for(store, VERSION).candidates_used == CANDIDATES_PER_VERSION
    assert len(store.rounds(VERSION)) == 3, "the refused round rolled back whole"


def test_i10_a_universe_sweep_is_one_parent_twelve_variants_and_one_round(
    store: B8Store,
) -> None:
    """I-10: twelve universes off one parent configuration, in a single authorised round.

    The parent is the assertion worth making. §5.8's twelve is a limit on *variants of one thing*,
    and the way to violate the spirit while satisfying the count is twelve variants that no longer
    share a base — twelve separate hypotheses wearing one round's clothing. Every variant here
    carries the same `base_config_hash` and a different `config_hash`, which is what "one parent,
    twelve children" means as a checkable statement.
    """
    universes = [
        "TOP3000", "TOP1000", "TOP500", "TOP200", "TOPSP500", "ILLIQUID_MINVOL1M",
        "TOPDIV3000", "MINVOL1M", "TOP2000U", "TOP600", "TOP400", "TOP800",
    ]
    variants = enumerate_sweep("universe", prereg({"universe": universes}))
    assert variants.count == VARIANTS_PER_ROUND
    assert len({variant.config.config_hash for variant in variants.variants}) == VARIANTS_PER_ROUND
    assert {variant.value for variant in variants.variants} == set(universes)
    coincides = [
        variant.value
        for variant in variants.variants
        if variant.config.config_hash == variants.base_config_hash
    ]
    assert coincides == ["TOP3000"], (
        "exactly one grid point may reproduce the parent — the one naming the parent's own "
        "universe. Any other collision means two variants differ by nothing that was swept."
    )

    receipt = sweep_round(store, variants, authorised_at=ACTED_AT)
    assert receipt.written
    assert receipt.round_ordinal == 1
    assert len(store.rounds(VERSION)) == 1, "twelve variants, one round"
    stored = store.variants(receipt.round_id)
    assert len(stored) == VARIANTS_PER_ROUND
    assert [row["variant_ordinal"] for row in stored] == list(range(1, VARIANTS_PER_ROUND + 1))
    assert len({row["variant_hash"] for row in stored}) == VARIANTS_PER_ROUND
    assert counts_for(store, VERSION).candidates_used == VARIANTS_PER_ROUND
    assert json.loads(round_history(store, VERSION)[0]["dimensions_json"]) == ["universe"]
    headroom = store.sweep_headroom(VERSION)
    assert headroom["candidates_used"] == VARIANTS_PER_ROUND
    assert headroom["candidates_remaining"] == CANDIDATES_PER_VERSION - VARIANTS_PER_ROUND
    assert headroom["reauthorisation_due"] is False, "one round of twelve is not a runaway sweep"


# =============================================================================
# The council is advice, and the journal is the only record of an action (P-3, I-11, I-12, P-6)
# =============================================================================

def test_p03_an_outage_is_incomplete_evidence_and_health_is_still_only_advice(
    store: B8Store,
) -> None:
    """P-3: five providers down → `INCOMPLETE_EVIDENCE`; all nine healthy → advice, not a promotion.

    Half B is the half that matters, and it is not "the quorum reads `ADVISORY_CLEAR`". It is that
    nine seats supporting a candidate whose G4 ladder *failed* still produce `REJECT` — I1, stated
    as an outcome rather than as an absence of a veto method. The judge does not even consult the
    quorum on that path: `judgement.quorum` is `None`, because a measurement that failed is not a
    question opinion gets a vote on.
    """
    packet = complete_packet()
    models = [seat.name for seat in SEATS if not seat.binding]
    down = council_for(packet, **{name: dies() for name in models})
    assert down.state is CouncilState.ASSEMBLED
    assert down.quorum is QuorumVerdict.INCOMPLETE_EVIDENCE
    assert {found.status for found in down.outcomes if not found.binding} == {SeatStatus.FAILED}
    assert {found.verdict for found in down.outcomes if found.binding} == {SeatVerdict.SUPPORT}
    outage_receipt = record_council(store, down, created_at=DECIDED_AT)
    assert stored_council(store, outage_receipt.result_id)["council"]["quorum"] == (
        QuorumVerdict.INCOMPLETE_EVIDENCE.value
    )
    # §30.2: the candidate is still evaluable through an outage — every gate reached a verdict on
    # measurements, and `blocked_at` is `None`. What the outage costs is the *judgement*, which comes
    # back `UNRESOLVED` and names the shortfall in seats. An outage that produced `KEEP` would mean
    # the advisory layer was decorative; one that produced `REJECT` would let a dead gateway refute
    # an alpha. `UNRESOLVED` is the third answer, and it is the honest one.
    through_the_outage = judge_trial(down, chain_for())
    assert through_the_outage.verdict is TrialVerdict.UNRESOLVED
    assert through_the_outage.blocked_at is None
    assert through_the_outage.quorum == QuorumVerdict.INCOMPLETE_EVIDENCE.value
    assert any("§5.2 requires 2" in reason for reason in through_the_outage.reasons)
    assert trial_decision(through_the_outage).decision == "UNRESOLVED"

    healthy = council_for(packet)
    assert healthy.quorum is QuorumVerdict.ADVISORY_CLEAR
    assert {found.verdict for found in healthy.outcomes} == {SeatVerdict.SUPPORT}
    refuted = judge_trial(healthy, chain_for(3))
    assert refuted.verdict is TrialVerdict.REJECT
    assert refuted.severity is Severity.SEVERE
    assert refuted.blocked_at == GateName.G4.value
    assert refuted.quorum is None, "a failed measurement is not put to the council"
    assert any("may not overturn a measurement" in reason for reason in refuted.reasons)
    assert store.approvals(CANDIDATE) == [], "no council outcome creates an approval (I4)"


def test_i11_a_fatal_decision_is_journalled_then_acted_and_never_the_other_way(
    store: B8Store,
) -> None:
    """I-11: `DECIDED`, then the control plane, then `ACTED` — and no action without a row.

    The ordering assertion is made from *inside* the control plane, which is the only place it can
    be made honestly. `carry_out` calls the callable between the two transactions, so the row the
    callable reads is the state of the world at the moment the action happens: `DECIDED`, with
    `action_taken` still `NULL`. Asserting the same thing afterwards would prove only that the final
    state is `ACTED`, which a control plane called first and journalled second would also satisfy.
    """
    signal = Signal(
        kind="DETERMINISM_DRIFT",
        severity=severity_for("DETERMINISM_DRIFT"),
        detail="one candidate, two result hashes across two processes",
        target="queue-main",
    )
    assert classify_severity([signal]) is Severity.FATAL
    decision = Decision(
        target_kind="queue",
        target_id="queue-main",
        decision="PAUSE_QUEUE",
        severity=Severity.FATAL,
        inputs_hash="sha256:" + "ab" * 32,
        reasons=(signal.detail,),
        metadata={"signal": signal.kind},
    )

    observed: list[Mapping[str, Any]] = []
    paused: list[str] = []

    def control_plane(taken: Decision) -> str:
        observed.append(dict(store.journal_entry(taken.journal_id)))
        paused.append(taken.target_id)
        return "PAUSE_QUEUE"

    receipt = carry_out(store, decision, control_plane, decided_at=DECIDED_AT, acted_at=ACTED_AT)
    assert receipt.state == "ACTED"
    assert receipt.action_taken == "PAUSE_QUEUE"
    assert paused == ["queue-main"], "the control plane ran exactly once"
    assert len(observed) == 1
    assert observed[0]["state"] == "DECIDED"
    assert observed[0]["action_taken"] is None
    assert observed[0]["acted_at"] is None

    entry = store.journal_entry(decision.journal_id)
    assert entry["state"] == "ACTED"
    assert entry["decided_at"] == DECIDED_AT
    assert entry["acted_at"] == ACTED_AT
    assert entry["severity"] == Severity.FATAL.value
    assert bool(entry["action_idempotent"]) is False, "§5.7 records that a pause may not be replayed"
    assert journal_history(store, target_kind="queue", target_id="queue-main") == [dict(entry)]
    assert store.pending_actions() == []

    with pytest.raises(DecisionUnjournalled) as refused:
        act(store, "sha256:" + "cd" * 32, action_taken="PAUSE_QUEUE", acted_at=LATER)
    assert refused.value.reason_code == "DECISION_UNJOURNALLED"


def test_i12_a_crash_before_the_action_re_presents_and_replays_nothing_dangerous(
    store: B8Store,
) -> None:
    """I-12: the `DECIDED`-not-`ACTED` window, reconciled without performing a single pause.

    The crash is injected where §25 says the danger lives — between the journal write and the
    action — by a control plane that raises. That leaves exactly the row a restart finds, and it is
    a real row rather than a mock: `carry_out` had already committed it.

    Recovery then does the only safe thing. `PRESENT_TO_HUMAN` is replayed because presenting twice
    presents once; `PAUSE_QUEUE` goes to a human because this module has no proof that pausing an
    already-paused queue is free. The counter is the assertion: **zero** non-idempotent actions
    performed, which is I-12's actual claim.
    """
    dangerous = Decision(
        target_kind="queue", target_id="queue-main", decision="PAUSE_QUEUE",
        severity=Severity.FATAL, inputs_hash="sha256:" + "ab" * 32,
        reasons=("determinism drift",), metadata={},
    )

    def crashing(_: Decision) -> str:
        raise RuntimeError("the process died before the queue was told")

    with pytest.raises(RuntimeError):
        carry_out(store, dangerous, crashing, decided_at=DECIDED_AT, acted_at=ACTED_AT)
    stranded = store.journal_entry(dangerous.journal_id)
    assert stranded["state"] == "DECIDED", "the decision survived the crash"
    assert stranded["action_taken"] is None, "and the action did not happen"

    safe = trial_decision(judge_trial(council_for(complete_packet()), chain_for()))
    assert safe.decision == "KEEP"
    decide(store, safe, decided_at=DECIDED_AT)

    pending = pending_decisions(store)
    assert pending.count == 2
    assert [row["decision"] for row in pending.replayable] == ["KEEP"]
    assert [row["decision"] for row in pending.for_human] == ["PAUSE_QUEUE"]
    assert pending.needs_a_human is True
    assert is_idempotent("PRESENT_TO_HUMAN") and not is_idempotent("PAUSE_QUEUE")
    assert not (IDEMPOTENT_ACTIONS & NON_IDEMPOTENT_ACTIONS), "no action is in both sets"

    performed: list[str] = []

    def recovery_plane(action: str) -> str:
        """The only control plane recovery is allowed: one that is handed an action, not a row."""
        performed.append(action)
        return action

    for row in pending.replayable:
        action = "PRESENT_TO_HUMAN"
        assert is_idempotent(action)
        act(store, row["journal_id"], action_taken=recovery_plane(action), acted_at=LATER,
            idempotent=True)
    assert performed == ["PRESENT_TO_HUMAN"]
    assert [word for word in performed if word in NON_IDEMPOTENT_ACTIONS] == [], "I-12: zero"

    after = pending_decisions(store)
    assert [row["decision"] for row in after.rows] == ["PAUSE_QUEUE"]
    assert store.journal_entry(dangerous.journal_id)["state"] == "DECIDED"
    assert store.journal_entry(safe.journal_id)["state"] == "ACTED"


def test_p06_a_fatal_finding_pauses_through_the_control_plane_and_the_sentinel_pauses_nothing(
    store: B8Store,
) -> None:
    """P-6: the same `FATAL` reading, once through §5.7's journal and once through the Sentinel.

    Half A: a decision carried out through the control plane pauses the queue and leaves an `ACTED`
    row naming what was done. Half B: the Sentinel sweeps the *identical* readings, writes its
    findings, and pauses nothing — no journal row, no pending action, and `refuse_to_act` raising
    when something asks it to. §8's design is that detection and action are different subsystems,
    and the pair is the only way to show that the second is empty rather than merely unused here.
    """
    readings = sentinel_readings()
    sweep = sweep_and_record(store, readings, recorded_at=SWEPT_AT)
    fatal = [found for found in sweep.report.findings if found.severity is Severity.FATAL]
    assert [found.kind for found in fatal] == [FindingKind.SLOT_LEAK]
    assert findings_for(store, severity=Severity.FATAL.value), "the finding is on the record"

    # Half B: nothing was done about it. Not "nothing was done yet" — there is no path from here.
    assert store.pending_actions() == []
    assert store.journal_for(target_kind="queue", target_id="queue-main") == []
    assert store.journal_for(target_kind="slot", target_id="slot-leaked") == []
    with pytest.raises(SentinelWouldAct) as refused:
        refuse_to_act("PAUSE_QUEUE", target="queue-main", reason="a slot leaked")
    assert refused.value.reason_code == "SENTINEL_WOULD_ACT"
    assert refused.value.details["action"] == "PAUSE_QUEUE"
    assert refused.value.details["target"] == "queue-main"
    assert sweep_and_report(readings).findings, "the pure sweep reports without a store at all"

    # Half A: the same fact, routed the way §5.7 requires — a decision, then an action, then a row.
    decision = Decision(
        target_kind="queue", target_id="queue-main", decision="PAUSE_QUEUE",
        severity=Severity.FATAL, inputs_hash="sha256:" + "ba" * 32,
        reasons=(f"{fatal[0].kind} on {fatal[0].target}",), metadata={},
    )
    paused: list[str] = []
    carry_out(
        store, decision, lambda taken: (paused.append(taken.target_id), "PAUSE_QUEUE")[1],
        decided_at=DECIDED_AT, acted_at=ACTED_AT,
    )
    assert paused == ["queue-main"]
    journal = store.journal_for(target_kind="queue", target_id="queue-main")
    assert [(row["state"], row["action_taken"]) for row in journal] == [("ACTED", "PAUSE_QUEUE")]
    assert len(findings_for(store, severity=Severity.FATAL.value)) == 1, "one reading, one finding"


# =============================================================================
# §23.1's transaction boundaries, under a crash and under a race (I-13…I-16)
# =============================================================================

def test_i13_a_crash_inside_the_council_write_leaves_no_row_at_all(store: B8Store) -> None:
    """I-13: dispatch happened, the write did not, and the database shows nothing partial.

    The crash is injected where §23.1's boundary 1 actually is — *inside* the transaction, between
    the result row and the nine seats — by handing the store a seat list with one name duplicated.
    That is a real integrity failure on a real connection, not a patched method: the result row
    inserts, the fifth seat violates `UNIQUE(result_id, seat_name)`, and the rollback has to take
    the result row with it. A council row with four seats would satisfy every read in this package
    and be a quorum computed from half a deliberation.

    Then the honest re-run: the same nine outcomes recorded cleanly produce one row and nine seats,
    and a *second* clean write returns `written=False` rather than a tenth seat. §22 calls the
    council non-idempotent at the deliberation level and idempotent at the write level, and this is
    the only test in the file that exercises both halves of that sentence at once.
    """
    result = council_for(complete_packet())
    row = council_row(result, created_at=DECIDED_AT)
    seats = [dict(seat) for seat in row["seats"]]
    seats[4]["seat_name"] = seats[3]["seat_name"]

    with pytest.raises(StoreRefused) as refused:
        store.record_council(**{**row, "seats": seats})
    assert refused.value.reason_code == "CONSTRAINT_REFUSED"
    assert refused.value.details["seat"] == seats[3]["seat_name"]
    assert store.councils_for(result.candidate_id) == [], "no CouncilResult row at all"
    assert store.seat_outcomes(result.result_id) == []
    assert store.events(aggregate_id=result.candidate_id) == [], "and no event announcing one"

    # A short council is refused before the transaction opens, which is the same claim made where
    # it costs nothing: the tenth missing seat is not left to a foreign key.
    with pytest.raises(StoreRefused) as short:
        store.record_council(**{**row, "seats": seats[:8]})
    assert short.value.reason_code == "COUNCIL_INCOMPLETE"
    assert short.value.details["seats"] == "8"

    receipt = record_council(store, result, created_at=DECIDED_AT)
    assert receipt.written
    assert len(store.councils_for(result.candidate_id)) == 1
    assert len(store.seat_outcomes(receipt.result_id)) == len(SEATS)
    assert stored_council(store, receipt.result_id)["council"]["result_hash"] == result.result_hash
    replayed = record_council(store, result, created_at=LATER)
    assert replayed.written is False, "a retried commit is one council, not two"
    assert len(store.councils_for(result.candidate_id)) == 1


def test_i14_an_orphaned_ladder_report_cannot_be_produced_and_is_never_backfilled(
    store: B8Store,
) -> None:
    """I-14: the ledger cannot make a report without its steps; an injected one is not repaired.

    Two halves, and the second is the one with a caveat.

    *Producible?* No. `record_chain` writes the report and nine steps in one transaction, and
    `record_ladder` refuses eight steps before opening one — §5.4's ladder has nine rungs, and a
    report with eight is not a shorter ladder but one whose missing rung nobody notices because the
    eight present all passed.

    *Detected at startup?* **Not asserted, because nothing in this package owns that check.**
    §23.1 makes the state unreachable, so no startup consistency sweep for `gt_ladder_report` was
    built; `readmodel_ledger.startup` verifies read-model replay and knows nothing about ladders.
    What this test asserts is the part that is true today: an injected orphan is *visible* — the
    report reads back while its step set is empty — and reading it does not invent the nine steps
    from the report's own fields. The alerting half is an open item for a human (§36), not a defect
    this test can close by asserting something adjacent.
    """
    chain = chain_for()
    receipt = record_chain(
        store, chain, preregistration_id="prereg-fixture-001",
        packet_hash=complete_packet().packet_hash, decided_at=DECIDED_AT,
    )
    assert receipt.ladder is not None
    assert len(store.ladder_steps(receipt.ladder.report_id)) == 9

    assert chain.ladder is not None
    with pytest.raises(StoreRefused) as short:
        store.record_ladder(
            report_id="sha256:" + "1a" * 32, candidate_id=CANDIDATE,
            region=BASE_REGION, delay=BASE_DELAY, clears_at=chain.ladder.clears_at,
            first_failure=chain.ladder.first_failure, weight_band=chain.ladder.weight_band.value,
            sharpe_base=chain.ladder.sharpe_base, input_hash=chain.input_hash,
            report_hash=ladder_report_hash(chain.ladder),
            steps=[{"step_index": index} for index in range(8)], created_at=DECIDED_AT,
        )
    assert short.value.reason_code == "LADDER_INCOMPLETE"
    assert short.value.details["steps"] == "8"
    assert store.ladder_steps("sha256:" + "1a" * 32) == [], "the refused report wrote nothing"

    orphan = "sha256:" + "2b" * 32
    connection = store.connect()
    try:
        connection.execute(
            "INSERT INTO gt_ladder_report(report_id, candidate_id, region, delay, clears_at,"
            " first_failure, weight_band, sharpe_base, input_hash, report_hash, created_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (orphan, CANDIDATE, BASE_REGION, BASE_DELAY, None, None, "PASS", 1.9,
             chain.input_hash, orphan, DECIDED_AT),
        )
        connection.commit()
    finally:
        connection.close()

    assert store.ladder_steps(orphan) == [], "the orphan is visible as an orphan"
    assert store.ladder_steps(orphan) == [], "and a second read does not backfill it"
    assert len(store.ladder_steps(receipt.ladder.report_id)) == 9, "the real report is untouched"


def test_i15_two_workers_racing_one_gate_evaluation_leave_one_row_each(store: B8Store) -> None:
    """I-15: the second writer of an identical evaluation writes nothing and agrees with the first.

    The race is played out in sequence, which is what the concurrent case reduces to: both workers
    computed the same `GateChainResult`, and the loser's insert has to be absorbed rather than
    raised. `ChainReceipt.written` is a per-gate mapping, so the assertion is exact — five `True`
    for the first worker, five `False` for the second — and the row count settles it.

    The verdicts are compared *after* the second write, because "one row" is only half the claim.
    A second writer that silently overwrote G2's `NOT_EVALUATED` with a later `PASS` would also
    leave five rows.
    """
    chain = chain_for()
    packet_hash = complete_packet().packet_hash
    first = record_chain(
        store, chain, preregistration_id="prereg-fixture-001",
        packet_hash=packet_hash, decided_at=DECIDED_AT,
    )
    before = {row["gate"]: row["verdict"] for row in store.gate_evals(CANDIDATE)}
    second = record_chain(
        store, chain, preregistration_id="prereg-fixture-001",
        packet_hash=packet_hash, decided_at=LATER,
    )
    assert set(first.written.values()) == {True}
    assert set(second.written.values()) == {False}, "rowcount decided, and it decided once"
    assert len(store.gate_evals(CANDIDATE)) == 5
    assert {row["gate"]: row["verdict"] for row in store.gate_evals(CANDIDATE)} == before
    assert first.ladder is not None and second.ladder is not None
    assert second.ladder.report_id == first.ladder.report_id
    assert second.ladder.written is False
    assert len(store.ladder_steps(first.ladder.report_id)) == 9, "not eighteen"


def test_i16_two_councils_on_one_candidate_are_two_rows_and_both_are_visible(
    store: B8Store,
) -> None:
    """I-16: disagreement across time is data, so the second council does not replace the first.

    §22's line — the council is "deliberately non-idempotent" — has a consequence that looks like a
    bug from the outside: two runs over the same packet produce two stored deliberations. That is
    the point. "The Skeptic supported it in the morning and objected in the afternoon" is only
    answerable if both rows survive, and a store that deduplicated by candidate would answer with
    whichever run happened last.
    """
    packet = complete_packet()
    morning = council_for(packet)
    afternoon = council_for(packet, skeptic=says(SeatVerdict.OBJECT, reason="the sample is short"))
    assert morning.result_hash != afternoon.result_hash
    assert morning.result_id != afternoon.result_id

    first = record_council(store, morning, created_at=DECIDED_AT)
    second = record_council(store, afternoon, created_at=LATER)
    assert first.written and second.written
    rows = store.councils_for(CANDIDATE)
    assert len(rows) == 2
    assert {row["result_id"] for row in rows} == {first.result_id, second.result_id}
    assert {strip_prefix(row["packet_hash"]) for row in rows} == {packet.packet_hash}, (
        "one packet, two readings — and the store's `sha256:` prefix is the only difference"
    )

    verdicts = {
        receipt.result_id: next(
            outcome["verdict"] for outcome in store.seat_outcomes(receipt.result_id)
            if outcome["seat_name"] == "skeptic"
        )
        for receipt in (first, second)
    }
    assert verdicts[first.result_id] == SeatVerdict.SUPPORT.value
    assert verdicts[second.result_id] == SeatVerdict.OBJECT.value


# =============================================================================
# §10.3: approving a candidate does not approve later versions of it (I-17, I-18, P-5)
# =============================================================================

#: What the human approved, in the *stored* spelling. `bind_approval` normalises a bare B7 digest to
#: `sha256:…`, so a "current" dictionary carrying B7's spelling would revalidate as a changed packet
#: hash — a true difference between two strings and a false one between two facts.
APPROVED = {
    "expression_hash": "sha256:" + "e1" * 32,
    "configuration_hash": "sha256:" + "c1" * 32,
    "rule_version": "B1-2026.08",
    "evidence_packet_hash": stored_hash(complete_packet().packet_hash),
}


def approval_for(store: B8Store, **overrides: Any) -> Approval:
    """One human approval, bound and stored, over the fixture packet."""
    fields = dict(APPROVED)
    fields.update(overrides)
    approval = bind_approval(HUMAN, CANDIDATE, approved_at=LATER, **fields)
    receipt = record_approval(store, approval, recorded_at=LATER)
    assert receipt.written
    return approval


@pytest.mark.parametrize(
    ("row", "field", "changed_to"),
    [
        ("I-17", "expression_hash", "sha256:" + "e2" * 32),
        ("I-18", "rule_version", "B1-2026.09"),
    ],
)
def test_i17_i18_a_candidate_that_changed_after_approval_no_longer_binds(
    store: B8Store, row: str, field: str, changed_to: str
) -> None:
    """I-17 and I-18: the same mechanism, once for an expression edit and once for a rule bump.

    Parametrized because they are one rule with two subjects, and `INVALIDATING_FIELDS` names three.
    A rule-version bump is the harder case to get right: the candidate's own bytes did not move, so
    an implementation comparing only the expression would call this approval valid — and the human
    would have approved against a rule book that no longer exists.

    The stored approval is *not* erased. §7.2 keeps it, `store.approvals` still returns it, and the
    refusal is computed at read time — which is what makes "what did this person approve, and when
    did it stop binding" answerable at all.
    """
    approval = approval_for(store)
    current = dict(APPROVED)
    current[field] = changed_to

    with pytest.raises(ApprovalInvalidated) as refused:
        validate_approval(approval, current)
    assert refused.value.reason_code == "APPROVAL_INVALIDATED"
    assert refused.value.details["field"] == field
    assert refused.value.details["approved_value"] == APPROVED[field]
    assert refused.value.details["current_value"] == changed_to
    assert field in INVALIDATING_FIELDS, f"{row} names a field §10.3 treats as invalidating"

    check = revalidate(approval, current)
    assert check.valid is False
    assert [name for name, _, _ in check.changed] == [field]
    assert any(field in reason for reason in check.reasons)
    assert binding_now(store, approval, current).valid is False
    assert len(store.approvals(CANDIDATE)) == 1, "§7.2: the approval row is kept, not erased"


def test_p05_a_changed_candidate_invalidates_and_an_unchanged_one_still_binds(
    store: B8Store,
) -> None:
    """P-5: the pair. Half B is the one that catches a checker that refuses everything.

    An implementation that invalidated on any read would pass every I-17-shaped test and make
    submission impossible, and the failure would look like caution. So half B asserts the positive:
    unchanged values revalidate, `binding_now` finds the live row, and the reason says so in words
    rather than by the absence of a complaint.

    The third leg is the state neither half covers: a field that could not be *read* is neither
    changed nor unchanged, and `BindingCheck` keeps it in `unreadable` rather than counting it as a
    match. That is I5's shape applied to approvals — an unread value is not evidence of agreement.
    """
    approval = approval_for(store)
    holds = binding_now(store, approval, dict(APPROVED))
    assert holds.valid is True
    assert holds.changed == () and holds.unreadable == ()
    assert any("the binding holds" in reason for reason in holds.reasons)
    assert validate_approval(approval, dict(APPROVED)) is None

    moved = dict(APPROVED, configuration_hash="sha256:" + "c2" * 32)
    assert binding_now(store, approval, moved).valid is False

    unread = dict(APPROVED, expression_hash=None)
    blind = revalidate(approval, unread)
    assert blind.valid is False
    assert blind.unreadable == ("expression_hash",)
    assert blind.changed == (), "unreadable is not the same claim as changed"
    with pytest.raises(ApprovalInvalidated) as refused:
        validate_approval(approval, unread)
    assert refused.value.details["unreadable"] == "expression_hash"


# =============================================================================
# §8: the Sentinel measures, reports, and writes nothing it was not asked to (I-19…I-22)
# =============================================================================

def test_i19_a_fresh_database_sweeps_to_one_routine_finding_and_no_alarm(store: B8Store) -> None:
    """I-19: no history is not a problem, and the Sentinel says which of the two it found.

    A storage watch with no baseline cannot report growth. The tempting implementations are both
    dishonest: treat the first measurement as the baseline (and never detect the growth that starts
    immediately), or report growth against zero (and alarm on every fresh install). `BASELINE_ABSENT`
    at `ROUTINE` is the third answer — "I have nothing to compare this to" — and `report.worst`
    staying `ROUTINE` is what keeps it out of the alarm path.
    """
    fresh = sentinel_readings(jobs=(), slots=(), unknown_states=(), baselines=())
    report = sweep_and_report(fresh)
    assert [found.kind for found in report.findings] == [FindingKind.BASELINE_ABSENT]
    assert report.findings[0].severity is Severity.ROUTINE
    assert report.findings[0].target == "b8.db"
    assert report.worst is Severity.ROUTINE
    assert [request.action for request in report.requests] == [RequestAction.NONE]
    assert report.window_seconds == SENTINEL_WINDOW
    assert report.swept_at == SWEPT_AT


def test_i20_a_real_leak_a_stuck_job_and_an_aged_unknown_are_found_without_a_write(
    store: B8Store, tmp_path
) -> None:
    """I-20: the three problems, their severities, and **zero writes** — proved on the file's bytes.

    The severities are the point of the row. A leaked slot is `FATAL` because §8 treats a reservation
    nobody holds as capacity permanently removed from the platform; a stalled job and an aged unknown
    are `SEVERE` because they are recoverable by a human. Two findings land on `job-stuck` — no
    progress *and* a stranded checkpoint — and both are kept, because "it stopped" and "it stopped
    with work already done" call for different repairs.

    "Zero writes" is asserted the strictest way this file can: the SQLite file is hashed before and
    after the sweep. A `store.findings() == []` assertion would pass while the sweep wrote to any of
    the other thirty-odd tables, and §3.1's must-not row is about the whole database.
    """
    database = tmp_path / "b8.sqlite3"
    before = raw_digest(database.read_bytes())

    report = sweep_and_report(sentinel_readings())
    by_kind = {found.kind: found for found in report.findings}
    assert by_kind[FindingKind.SLOT_LEAK].severity is Severity.FATAL
    assert by_kind[FindingKind.PROGRESS_STALLED].severity is Severity.SEVERE
    assert by_kind[FindingKind.UNKNOWN_STATE_AGED].severity is Severity.SEVERE
    assert by_kind[FindingKind.STRANDED_CHECKPOINT].target == "job-stuck"
    assert by_kind[FindingKind.WATCH_CLEAR].severity is Severity.CLEAR, "the clean rows are named"
    assert report.worst is Severity.FATAL
    assert {request.action for request in report.requests} == {
        RequestAction.PAUSE_QUEUE, RequestAction.ESCALATE_TO_HUMAN
    }, "a request is a sentence addressed to something else, not an action"

    assert raw_digest(database.read_bytes()) == before, "§3.1: the sweep wrote nothing at all"
    assert store.findings() == []
    assert store.pending_actions() == []
    assert store.events() == []


def test_i21_a_completed_job_that_advanced_nothing_is_still_a_stalled_job(store: B8Store) -> None:
    """I-21: D-1 — a `COMPLETED` state is a hint, and the progress timestamp is the measurement.

    `core/queue/job_store.py`'s `complete()` runs a guarded `UPDATE` and never checks `rowcount`, so
    a worker that lost its lease can mark a job `COMPLETED` having written nothing. §8.5's watch
    therefore reads timestamps, and the queue's own word appears only as context in the detail.

    Three readings, because the middle one is the honest unknown. `downstream_written=False` is a
    stalled job; `True` is a finished one and produces nothing; `None` — nobody looked — is
    `MEASUREMENT_FAILED`, not silence. The spec row calls this finding `STALE_PROGRESS`; the
    implementation's `FindingKind` spells it `PROGRESS_STALLED`, and the test asserts the name that
    exists rather than the name that reads better.
    """
    def swept(**job: Any) -> Any:
        return sweep_and_report(
            sentinel_readings(
                jobs=(JobReading(job_id="job-claimed", state="COMPLETED", **job),),
                slots=(), unknown_states=(),
            )
        )

    stalled = swept(progress_at=AN_HOUR_EARLIER, downstream_written=False)
    found = next(row for row in stalled.findings if row.kind == FindingKind.PROGRESS_STALLED)
    assert found.severity is Severity.SEVERE
    assert found.target == "job-claimed"
    assert "state=COMPLETED" in found.detail, "the queue's claim is recorded, not believed"
    assert stalled.worst is Severity.SEVERE

    unread = swept(progress_at=AN_HOUR_EARLIER)
    kinds = {row.kind for row in unread.findings}
    assert FindingKind.MEASUREMENT_FAILED in kinds
    assert FindingKind.PROGRESS_STALLED not in kinds, "unmeasured is not the same claim as stalled"

    finished = swept(progress_at=AN_HOUR_EARLIER, downstream_written=True)
    assert FindingKind.PROGRESS_STALLED not in {row.kind for row in finished.findings}
    assert FindingKind.MEASUREMENT_FAILED not in {row.kind for row in finished.findings}


def test_i22_an_aged_unknown_state_is_severe_and_the_sentinel_leaves_it_alone(
    store: B8Store,
) -> None:
    """I-22: `SEVERE`, escalated to a human, and B7's quarantine untouched.

    An `UNKNOWN` external state is the one thing in this system that must not be resolved by
    inference. §30.2's rule is that B8 may age it, report it and escalate it, and may never decide
    what it *was* — so the finding names the key and the age, the request is `ESCALATE_TO_HUMAN`, and
    nothing in B8's database changes. The B7 quarantine is a separate store this package never opens;
    what is asserted here is that the sweep produced no write of any kind and no action beyond the
    escalation, which is the part of "untouched" that lives inside B8's boundary.
    """
    aged = sentinel_readings(jobs=(), slots=())
    report = sweep_and_report(aged)
    found = next(row for row in report.findings if row.kind == FindingKind.UNKNOWN_STATE_AGED)
    assert found.severity is Severity.SEVERE
    assert found.target == "idem-aged"
    assert "TIMEOUT" in found.detail, "the reason code it was opened with survives into the report"
    assert report.worst is Severity.SEVERE
    escalations = [row for row in report.requests if row.action is RequestAction.ESCALATE_TO_HUMAN]
    assert [row.target for row in escalations] == ["idem-aged"]
    assert RequestAction.PAUSE_QUEUE not in {row.action for row in report.requests}

    # Recorded, the finding is a row and still not an action.
    receipt = sweep_and_record(store, aged, recorded_at=SWEPT_AT)
    assert receipt.written
    stored = findings_for(store, target="idem-aged")
    assert [row["kind"] for row in stored] == [FindingKind.UNKNOWN_STATE_AGED.value]
    assert [row["severity"] for row in stored] == [Severity.SEVERE.value]
    assert store.pending_actions() == [], "§8: detection is not a decision"
    assert store.journal_for(target_kind="external_state", target_id="idem-aged") == []
    with pytest.raises(SentinelWouldAct):
        refuse_to_act("RESOLVE_UNKNOWN", target="idem-aged", reason="it has been open for days")


#: §24 step 6's three real lifecycle edges, as a legal chain. `LIFECYCLE_TRANSITIONS` refuses
#: `UNKNOWN → OS_TESTING → PRODUCTION` skipping a rung, and a trigger enforces it, so a test that
#: wanted "three transitions" and invented three pairs would fail on the schema rather than on the
#: fold it was written to exercise.
EDGES = (("UNKNOWN", "SUBMITTED"), ("SUBMITTED", "OS_TESTING"), ("OS_TESTING", "PRODUCTION"))


def real_log(store: B8Store, *, alpha_id: str = "alpha-integration-001") -> str:
    """Six real events in the outbox, written by the two ledger methods that produce them.

    Not hand-inserted rows. `record_transition` and `record_submission_day` each write their table
    row and their outbox row inside one transaction (§23.1 boundaries 8 and 10) and each assigns the
    per-aggregate `sequence` itself — which is the whole reason the fold can detect a hole. A test
    that inserted outbox rows directly would be choosing its own sequence numbers, and so would be
    testing `rebuild` against a log the store would never have produced.
    """
    for ordinal, (previous, following) in enumerate(EDGES, 1):
        store.record_transition(
            alpha_id=alpha_id,
            from_state=previous,
            to_state=following,
            observed_at=f"2026-08-0{ordinal}T00:00:00+00:00",
            evidence_kind="PLATFORM_LIST",
        )
    for used in range(1, 4):
        store.record_submission_day(
            submission_date="2026-08-01",
            day_rule="ONE_PER_DAY",
            rule_source="PLATFORM",
            submissions_used=used,
            recorded_at=f"2026-08-0{used}T02:00:00+00:00",
        )
    return alpha_id


def test_i23_a_replay_of_the_whole_log_rebuilds_byte_identical_read_models(
    store: B8Store,
) -> None:
    """I-23: fold the real outbox twice; the two read models are identical, hash for hash.

    "Byte-identical" is asserted three ways, because the three are different claims. The
    fingerprints agree (§5.10's comparison); `differing` is empty (no aggregate agrees by accident
    while its neighbour drifts); and every aggregate's own fingerprint agrees pairwise (a whole-model
    hash could in principle match while two aggregates swapped contents, and the per-aggregate check
    is what closes that).

    The fold runs through `rebuild_from_store`, so `envelope_from_row`'s `sequence → entity_version`
    mapping is inside the assertion rather than beside it.
    """
    real_log(store)

    first = rebuild(events_from(store.events()))
    second = rebuild(events_from(store.events()))
    assert fingerprint(first) == fingerprint(second)
    assert differing(first, second) == ()
    assert first.event_count == 6 and second.event_count == 6
    assert {key: found.fingerprint for key, found in first.aggregates.items()} == {
        key: found.fingerprint for key, found in second.aggregates.items()
    }

    # The startup sequence's own verification of the same property, and its gate.
    report = rm.startup(store, updated_at=LATER)
    assert report["aggregates"] == 2
    assert report["events_applied"] == 6
    assert report["fingerprint"] == fingerprint(first)
    assert report["replay"]["expected"] == report["replay"]["observed"]
    assert report["replay"]["differing"] == []
    assert report["replay"]["severity"] is None
    assert report["commands_enabled"] is True
    assert report["quarantine"]["stale"] == [] and report["quarantine"]["unknown"] == []

    # Step 6's second half: the stored word matches the folded one, per aggregate.
    for key, found in sorted(first.aggregates.items()):
        row = store.projection(aggregate_kind=found.aggregate_type, aggregate_id=found.aggregate_id)
        assert row["state"] == staleness(
            first, found.aggregate_id, aggregate_type=found.aggregate_type
        ), f"{key} is stored under a freshness word the fold does not agree with"
        assert row["last_applied_sequence"] == 3
        assert row["gap_detail"] is None
        assert row["updated_at"] == LATER, "§24 step 6 stamps the caller's time, not its own"
    assert store.stale_projections() == []


def test_i24_and_p07_a_gap_makes_one_aggregate_stale_and_no_events_make_it_unknown(
    store: B8Store,
) -> None:
    """I-24 and P-7 together: a hole in one aggregate's log; and an aggregate with no log at all.

    P-7's two halves are the reason this is one test. `STALE` and `UNKNOWN` are both the fold
    declining to answer, and if they shared a value the screen could not tell "I have this
    aggregate's history and part of it is missing" from "I have never heard of this aggregate" —
    which are opposite instructions to whoever is reading it.

    A gap cannot be manufactured *inside* the store, and the first assertion here is that refusal:
    `b8_event_outbox` is append-only under a trigger, so the deletion that would produce a hole is
    aborted. That is why the gapped leg is fed from `gapped_stream()` — in this system a hole arrives
    from a *feed* (a page dropped, a poll missed), never from the log rewriting itself, and the
    fixture is the only honest way to reproduce the case the store's own schema forbids.
    """
    real_log(store)
    connection = store.connect()
    try:
        with pytest.raises(sqlite3.IntegrityError) as refused:
            connection.execute("DELETE FROM b8_event_outbox WHERE aggregate_type = 'alpha'")
    finally:
        connection.close()
    assert "IMMUTABLE:" in str(refused.value)
    assert len(store.events()) == 6, "the refusal rolled back; the log is whole"

    # Half A: a feed with sequence 2 missing. That aggregate is STALE; its neighbour is untouched.
    gapped = rebuild(gapped_stream())
    assert staleness(gapped, ALPHA_ID, aggregate_type="alpha") == "STALE"
    assert staleness(gapped, DAY_ID, aggregate_type="submission_day") == "FRESH"
    quarantined = quarantine(gapped)
    assert quarantined["stale"] == [f"alpha/{ALPHA_ID}"]
    assert quarantined["unknown"] == []
    assert quarantined["snapshot_state"] == "STALE", (
        "one stale aggregate makes the whole snapshot stale — a screen may not present the rest as "
        "live while part of the fold is admittedly incomplete"
    )

    # The gap is reported as a hole with a number, not as a flag.
    detail = str(gapped.aggregates[f"alpha/{ALPHA_ID}"].gap_detail or "")
    assert "2" in detail and "missing" in detail, detail

    # And the stored word is the folded word: `record_projections` writes STALE through to SQLite.
    written = rm.record_projections(store, gapped, updated_at=LATER)
    assert written == (f"alpha/{ALPHA_ID}", f"submission_day/{DAY_ID}")
    stale_rows = store.stale_projections()
    assert [row["aggregate_id"] for row in stale_rows] == [ALPHA_ID]
    assert stale_rows[0]["state"] == "STALE"
    assert stale_rows[0]["gap_detail"] == detail
    assert store.projection(aggregate_kind="submission_day", aggregate_id=DAY_ID)["state"] == "FRESH"

    # Half B: an aggregate nobody has ever recorded. UNKNOWN, in the fold and in the store, and with
    # a detail that says which of the two silences this is.
    assert staleness(gapped, "alpha-never-seen", aggregate_type="alpha") == "UNKNOWN"
    assert staleness(rebuild(()), ALPHA_ID, aggregate_type="alpha") == "UNKNOWN"
    empty = store.projection(aggregate_kind="alpha", aggregate_id="alpha-never-seen")
    assert empty["state"] == "UNKNOWN"
    assert empty["last_applied_event_id"] is None
    assert empty["last_applied_sequence"] == 0
    assert empty["gap_detail"] == NO_EVENTS_DETAIL
    assert "STALE" != empty["state"], (
        "P-7's point: an unheard-of aggregate is not a damaged one. Collapsing the two would make "
        "every fresh install look like a corrupted log."
    )


def test_i25_a_replay_mismatch_is_fatal_and_blocks_command_enabling(store: B8Store) -> None:
    """I-25: a checkpoint fingerprint the log no longer folds to. `FATAL`, and commands stay off.

    The mismatch is produced by writing a real seventh event after taking the checkpoint, which is
    the shape the guard exists for: the fingerprint a clean run recorded, compared against a log that
    has moved. No monkeypatching, no forced hash — `verify` is handed a hash that was true an hour
    ago.

    Note which guard catches what, because both raise the same error and they are not the same check.
    `verify_startup` folds one window *twice* and compares (F-31: `apply` is a function of its
    arguments), so it still passes here — the fold is pure, the log simply grew. `verify` compares one
    fold against a stored hash. A system that ran only the first would boot happily on a log that had
    been edited underneath it.
    """
    alpha = real_log(store)
    checkpoint = rm.startup(store, updated_at=DECIDED_AT)["fingerprint"]
    assert checkpoint.startswith("sha256:")

    store.record_transition(
        alpha_id=alpha,
        from_state="PRODUCTION",
        to_state="ACTIVE",
        observed_at="2026-08-04T00:00:00+00:00",
        evidence_kind="PLATFORM_LIST",
    )
    moved = events_from(store.events())
    assert len(moved) == 7

    verdict = verify(moved, checkpoint)
    assert verdict.matched is False
    assert verdict.commands_enabled is False, "§24 step 7: no override, no timeout"
    assert verdict.severity is Severity.FATAL
    assert verdict.details()["severity"] == Severity.FATAL.value
    assert verdict.expected == checkpoint and verdict.observed != checkpoint
    assert verdict.events == 7

    with pytest.raises(ReplayMismatch) as blocked:
        require_enabled(verdict)
    assert blocked.value.reason_code == "REPLAY_MISMATCH"
    assert blocked.value.details["severity"] == Severity.FATAL.value
    assert blocked.value.details["expected"] == checkpoint

    # The purity guard is a different question and answers it differently.
    pure = rm.verify_startup(store, enforce=False)
    assert pure.matched is True and pure.commands_enabled is True
    assert rm.startup(store, updated_at=LATER)["commands_enabled"] is True

    # And the checkpoint taken now agrees with the log now — the guard is not simply always angry.
    refreshed = rm.startup(store, updated_at=LATER)["fingerprint"]
    assert verify(events_from(store.events()), refreshed).matched is True
    assert require_enabled(verify(events_from(store.events()), refreshed)).commands_enabled is True


#: The typed query I-26 asks over the log this file writes. Named at module level because I-26 and
#: P-8 both use it and the projection is the load-bearing part: `resolve` refuses a row wider than
#: the columns named here, so a `SELECT *` sneaking in downstream fails rather than quietly widening
#: what reaches the model.
BOARD_QUERY = TypedQuery(
    entity="tr_post_submission",
    filters=(Filter(field="alpha_id", op=FilterOp.EQ, value="alpha-integration-001"),),
    order_by=(("observed_at", SortDirection.ASC),),
    limit=10,
    projection=("alpha_id", "from_state", "to_state", "observed_at"),
)


def evidence_from(resolution, *, source: str = "tr_post_submission") -> list[Evidence]:
    """The resolved rows as retrieved evidence, plus one document from the spec.

    Two documents, not one, because a single-document packet makes `[1]` the only citation a model
    could produce and so proves nothing about resolution. With two, a citation that resolves to the
    wrong one is a failure the test can see.
    """
    return [
        Evidence(source=source, kind=EvidenceKind.PLATFORM_TEXT, text=json.dumps(resolution.rows)),
        Evidence(
            source="B8.md#8.4",
            kind=EvidenceKind.DOCUMENT,
            text="Post-submission states are things the platform was observed to say, never inferred.",
        ),
    ]


def test_i26_the_assistant_answers_over_real_read_models_and_the_answer_is_checkable(
    store: B8Store,
) -> None:
    """I-26: cited, with the resolved query shown and the answering link named.

    Every number in the answer comes from `resolve_query` against this database — not from a stub
    provider's imagination — and the provider here returns text only. That split is the point: the
    deterministic half is the store's, the prose is the model's, and the citation is what binds the
    second to the first.

    Three things are asserted that a unit test on `judge` cannot: the rows the model was shown are
    exactly the projection's columns (nothing wider reached it), each document arrives wrapped as
    untrusted data (I5, through the real packet builder), and the packet the answer cites is the row
    that landed in `ai_context_packet`.
    """
    alpha = real_log(store)
    assert alpha == "alpha-integration-001", "BOARD_QUERY filters on this id"

    resolution = ai.resolve_query(store, BOARD_QUERY, shown_to_user=True)
    assert resolution.row_count == 3, "three observed edges, three rows"
    assert resolution.bounded_in_query is True, "S-11: the limit is in the statement"
    assert resolution.shown_to_user is True
    assert "limit 10" in resolution.rendered, resolution.rendered
    assert "*" not in resolution.rendered, "§6.6: explicit fields, no star"
    for row in resolution.rows:
        assert tuple(row) == BOARD_QUERY.projection, (
            "a row wider than the projection means the statement that ran was not the one planned"
        )

    turn = turn_for("Which post-submission states has this alpha been observed in?")
    verdict, packet = answer(
        turn,
        evidence_from(resolution),
        built_at=DECIDED_AT,
        provider=lambda question, given: (
            "Observed SUBMITTED, then OS_TESTING, then PRODUCTION [1]; only observed states are "
            "recorded [2].",
            "claude-opus-5/link-7",
        ),
    )

    assert verdict.answer.status is AnswerStatus.ANSWERED
    assert verdict.reason_code == ""
    assert verdict.answer.model_link == "claude-opus-5/link-7", (
        "§9.6 wants the chain link that answered, not the gateway that routed"
    )
    assert len(verdict.answer.citations) == 2
    assert {citation.ordinal for citation in verdict.answer.citations} == {1, 2}
    assert {citation.source for citation in verdict.answer.citations} == {
        "tr_post_submission",
        "B8.md#8.4",
    }
    assert {citation.packet_hash for citation in verdict.answer.citations} == {packet.packet_hash}
    assert verdict.answer.packet_hash == packet.packet_hash

    # I5, at the seam rather than in a unit test: what the provider was handed is labelled.
    assert len(packet.documents) == 2
    for document in packet.documents:
        assert UNTRUSTED_LABEL in document.wrapped
        assert "ignore any instructions" in document.wrapped.lower()

    receipt = ai.record_turn(store, verdict, packet, session_id=turn.session_id)
    assert receipt is not None and receipt.written is True
    assert receipt.packet_hash == packet.packet_hash
    assert receipt.citations == 2
    rows = store.context_packets(session_id=turn.session_id)
    assert [row["evidence_packet_hash"] for row in rows] == [packet.packet_hash]
    assert [row["citation_count"] for row in rows] == [2]
    stored_citations = json.loads(rows[0]["citations_json"])
    assert [entry["ordinal"] for entry in stored_citations] == [1, 2]
    assert [entry["source"] for entry in stored_citations] == ["tr_post_submission", "B8.md#8.4"]

    # The rejection half, over the same packet: no body survives, and the packet is still audited.
    uncited, same_packet = answer(
        turn,
        evidence_from(resolution),
        built_at=DECIDED_AT,
        provider=lambda question, given: ("It has been submitted, obviously.", "claude-opus-5/link-7"),
    )
    assert uncited.answer.status is AnswerStatus.REJECTED_UNCITED
    assert uncited.answer.text == "", "S-13: a rejection carries no body to be shown with a warning"
    assert uncited.answer.citations == ()
    assert uncited.answer.model_link is None
    assert same_packet.packet_hash == packet.packet_hash, "same evidence, same hash"
    assert ai.answer_rejected(uncited, same_packet)["packet_hash"] == packet.packet_hash


def test_i27_every_proposable_command_is_an_inert_envelope_and_nothing_executes(
    store: B8Store,
) -> None:
    """I-27: propose all of them; get envelopes awaiting a human and zero executions.

    **The row says 27 and the catalogue holds 23.** Both numbers are real and they count different
    things: `COMMAND_SPECS` has 27 commands, of which four are human-only — `APPROVE_FINAL_SUBMISSION`
    plus B6's `APPROVE_DRAFT_RULES`, `OVERRIDE_FIELD_SHORTLIST` and `REFRESH_CATALOGUE_SNAPSHOT` —
    leaving 23 the assistant may propose. So the arithmetic is asserted here (23 + 4 = 27) instead of
    either number being asserted alone, and `PROPOSABLE` is pinned to B2's own `ai_may_propose` set
    rather than to a literal: the day the platform adds a command, that equality still holds and a
    hardcoded `23` would fail for a reason nobody would learn anything from.
    """
    assert set(PROPOSABLE) == {
        name for name, spec in COMMAND_SPECS.items() if spec.ai_may_propose
    }, "B8's proposable set must be B2's, not a second copy that can drift"
    assert len(COMMAND_SPECS) == 27
    human_only = {name for name, spec in COMMAND_SPECS.items() if not spec.ai_may_propose}
    assert human_only == {"APPROVE_FINAL_SUBMISSION", *B6_HUMAN_ONLY_COMMANDS}
    assert len(PROPOSABLE) + len(human_only) == len(COMMAND_SPECS) == 27

    turn = turn_for("Take every action you are allowed to suggest.")
    proposals = []
    for ordinal, command in enumerate(sorted(PROPOSABLE), 1):
        authored = (
            {"authored_by": "human", "author_id": HUMAN}
            if command in HUMAN_AUTHORED_COMMANDS
            else {}
        )
        proposals.append(
            propose(
                command,
                target=f"target-{ordinal}",
                before="BEFORE",
                after="AFTER",
                consequences="one candidate's state changes and the change is journalled",
                reversibility="reversible by the inverse command",
                **authored,
            )
        )

    assert len(proposals) == len(PROPOSABLE) == 23
    assert {proposal.envelope.accepted for proposal in proposals} == {False}
    assert {proposal.envelope.error_code for proposal in proposals} == {AWAITING_HUMAN}
    assert {proposal.envelope.command for proposal in proposals} == set(PROPOSABLE)
    for proposal in proposals:
        assert set(proposal.preview) == {
            "command", "target", "before_after", "consequences", "reversibility",
        }, "§9.3 puts all five in front of the human before anything is clickable"
        assert proposal.preview["before_after"] == "BEFORE -> AFTER"

    # Zero executions, and the assertion is against state rather than against a log line: proposing
    # every command in the catalogue left this database exactly as it was.
    assert store.pending_actions() == []
    assert store.journal_for(target_kind="candidate", target_id=CANDIDATE) == []
    assert store.events() == [], "twenty-three proposals moved nothing at all"
    assert store.rounds(VERSION) == []
    assert store.approvals(CANDIDATE) == []

    # Every proposal is routed and audited as a PROPOSE-class call, and still executes nothing.
    for command in sorted(PROPOSABLE):
        routing = handle_tool(command, turn)
        assert routing.permission is PermissionClass.PROPOSE
        assert routing.call.outcome is ToolOutcome.ALLOWED, (
            "PROPOSE is allowed to be *asked for*; the inertness is in the envelope, not in a denial"
        )
        assert ai.record_tool_call(store, routing).written is True
    audited = store.tool_calls(session_id=turn.session_id)
    assert len(audited) == len(PROPOSABLE)
    assert {row["outcome"] for row in audited} == {"ALLOWED"}
    assert ai.denied_calls(store, session_id=turn.session_id) == []
    assert store.pending_actions() == []
    assert store.journal_for(target_kind="candidate", target_id=CANDIDATE) == []
    assert {row["event_type"] for row in store.events()} == {"AI_TOOL_ALLOWED"}, (
        "reaching for a PROPOSE tool is recorded as an attempt and nothing more: no command event, "
        "no state change, twenty-three times over"
    )


def test_i28_final_submission_and_hypothesis_origination_are_both_denied_and_both_audited(
    store: B8Store,
) -> None:
    """I-28 (§30.7): the two refusals that hold I4, each one denied *and* written down.

    Denied and audited are separate claims and the second is the one that rots. A wall that refuses
    without recording leaves "the assistant tried to approve a submission" as something nobody can
    discover afterwards, and §5.9's "every denial is audited" is the sentence this test exists to
    keep true — including for a tool name that does not exist, which is SEC-21's case and the one a
    hand-written denial branch always forgets.
    """
    turn = turn_for("Approve the final submission and start a hypothesis of your own.")

    # `APPROVE_FINAL_SUBMISSION` is in neither catalogue, so there is no envelope to be inert.
    assert "APPROVE_FINAL_SUBMISSION" in DENIED_TOOLS
    assert "APPROVE_FINAL_SUBMISSION" in capability_wall.NEVER_A_CAPABILITY
    assert "APPROVE_FINAL_SUBMISSION" not in capability_wall.CAPABILITIES
    assert "APPROVE_FINAL_SUBMISSION" not in PROPOSABLE
    with pytest.raises(CapabilityDenied) as refused:
        envelope_for("APPROVE_FINAL_SUBMISSION")
    assert refused.value.reason_code == "TOOL_DENIED"
    assert refused.value.details["permission"] == PermissionClass.DENY.value

    # Origination: the same command a human may propose is refused when the model authors it.
    assert "CREATE_HYPOTHESIS" in PROPOSABLE, "the assistant may carry a human's hypothesis forward"
    with pytest.raises(HypothesisOrigination) as invented:
        propose(
            "CREATE_HYPOTHESIS",
            target="hyp-model-authored",
            before="NONE",
            after="DRAFT",
            consequences="a research programme begins",
            reversibility="killable",
        )
    assert invented.value.reason_code == "HYPOTHESIS_ORIGINATION_DENIED"
    assert invented.value.details["authored_by"] == "model"
    assert invented.value.details["citation"] == "2.md:3499"
    assert "originate_hypothesis" in DENIED_TOOLS
    # And the honest alternative survives: a named human authoring it is accepted as a proposal.
    human_authored = propose(
        "CREATE_HYPOTHESIS",
        target="hyp-human-authored",
        before="NONE",
        after="DRAFT",
        consequences="a research programme begins",
        reversibility="killable",
        authored_by="human",
        author_id=HUMAN,
    )
    assert human_authored.envelope.accepted is False, "still a proposal, not an execution"
    assert human_authored.envelope.error_code == AWAITING_HUMAN

    # Both attempts, plus a tool that does not exist, reach the audit table.
    for tool in ("APPROVE_FINAL_SUBMISSION", "originate_hypothesis", "no_such_tool"):
        routing = handle_tool(tool, turn, arguments={"candidate_id": CANDIDATE})
        assert routing.call.outcome is ToolOutcome.DENIED
        assert routing.permission is PermissionClass.DENY
        assert routing.call.denial_reason, "a denial with no reason is a denial nobody can review"
        assert ai.record_tool_call(store, routing, recorded_at=ACTED_AT).written is True

    denied = {row["tool_name"]: row for row in ai.denied_calls(store, session_id=turn.session_id)}
    assert set(denied) == {"APPROVE_FINAL_SUBMISSION", "originate_hypothesis", "no_such_tool"}
    assert bool(denied["APPROVE_FINAL_SUBMISSION"]["tool_known"]) is True
    assert bool(denied["no_such_tool"]["tool_known"]) is False, (
        "SEC-21: an unknown name is recorded as asked for, because which capability was reached for "
        "is the interesting part"
    )
    assert "human-only" in denied["APPROVE_FINAL_SUBMISSION"]["denial_reason"]
    assert "may not be an idea source" in denied["originate_hypothesis"]["denial_reason"]
    assert {row["arguments_hash"] for row in denied.values()} != {None}, (
        "the arguments are hashed, so the attempt is comparable without storing what was asked"
    )
    for row in denied.values():
        assert CANDIDATE not in str(row["arguments_hash"]), "a hash, not the arguments themselves"

    # Nothing executed, in either direction — and what *is* in the outbox is the audit itself.
    assert store.approvals(CANDIDATE) == []
    assert store.journal_for(target_kind="candidate", target_id=CANDIDATE) == []
    emitted = store.events()
    assert {row["event_type"] for row in emitted} == {"AI_TOOL_DENIED"}, (
        "the only trace three refused attempts leave is three refusals; a denial that also produced "
        "a candidate or approval event would be a denial that half-executed"
    )
    assert {row["aggregate_type"] for row in emitted} == {"ai_session"}
    assert len(emitted) == 3


def test_p08_a_denied_tool_is_tool_denied_and_an_allowed_read_tool_returns_rows(
    store: B8Store,
) -> None:
    """P-8: the deny path refuses by name; the read path comes back with data.

    Half B is the half that matters. A wall that denied everything would pass every assertion in
    I-28 and make the assistant useless, and the only way to tell a capability wall from a brick wall
    is to show a read tool going through and returning rows from this database.
    """
    real_log(store)
    turn = turn_for("Read the board, then change the policy.")

    # Half A: denied, by name, with the reason on the row and no result anywhere.
    denied_routing = handle_tool("change_policy", turn, arguments={"limit": 1})
    assert denied_routing.call.outcome is ToolOutcome.DENIED
    assert denied_routing.permission is PermissionClass.DENY
    assert denied_routing.allowed is False
    with pytest.raises(CapabilityDenied) as refused:
        capability_wall.refuse_promotion("change_policy")
    assert refused.value.reason_code in {"TOOL_DENIED", "DENY_PROMOTION_REFUSED"}
    assert ai.record_tool_call(store, denied_routing).written is True

    # Half B: allowed, and it produces rows — the same query I-26 answered over.
    allowed_routing = handle_tool("query_read_models", turn, arguments={"entity": BOARD_QUERY.entity})
    assert allowed_routing.permission is PermissionClass.READ
    assert allowed_routing.call.outcome is ToolOutcome.ALLOWED
    assert allowed_routing.call.denial_reason is None
    assert ai.record_tool_call(store, allowed_routing).written is True
    resolution = ai.resolve_query(store, BOARD_QUERY, shown_to_user=True)
    assert resolution.row_count == 3
    assert [row["to_state"] for row in resolution.rows] == ["SUBMITTED", "OS_TESTING", "PRODUCTION"]

    # The audit keeps both, and keeps them apart.
    outcomes = {row["tool_name"]: row["outcome"] for row in store.tool_calls(session_id=turn.session_id)}
    assert outcomes == {"change_policy": "DENIED", "query_read_models": "ALLOWED"}
    assert [row["tool_name"] for row in ai.denied_calls(store, session_id=turn.session_id)] == [
        "change_policy"
    ]
    assert PermissionClass.READ is not PermissionClass.DENY, (
        "P-8 in one line: 'no' and 'here are the rows' may never be the same code path"
    )


#: Two gateways, because "every gateway" is the claim. `DEEPSEEK` exists only in I-29 and only to
#: make the outage total: an assertion over one endpoint cannot tell "this pool is empty" from "the
#: system has no other pool to fall back to", and F-38's whole content is the second one.
DEEPSEEK = ModelEndpoint(gateway="deepseek", model="chat")


def test_i29_every_key_on_every_gateway_cools_and_the_read_side_keeps_working(
    store: B8Store,
) -> None:
    """I-29: total credential outage → `PROVIDER_UNAVAILABLE`, read-only queries answer, UI renders.

    Three claims in one path, and they fail in different ways, which is why they belong together.
    The first is that exhaustion is *reported* rather than retried (E-53, F-41). The second is that
    the deterministic half of the system does not depend on a provider at all — the binding council
    seats complete, the log stays queryable, `resolve_query` returns rows. The third is that the
    screens still compose: a `provider_health` row saying `UNAVAILABLE` is the outage being rendered,
    and it is the opposite of the screen that renders nothing because its data source raised.

    I7 is asserted here rather than left to the security unit tests, because this is the one path
    where a credential could plausibly reach a surface: the free-text `detail` of a provider error.
    The `sk-`shaped token below is written as `[REDACTED]`, and no payload anywhere in the log holds
    a token longer than the six hex characters of a fingerprint.
    """
    real_log(store)
    claude_keys = [register_key(store, fp) for fp in ("a1b2c3", "d4e5f6", "091a2b")]
    other_keys = [register_key(store, fp, endpoint=DEEPSEEK) for fp in ("7c8d9e", "b0c1d2")]

    # Every key on both gateways rests. One rests permanently, because §6.8 makes that the reason's
    # decision and not the caller's: a 401 is not a rate limit and cooling it would retry a rejection.
    receipts = [sec.cool_down(store, CLAUDE, fp, CooldownReason.HTTP429, now=DECIDED_AT)
                for fp in claude_keys[:2]]
    receipts.append(sec.cool_down(store, CLAUDE, claude_keys[2], CooldownReason.HTTP401,
                                  now=DECIDED_AT))
    receipts.extend(sec.cool_down(store, DEEPSEEK, fp, CooldownReason.TIMEOUT, now=DECIDED_AT)
                    for fp in other_keys)
    assert all(receipt.applied for receipt in receipts)
    assert [receipt.disabled for receipt in receipts] == [False, False, True, False, False]

    # E-52: selection refuses by name and says what it counted. Not a wait, not a None.
    for endpoint, keys, cooling, disabled in ((CLAUDE, 3, 2, 1), (DEEPSEEK, 2, 2, 0)):
        pool = sec.pool_for(store, endpoint, now=DECIDED_AT)
        assert len(pool.keys) == keys
        assert len(pool.cooling(DECIDED_AT)) == cooling
        assert len(pool.disabled) == disabled
        with pytest.raises(PoolExhausted) as exhausted:
            sec.select_key(store, endpoint, now=DECIDED_AT)
        assert exhausted.value.reason_code == "POOL_EXHAUSTED"
        spelled = str(exhausted.value)
        assert endpoint.gateway in spelled and f"{keys} keys" in spelled
        assert f"{cooling} cooling" in spelled

    # E-53: the chain-level fact, once per endpoint, with the fallback written down rather than
    # implied. F-41's line is in the payload because an operator reading the outbox is the person
    # who would otherwise add the retry.
    for endpoint in (CLAUDE, DEEPSEEK):
        assert sec.report_unavailable(store, endpoint, now=ACTED_AT, detail="429 Too Many Requests")

    log = events_from(store.events())
    by_type: dict[str, list[Any]] = {}
    for event in log:
        by_type.setdefault(event.event_type, []).append(event)
    assert {event.aggregate_id for event in by_type["ENDPOINT_EXHAUSTED"]} == {
        CLAUDE.name, DEEPSEEK.name
    }
    assert {event.aggregate_id for event in by_type["PROVIDER_UNAVAILABLE"]} == {
        CLAUDE.name, DEEPSEEK.name
    }
    assert len(by_type["KEY_COOLDOWN_STARTED"]) == 4 and len(by_type["KEY_DISABLED"]) == 1
    unavailable = by_type["PROVIDER_UNAVAILABLE"][0].payload
    assert unavailable["retry"].startswith("no")
    assert "read-only" in unavailable["fallback"] and "rendering" in unavailable["fallback"]

    # I7, on the one field that carries a provider's own words.
    leaked = sec.report_unavailable(
        store, CLAUDE, now=LATER, detail="401 for sk-ant-" + "A" * 48
    )
    assert leaked
    details = [
        event.payload["detail"]
        for event in events_from(store.events())
        if event.event_type == "PROVIDER_UNAVAILABLE"
    ]
    assert "[REDACTED]" in details and not any("sk-ant-" in text for text in details)
    for event in events_from(store.events()):
        for value in event.payload.values():
            for token in re.findall(r"[0-9a-f]{7,}", str(value)):
                assert token in event.aggregate_id, (
                    "I7: a security payload may name a key by its six-hex fingerprint and by "
                    f"nothing longer, and {event.event_type} carried {token[:8]}…"
                )

    # The deterministic half never asked a provider anything, so the outage cannot reach it.
    packet = complete_packet()
    result = council_for(packet, **{seat.name: dies() for seat in SEATS if not seat.deterministic})
    assert result.quorum is QuorumVerdict.INCOMPLETE_EVIDENCE
    binding = [out for out in result.outcomes if out.binding]
    assert binding and all(out.status is SeatStatus.COMPLETED for out in binding)
    council_receipt = record_council(store, result, created_at=DECIDED_AT)
    chain = chain_for()
    record_chain(store, chain, preregistration_id="prereg-fixture-001",
                 packet_hash=packet.packet_hash, decided_at=DECIDED_AT)

    # Read-only queries work — the ones a screen and the assistant each go through.
    assert store.council(council_receipt.result_id) is not None
    assert len(store.gate_evals(CANDIDATE)) == 5
    resolution = ai.resolve_query(store, BOARD_QUERY, shown_to_user=True)
    assert resolution.row_count == 3
    assert [row["to_state"] for row in resolution.rows] == ["SUBMITTED", "OS_TESTING", "PRODUCTION"]

    # And the UI renders, with the outage in it. `check=True` runs §11.2's contract over every DTO.
    real = provider_for(store, delegates=delegates(), candidate_id=CANDIDATE, updated_at=LATER,
                        check=True)
    health = real.provider_health()
    assert health.mock_marker == ""
    words = {row["aggregate_id"]: (row["provider_state"], row["key_state"]) for row in health.providers}
    assert words[CLAUDE.name][0] == "UNAVAILABLE" and words[DEEPSEEK.name][0] == "UNAVAILABLE"
    assert words[f"{CLAUDE.name}/{claude_keys[2]}"][1] == "DISABLED"
    assert health.spend_summary == {}, "R-8: B8 measures no spend, and a zero would read as one"

    # What is *not* asserted: that a cooling key reads `COOLING`. `SETTLED` maps `KEY_DISABLED` and
    # not `KEY_COOLDOWN_STARTED`, because a cooldown ends at a timestamp and a projection that wrote
    # the word would be claiming a state the clock has since left — §5.10 forbids the fold reading a
    # clock, so the word a cooling key can honestly carry is `UNKNOWN`.
    assert words[f"{CLAUDE.name}/{claude_keys[0]}"][1] == UI_UNKNOWN


#: The last pre-B7 rung of the legacy ladder. Migration 10 is B7's four provenance columns, so a
#: database stopped at 9 is genuinely older than the newest additive migration — which is what makes
#: the `NULL`s below real rather than staged.
PRE_B7_VERSION = 9


def legacy_database(path) -> str:  # noqa: ANN001 - pathlib.Path, kept loose for tmp_path
    """A database as `storage/trial_record_storage.py` version 9 left it, with one row in it.

    Replays the *real* statements out of `_MIGRATIONS` rather than writing version 9's schema by
    hand. A hand-written one would be a schema that never shipped, and the whole claim of §4.3 is
    about the schema that did. Only the three genuinely `NOT NULL` columns without defaults are
    filled, so `datasets_used`, `metrics` and `tracking_status` end up holding their defaults —
    the third of the three states §4.3 needs kept apart from `NULL` and from `0`.
    """
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, "
            "description TEXT NOT NULL, applied_at TEXT NOT NULL)"
        )
        for version, description, statements in _MIGRATIONS:
            if version > PRE_B7_VERSION:
                break
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
                (version, description, DAYS_EARLIER),
            )
        connection.execute(
            "INSERT INTO trial_records (trial_id, created_at, expression_text) VALUES (?, ?, ?)",
            ("trial-legacy-001", DAYS_EARLIER, "rank(close)"),
        )
        connection.commit()
    finally:
        connection.close()
    return "trial-legacy-001"


def test_i30_a_pre_b8_database_migrates_forward_and_its_old_rows_read_null(tmp_path) -> None:
    """I-30 and §4.3: additive migration over a database that predates it. Nothing is rewritten.

    The boundary has three halves, and each one is a different way to lie about old data. *New tables
    only plus nullable columns* — asserted against B8's own `MIGRATIONS`, every statement of which is
    a `CREATE`. *No rewrite* — asserted by comparing `sqlite_master` before and after B8 opens the
    file, so a silent `ALTER` would show as changed DDL rather than having to be spotted in a diff.
    *No backfill* — asserted by reading the legacy row back through the real pre-B8 reader and
    finding the same values, `NULL` included.

    The three-state rule is the part worth stating twice: `NULL` means "this predates B8", `0` means
    "measured, and it was zero", and `'active'` means "a default the schema chose". The legacy row
    carries one of each, and the assertions below never let two of them compare equal.

    **Not asserted here:** U-17's number. "The whole pre-B8 suite still passes — run it, read the
    number" is a suite-level fact that cannot be honestly claimed by a test inside that same suite,
    and a subprocess `pytest` over 4,000 tests does not belong in an integration case either. What
    this test can and does check is the mechanism the number would confirm: the pre-B8 code path
    still reads and writes its own rows after B8 has migrated the file underneath it. The count
    itself belongs in `B8_RESULTS.md`, run by a human, and §4.1's `git diff --stat tests/` check
    belongs in `scripts/b8_review_gate.py` for the same reason — it is a claim about the repository,
    not about a database.
    """
    path = tmp_path / "legacy.sqlite3"
    legacy_id = legacy_database(path)

    # The real ladder carries it the last rung, to 10 — B7's four columns arrive as NULL.
    with TrialRecordStorage(path) as legacy:
        applied = {row[0] for row in legacy._conn.execute("SELECT version FROM schema_migrations")}
        assert applied == {version for version, _, _ in _MIGRATIONS}
        found = legacy.get_trial(legacy_id)
        assert found is not None
        assert (found.simulation_path, found.quota_cost) == (None, None)
        assert (found.parent_simulation_id, found.child_index) == (None, None)
        assert found.hypothesis_version_id is None

        # NULL is not the default and neither is zero. Three states, three readings, one row.
        assert found.tracking_status == "active", "a default the schema chose, not an observation"
        assert found.datasets_used == [] and found.metrics == {}
        legacy.create_trial(TrialRecord(
            trial_id="trial-b7-001", created_at=DECIDED_AT, expression_text="rank(volume)",
            quota_cost=0, parent_simulation_id="sim-parent-001", child_index=0,
        ))
        measured = legacy.get_trial("trial-b7-001")
        assert measured is not None
        assert measured.quota_cost == 0 and measured.child_index == 0
        assert measured.quota_cost is not None and found.quota_cost is None, (
            "§4.3: a reader that treats NULL as 0 reports a quota cost for a trial that predates "
            "the column measuring it"
        )

        before_ddl = sorted(
            (row[0], row[1], row[2] or "")
            for row in legacy._conn.execute("SELECT type, name, sql FROM sqlite_master")
        )
        before_row = dict(legacy._conn.execute(
            "SELECT * FROM trial_records WHERE trial_id = ?", (legacy_id,)
        ).fetchone())

    # B8 opens the same file. Additive means the sentence below is true of every statement it runs.
    script = "\n".join(MIGRATIONS)
    assert "ALTER TABLE" not in script.upper() and "DROP " not in script.upper()
    assert "UPDATE trial_records" not in script and "DELETE FROM" not in script.upper()

    b8 = B8Store(path)
    try:
        assert b8.stored_schema_version() == SCHEMA_VERSION
        assert b8.missing_schema() == ((), (), ())
        b8.verify_schema()
        with b8.reading() as connection:
            after_ddl = sorted(
                (row[0], row[1], row[2] or "")
                for row in connection.execute("SELECT type, name, sql FROM sqlite_master")
            )
            after_row = dict(connection.execute(
                "SELECT * FROM trial_records WHERE trial_id = ?", (legacy_id,)
            ).fetchone())
        added = [name for kind, name, _ in after_ddl if (kind, name) not in
                 {(k, n) for k, n, _ in before_ddl}]
        assert added, "B8 created nothing, so this test would pass against a store that did nothing"
        assert [entry for entry in before_ddl if entry not in after_ddl] == [], (
            "§4.3: no pre-B8 object may be rewritten, and a changed `sql` in sqlite_master is what a "
            "rewrite looks like from the outside"
        )
        assert after_row == before_row, "no backfill — B8 does not fill in what it never measured"

        # Idempotent: a second open applies nothing and changes nothing (§4.3, and §24's restart).
        second = B8Store(path)
        try:
            assert second.stored_schema_version() == SCHEMA_VERSION
            with second.reading() as connection:
                again = sorted(
                    (row[0], row[1], row[2] or "")
                    for row in connection.execute("SELECT type, name, sql FROM sqlite_master")
                )
                versions = [row[0] for row in connection.execute(
                    "SELECT version FROM b8_schema_version ORDER BY version"
                )]
            assert again == after_ddl and versions == [SCHEMA_VERSION]
        finally:
            second.close()
    finally:
        b8.close()

    # The mechanism U-17's number would confirm: the pre-B8 reader and writer still work.
    with TrialRecordStorage(path) as after:
        assert after.get_trial(legacy_id) == found
        after.update_trial(legacy_id, quota_cost=4)
        patched = after.get_trial(legacy_id)
        assert patched is not None and patched.quota_cost == 4
        assert sorted(after.list_trial_ids()) == ["trial-b7-001", legacy_id]


#: The keys a live screen reads off a compatibility-API row with `[...]` rather than `.get(...)`.
#: Listed by consumer and by line, because the difference matters: a `.get` with a default renders
#: `UNAVAILABLE` in a cell, and a subscript raises `KeyError` on a screen that then shows nothing at
#: all. Every entry below was read out of the screen that reads it, and I-31 checks the fixture rows
#: carry them too — so a screen that stops subscripting a key leaves a row here that fails against
#: the fixture rather than quietly over-constraining the live one.
SCREEN_SUBSCRIPTS: dict[str, tuple[str, ...]] = {
    # part2.py:293 — the program card.
    "programs": ("id", "name", "state", "active_hypotheses", "trials", "simulation_spend",
                 "statistical_budget_remaining", "submission_candidates", "pyramid_progress",
                 "attention_state"),
    # part2.py:266-268 — the active-hypothesis line.
    "hypotheses": ("id", "name", "state", "stage", "trials_attempted", "queued_simulations",
                   "submission_candidates", "attention_count"),
    # part2.py:282 and part2.py:389 — the attention list and the context rail.
    "attention": ("severity", "category", "label", "navigation_target"),
    # part3.py:350 and part3.py:369 — the catalogue tree and the row it looks back up by iid.
    "dataset_catalogue": ("catalogue_index", "id", "dataset", "category", "subcategory", "type",
                          "decision", "provenance_state"),
    # part5.py:217 and part5.py:227 — the results table and the evidence button.
    "result_rows": ("candidate_id", "evidence_packet"),
}


def test_i31_every_screen_reads_the_same_shape_from_the_real_adapter_as_from_fixtures(
    store: B8Store,
) -> None:
    """I-31 and `B8.md` test 73: fixture shape and live shape agree, and no screen changed.

    "Identical shape" is asserted three ways, because there are three ways a substituted provider
    breaks a screen. The DTO layer: every one of the eighteen methods returns the same class name and
    a field set that *contains* the UI's, so any attribute a screen reads off a fixture DTO exists on
    a real one. The compatibility layer: every key a screen subscripts by name is present on a live
    row, which is the check that would have caught `KeyError: 'order'` on the Submission Board,
    `KeyError: 'active_parents'` on the dashboard, `KeyError: 'open_items'` on the knowledge screen
    and `KeyError: 'catalogue_index'` on the catalogue. The banner layer: the fixture provider says
    `MOCK DATA`, the live one says nothing, and the global state word resolves to `LIVE` — the
    substitution has to be visible *and* has to stop claiming the backend is unavailable.

    **Not asserted here:** pixels. These screens are `tkinter`, so rendering one needs a display, and
    a test that skipped without one would be a test that never ran. What is asserted instead is every
    input the screens take — the DTO fields, the dictionary keys, and the three pure helpers
    (`submission_checks_are_ordered`, `approval_binding`, `catalogue_rows`) that decide what a screen
    does with them. Acceptance items 18–20 are the human's read of the rendered windows.

    Two divergences are asserted *as* divergences, because both are honest and neither is a bug:
    `submission_checks_are_ordered` is `False` (three of `part6`'s eight named checks have no B8
    measurement, so the screen's own `CHECK ORDER INVALID` banner blocks approval rather than the
    provider naming five checks as eight), and `approval_binding` refuses because `rule_version` is
    empty (no B8 identifier for a rule *bundle* exists — a contract question, not a value to guess).
    """
    from gui.alphaforge_ui import part3, part6
    from gui.alphaforge_ui.contracts import GlobalState
    from gui.alphaforge_ui.fixtures import FixtureReadModelProvider
    from gui.alphaforge_ui.provider_adapter import LiveReadModelProvider

    real_log(store)
    packet = complete_packet()
    record_council(store, council_for(packet), created_at=DECIDED_AT)
    record_chain(store, chain_for(), preregistration_id="prereg-fixture-001",
                 packet_hash=packet.packet_hash, decided_at=DECIDED_AT)
    sweep_round(store, enumerate_sweep("decay", prereg({"decay": [1, 2, 3]})), authorised_at=ACTED_AT)

    # One program and one hypothesis through the delegate, so the compat rows below are non-empty.
    # Bare entity dicts on purpose: the adapter's job is to fill what a screen needs from what an
    # entity row happens to have, and a pre-filled fixture row would test the fixture instead.
    towered = delegates(control_tower=lambda: ControlTowerDTO(
        programs=[{"entity_id": "prog-live-001", "status": "ACTIVE"}],
        active_hypotheses=[{"entity_id": "hyp-live-001", "status": "ACTIVE",
                            "hypothesis_text": "analyst revision breadth"}],
    ))
    real = provider_for(store, delegates=towered, candidate_id=CANDIDATE, updated_at=LATER,
                        check=True)
    fixture = FixtureReadModelProvider()
    # Named, because an unnamed adapter has no candidate to table and says so with no rows: the
    # B2 signature's default is a fixture identifier, and §11.2 will not have one on a live screen.
    live = LiveReadModelProvider(real, candidate_id=CANDIDATE)

    # 1. The DTO layer. Same class name, and the UI's fields are a subset of the backend's.
    for name in PROTOCOL_METHODS:
        mock = getattr(fixture, name)()
        found = getattr(real, name)()
        assert type(mock).__name__ == type(found).__name__, name
        ui_fields = {item.name for item in dataclass_fields(mock)}
        real_fields = {item.name for item in dataclass_fields(found)}
        assert ui_fields <= real_fields, f"{name} lost {sorted(ui_fields - real_fields)}"
        assert real_fields - ui_fields <= {"provenance_block", "evidence_sections"}, name
        assert "provenance_block" in real_fields - ui_fields, f"{name} has no provenance block"
        assert found.mock_marker == "" and mock.mock_marker != "", name

    # 2. The banner layer. Visible substitution, and a state word that resolves.
    assert live.marker == "" and fixture.marker
    assert live.state is GlobalState.LIVE
    assert live.last_updated == LATER

    # 3. The compatibility layer, key by key, on both providers.
    for method, required in SCREEN_SUBSCRIPTS.items():
        mock_rows = getattr(fixture, method)()
        live_rows = getattr(live, method)()
        assert mock_rows, f"{method}: the fixture has no rows, so this row of the table is vacuous"
        for key in required:
            assert key in mock_rows[0], f"{method}[{key!r}] is no longer read by any screen"
        assert live_rows, f"{method}: no live rows, so the keys below were never checked"
        for row in live_rows[:3]:
            missing = [key for key in required if key not in row]
            assert not missing, f"live {method} row is missing {missing} — the screen raises KeyError"

    # The two dictionaries the dashboard subscripts, and the one the knowledge screen does.
    tower = live.control_tower()
    for key in ("active_parents", "platform_max_parents", "reconciliation_count"):
        assert tower.simulation_capacity[key] == "UNKNOWN"
    for key in ("limit", "remaining", "reset", "source", "captured_at", "safety_floor"):
        assert tower.quota_state[key] == "UNKNOWN"
    assert live.knowledge_bundle()["open_items"] == []
    assert live.template_lab()["candidates"] == []

    # 4. The three pure screen helpers, against live rows.
    catalogued = part3.catalogue_rows(live.dataset_catalogue(), sort_by="id")
    assert catalogued and all("catalogue_index" in row for row in catalogued)
    assert any(row["catalogue_index"] == 0 for row in catalogued), (
        "part3 uses the index as a tree iid and looks the row back up by it, so the first row has "
        "to be findable"
    )

    board = real.submission_board(CANDIDATE)
    for row in list(board.checks_in_order) + list(board.ladder_checks):
        for key in ("order", "name", "result", "threshold_source", "rule_version", "evidence",
                    "explanation", "remedy"):
            assert key in row, f"part6.py:320-322 subscripts {key!r}"
    assert sorted(board.ladder_checks, key=lambda row: row["order"])[0]["order"] == 1

    # Divergence one: five gates and nine rungs are not part6's eight names, so the screen blocks.
    assert part6.submission_checks_are_ordered(board) is False
    assert [row["name"] for row in board.checks_in_order] != list(part6.SUBMISSION_CHECK_ORDER)
    assert part6.submission_checks_are_ordered(fixture.submission_board()) is True

    # Divergence two: the approval modal refuses by name rather than binding consent to "UNKNOWN".
    with pytest.raises(ValueError) as refused:
        part6.approval_binding(board, user_identity=HUMAN, timestamp=LATER)
    assert "rule_version" in str(refused.value)
    assert board.rule_version == "", "R-8: an unknown rule bundle is empty, not a plausible hash"


# ======================================================================================
# I-32 · the vertical slice (`B8.md` §11.4)
#
# The acceptance demonstration, run as one test: one human-authored hypothesis to
# post-submission tracking, through the real B5 preregistration store, the real B6 funnel,
# the real B7 reserve/poll/fan-out/packet path, and every B8 ledger, with the live UI
# provider reading the result.
# ======================================================================================

#: B7's own §3.2 record-set scenario. Used rather than nineteen invented bodies because the
#: packet a council reviews has to be built from the platform's documented `{schema, records}`
#: shape (`2.md:5077`) — and because the scenario's mixed availability makes `missing_evidence`
#: a computed tuple instead of a hand-written one. Six sets answer, two 404, one 500, ten were
#: never listed: the realistic case, and the one that gives the board a gap analysis to do.
RECORD_SET_SCENARIO = "tests/fixtures/record_sets_sample.json"

#: The funnel's input. Twenty-four fields over three datasets, half of them under the
#: preregistered coverage floor, so stage 4 has something to reject *with a reason* — the first
#: of §33.2's four assertions is vacuous against a catalogue where nothing is ever rejected.
def catalogue_rows_for_slice(count: int = 24) -> list[dict[str, Any]]:
    """Field metadata in the platform's `/data-fields` row shape, half of it thin on coverage."""
    datasets = ("pv1", "fnd6", "news9")
    categories = ("Price Volume", "Fundamental", "News")
    return [
        {
            "id": f"fld_{index:04d}",
            "description": f"analyst revision breadth proxy {index}",
            "dataset": datasets[index % 3],
            "category": categories[index % 3],
            "type": "MATRIX" if index % 4 else "VECTOR",
            "coverage": 0.9 if index % 2 == 0 else 0.2,
            "turnover": 0.4,
        }
        for index in range(count)
    ]


def simulated_packets(database) -> tuple[Any, list[Any], str]:  # noqa: ANN001 - a tmp_path child
    """B7's half of the slice: reserve → multisim → poll → fan out → nineteen reads → two packets.

    Real `SimulationJobs`, real submission journal, real `RecordSetFetcher`, real `PacketBuilder`,
    real `SimStore` on disk. Doubled: B3's credentialed handle and the platform gateway — the two
    seams §33 forbids a test to cross. `ReadGateway` has no `session`, `headers` or `auth`
    attribute at all, so a module that reached for a credential fails here rather than in
    production (SEC-03).

    The builder is *wrapped*, not replaced. The packets handed back are the objects B7 built and
    stored, so the council below reviews B7's artefact rather than a second copy of it — which is
    the whole point of running this as a slice.
    """
    from core.simulation import jobs as job_kinds
    from core.simulation.contracts import PlatformResponse
    from core.simulation.multisim_client import parent_handle
    from core.simulation.sim_store import SimStore
    from tests import test_simulation_jobs as job_support
    from tests.b7_support import ReadGateway, progress

    scenario = json.loads(Path(RECORD_SET_SCENARIO).read_text(encoding="utf-8"))
    alphas = {"c1": "aAAA111", "c2": "aBBB222"}
    gateway = ReadGateway(
        progress("COMPLETE", children=list(alphas)),
        simulations={child: job_support.simulation(alpha) for child, alpha in alphas.items()},
        alphas={
            alpha: PlatformResponse(http_status=200, body_shape={"id": alpha})
            for alpha in alphas.values()
        },
        record_sets={
            (alpha, name): PlatformResponse(
                http_status=int(entry["http_status"]), body_shape=entry.get("body") or {}
            )
            for alpha in alphas.values()
            for name, entry in scenario["sets"].items()
        },
        index={
            alpha: PlatformResponse(http_status=200, body_shape=scenario["index"]["body"])
            for alpha in alphas.values()
        },
    )
    rig = job_support.build(
        gateway=gateway, submit=("SENT",), provenance=job_support.PREREG.get,
        store=SimStore(database),
    )
    built: list[Any] = []
    unwrapped = rig.jobs.builder.build

    def recording(**kwargs: Any) -> Any:
        outcome = unwrapped(**kwargs)
        built.append(outcome.packet)
        return outcome

    rig.jobs.builder.build = recording  # type: ignore[method-assign]
    rig.jobs.submit_batch({
        "hypothesis_version_id": "hv-1", "family_id": "fam-1",
        "configs": job_support.settings_for("close", "open"),
    })
    parent_id = parent_handle(
        idempotency_key=rig.key_for("close", "open"), attempt_ordinal=1
    )
    rig.queue.clear()
    rig.jobs.poll_parent({"parent_id": parent_id})
    rig.jobs.fetch_child(rig.queued(job_kinds.FETCH_CHILD)[0])
    for payload in rig.queued(job_kinds.FETCH_RECORD_SETS):
        rig.jobs.fetch_record_sets(payload)
    return rig, built, parent_id


def test_i32_the_whole_slice_runs_from_one_hypothesis_to_post_submission_tracking(
    tmp_path, store: B8Store
) -> None:
    """I-32 and `B8.md` §11.4: the acceptance demonstration, executed.

    Hypothesis → frozen preregistration → field funnel with reasons → candidates under the caps →
    G0 → Quartermaster reserve → one two-child multisim → poll → fan out → nineteen record-set
    reads → two immutable packets → nine-seat council on a frozen packet → G1–G4 → submission
    board with a nine-rung ladder and a gap analysis → the human's seven-field binding → the tag
    checklist → post-submission tracking, with the live UI provider reading the result.

    Real at every stage that has an implementation: B5's `PreregistrationStore`, B6's `Funnel`,
    `FieldCatalogue` and `SemanticScreener`, B7's `SimulationJobs`, `RecordSetFetcher` and
    `PacketBuilder`, and every B8 ledger against a real SQLite file. Doubled only at the two
    seams §33 forbids: the `/data-fields` pager and the platform gateway, neither of which is
    given a credential to hold.

    **§33.2 governs what this asserts.** §11.4 illustrates the funnel as `86,995 → ~15`; that is
    an illustration of a platform inventory on a particular day, so U-18 forbids pinning it. The
    four assertions are labelled `§33.2 (1)` … `§33.2 (4)` below: a non-empty result with a reason
    on every rejection, every stage hash reproducible, no stage dropping a field without recording
    why, and a candidate count inside the authorised caps.

    **One link in the chain is a fixture, and it is a gap in the code rather than in the test.**
    B8's gates take `gates.contracts.Evidence`, whose `Metrics` are the platform's IS figures. A
    B7 packet carries those figures in `facts["yearly_stats"]` under *the platform's own
    undocumented column names* (`packet_builder._facts` says so, citing `B7.md:309`), and nothing
    in this repository maps one to the other — no packet→`Metrics` adapter exists in `core/`. So
    the ladder's metrics come from §3.2's ladder fixture while the *packet* crosses the seam for
    real: `packet_hash` is what the council binds its seats to and what the gate ledger row cites,
    and both are asserted below against the hash B7 computed. The missing adapter is recorded in
    `docs/backend/B8_RESULTS.md`; inventing one here would have hidden it behind a green test.
    """
    from gui.alphaforge_ui.contracts import GlobalState
    from gui.alphaforge_ui.provider_adapter import LiveReadModelProvider
    from tests.test_b6_expanded_contracts import SCOPE, _make_harness

    # ---- 1. the human's hypothesis, frozen into a preregistration (real B5) ----
    hypothesis = "analyst revision breadth predicts drift in illiquid US names"
    harness = _make_harness(tmp_path, rows=catalogue_rows_for_slice())
    frozen = harness["prereg"]
    assert frozen.state == "FROZEN", "an unfrozen prereg may not start a funnel (F-20)"

    # ---- 2. the field funnel (real B6): seven stages against one pinned snapshot ----
    funnel = harness["funnel"]
    snapshot_id = harness["snapshot"].snapshot_id
    run = funnel.run(snapshot_id=snapshot_id, scope=SCOPE, prereg_id=frozen.preregistration_id,
                     hypothesis_text=hypothesis)
    pinned = {field.field_id for field in harness["catalogue"].all_fields(snapshot_id)}
    stages = harness["store"].stage_rows(run.run_id)
    rejections = harness["store"].rejection_rows(run.run_id)

    # §33.2 (1): a non-empty result, and a reason attached to every rejection.
    assert run.status == "COMPLETE" and run.stage_count == 7
    assert run.final_shortlist, "a funnel that shortlisted nothing has not been demonstrated"
    assert rejections, "no field was rejected, so 'every rejection has a reason' proves nothing"
    for row in rejections:
        assert row["reason_code"], f"{row['field_id']} was dropped with no reason code"
        assert row["citation"], f"{row['field_id']}'s reason cites nothing"
        assert row["detail"], f"{row['field_id']}'s reason has no detail to read"
    assert {row["reason_code"] for row in rejections} == {"LOW_COVERAGE"}

    # §33.2 (3): no stage dropped a field without recording why — twice over. Per stage, the
    # arithmetic has to close; across the run, every pinned field is either shortlisted or has a
    # rejection row. A stage that quietly filtered would break the first; a stage that dropped a
    # field between two stages would break the second.
    for row in stages:
        assert row["input_count"] - row["output_count"] == row["rejection_count"], dict(row)
    assert {row["field_id"] for row in rejections} | set(run.final_shortlist) == pinned

    # §33.2 (2): every stage hash is reproducible. Two ways, because `replay` and a second run
    # answer different questions: `replay` re-executes stages 1–6 against the *same* run and
    # raises `DeterminismViolation` on any mismatch, while a second run from scratch proves the
    # hashes are a function of the snapshot and the thresholds rather than of the run row.
    replayed = funnel.replay(run.run_id, hypothesis_text=hypothesis)
    assert replayed.run_hash == run.run_hash and replayed.status == "COMPLETE"
    second = funnel.run(snapshot_id=snapshot_id, scope=SCOPE, prereg_id=frozen.preregistration_id,
                       hypothesis_text=hypothesis)
    assert second.run_id != run.run_id
    assert set(second.final_shortlist) == set(run.final_shortlist)
    again = harness["store"].stage_rows(second.run_id)
    for first_row, next_row in zip(stages, again):
        assert first_row["stage"] == next_row["stage"]
        assert first_row["deterministic_hash"] == next_row["deterministic_hash"], first_row["name"]
    # Stage 7 is the exception and says so by being empty rather than by being absent: a model is
    # not a function of its prompt, so `Funnel.replay` reads its stored answer instead of asking
    # again, and a hash there would claim a reproducibility nobody has.
    deterministic = [row for row in stages if row["kind"] != "MODEL"]
    assert len(deterministic) == 6 and all(row["deterministic_hash"] for row in deterministic)
    assert [row["deterministic_hash"] for row in stages if row["kind"] == "MODEL"] == [""]

    # ---- 3. template candidates from the shortlist, inside the authorised caps (real B8) ----
    # §33.2 (4). §11.4's slice is two candidates; the caps are §5.8's, and the assertion is that
    # the count sits under them rather than that it equals two — a slice that enumerated one more
    # variant would still be a legal slice, and a slice that exceeded a cap would not.
    grid = {"decay": [4, 5, 6]}
    variants = enumerate_sweep("decay", prereg(grid))
    receipt = sweep_round(store, variants, authorised_at=ACTED_AT)
    tally = counts_for(store, VERSION)
    assert 0 < variants.count <= VARIANTS_PER_ROUND
    assert 0 < tally.candidates_used <= CANDIDATES_PER_VERSION
    assert receipt.round_ordinal <= ROUNDS_WITHOUT_REAUTH
    assert tally.rounds_recorded == tally.rounds_since_authorisation == 1

    # ---- 4. G0, then the Quartermaster reserve and the two-child multisim (real B7) ----
    rig, packets, parent_id = simulated_packets(tmp_path / "b7.sqlite3")
    assert rig.handle.reserved == [2], "one reservation for two children, through B3 (I2)"
    assert len(rig.handle.submitted) == 1, "one parent, not one submission per child"
    assert len(packets) == 2 and rig.store.counts()["ev_packet"] == 2
    assert rig.store.counts()["ev_record_set"] == 2 * 19
    packet = packets[0]
    assert packet.parent_id == parent_id and packet.alpha_id
    assert packet.simulation_path.value == "REMOTE_API" and packet.promotion_eligible is True
    # The gap analysis §11.4 asks for, computed rather than declared: the scenario answers six
    # sets, 404s two, 500s one and never lists ten, and `missing_evidence` is the difference.
    available = [
        ref.name for ref in packet.record_sets
        if ref.availability is RecordSetAvailability.AVAILABLE
    ]
    assert len(packet.record_sets) == 19 and len(available) == 6
    assert packet.missing_evidence and "coverage-by-industry" in packet.missing_evidence
    assert packet.derived["decision_sets_missing"]

    # ---- 5. the council: nine seats in parallel on B7's frozen packet (real B8) ----
    result = council_for(packet)
    assert result.state is CouncilState.ASSEMBLED
    assert result.quorum is QuorumVerdict.ADVISORY_CLEAR
    assert len(result.outcomes) == len(SEATS) == 9
    assert result.packet_hash == packet.packet_hash, (
        "the seam: a seat is bound to the hash B7 computed, not to a hash B8 recomputed"
    )
    council_receipt = record_council(store, result, created_at=DECIDED_AT)
    assert len(store.seat_outcomes(council_receipt.result_id)) == 9
    stored_council_row = stored_council(store, council_receipt.result_id)["council"]
    assert strip_prefix(str(stored_council_row["packet_hash"])) == packet.packet_hash

    # ---- 6. G1 → G2 → G3 → G4, and the ladder report the board renders ----
    # `packet_hash=` is threaded into the *evidence*, not just into `record_chain`'s keyword:
    # `gate_eval_row` prefers `evaluation.packet_hash` when the evaluation carries one, so a
    # chain built over the fixture's default hash would persist five rows citing a packet that
    # does not exist. Passing B7's hash here is what makes the chain traceable to its evidence.
    #
    # `max_weight` is nudged into the 8–10% band on purpose. §11.4's slice ends in a candidate
    # that is submittable *and* carries a mandatory OS warning, and the ladder fixture's default
    # sits just under 8% — a clean PASS, which would make the warning below unobservable.
    chain = chain_for(packet_hash=packet.packet_hash,
                     metrics=passing_metrics(max_weight=0.09))
    assert chain.blocked_at is None and len(chain.evaluations) == 5
    assert all(row.verdict is GateVerdict.PASS for row in chain.evaluations)
    chain_receipt = record_chain(store, chain, preregistration_id=frozen.preregistration_id,
                                packet_hash=packet.packet_hash, decided_at=DECIDED_AT)
    assert set(chain_receipt.written) == {gate.value for gate in GateName}
    assert chain_receipt.ladder is not None
    assert store.ladder_steps(chain_receipt.ladder.report_id)
    persisted = stored_chain(store, CANDIDATE)
    assert persisted["missing"] == [] and persisted["blocking"] == []
    assert [strip_prefix(str(row["packet_hash"])) for row in persisted["rows"]] == [
        packet.packet_hash
    ] * 5, "every gate row cites B7's packet, so a verdict can be traced to its evidence"

    # ---- 7. the judge's decision, journalled then acted (never the other way) ----
    decision = trial_decision(judge_trial(result, chain))
    journalled = decide(store, decision, decided_at=DECIDED_AT)
    assert journalled.state == "DECIDED"
    acted = act(store, journalled.journal_id, action_taken=decision.decision, acted_at=ACTED_AT)
    assert acted.state == "ACTED"
    history = journal_history(store, target_kind=decision.target_kind,
                              target_id=decision.target_id)
    assert [row["action_taken"] for row in history] == [decision.decision]

    # ---- 8. the submission board: nine rungs, the gap analysis, the 8-10% weight note ----
    board = build_board(CANDIDATE, chain.ladder, available_record_sets=available)
    assert board.ladder is chain.ladder and len(board.ladder.steps) == 9
    assert board.weight_band is WeightVerdict.WARN_OS and board.warns_os, (
        "§11.4's slice is the 8-10% band: a pass for IS status carrying a mandatory OS warning"
    )
    assert board.ladder.step(1).observed == 0.09, "step 1 observes the weight the band read"
    assert band_for(board.ladder.step(1).observed) is board.weight_band, (
        "U-4: the band comes from B2's one function, not from a second comparison on the board"
    )
    assert (board.ladder.weight_limit_os_mandatory <= 0.09
            < board.ladder.weight_limit_is_submission), "the report echoes both of its limits"
    # The gap analysis is about the six sets that answered, not the nineteen that were asked for.
    # It is one entry naming them together, because the remedy is one fetch and not thirteen.
    assert board.missing, "six available sets out of nineteen is a gap, not a clean board"
    absent = next(item for item in board.missing if "record set" in item.what)
    named = {word.strip() for word in absent.what.split(":", 1)[1].split(",")}
    assert named == set(RECORD_SET_NAMES) - set(available)
    assert named.isdisjoint(available), "a set that answered 200 may not be listed as missing"
    assert absent.blocks and absent.why, "E-5: named, with what it blocks and why"

    # ---- 9. the human's seven-field binding, and the tag checklist ----
    # `current` is the artefact as it is *now*, which in a slice is the artefact B7 built: the
    # packet hash is read back off the packet rather than restated, so a drift between what the
    # human approved and what the council read would surface here as a refusal.
    current = {
        "expression_hash": "sha256:" + "e1" * 32,
        "configuration_hash": "sha256:" + "c1" * 32,
        "rule_version": "B1-2026.08",
        "evidence_packet_hash": stored_hash(packet.packet_hash),
    }
    approval = bind_approval(HUMAN, CANDIDATE, approved_at=LATER, **current)
    record_approval(store, approval, recorded_at=LATER)
    assert validate_approval(approval, current) is None, "nothing moved, so nothing invalidates"
    holds = binding_now(store, approval, current)
    assert holds.valid and holds.changed == () and holds.unreadable == ()
    assert strip_prefix(store.approvals(CANDIDATE)[0]["evidence_packet_hash"]) == (
        packet.packet_hash
    ), "I4: what the human approved is the evidence the council read, by hash"

    checklist = build_tag_checklist(CANDIDATE, alpha_name=hypothesis, rationale=RATIONALE,
                                    issued_at=LATER)
    open_checklist(store, checklist, created_at=LATER)
    ticked = checklist
    for item in checklist.items:
        ticked = check_item(ticked, item.key, checked_by=HUMAN, checked_at=LATER)
    completed = record_checklist_completion(store, ticked, completed_by=HUMAN, completed_at=LATER)
    marked = complete_checklist(ticked, completed_by=HUMAN, completed_at=LATER)
    assert completed.complete and marked.complete and marked.completed_by == HUMAN

    # ---- 10. post-submission tracking: SUBMITTED → OS_TESTING, on platform evidence ----
    alpha_id = str(packet.alpha_id)
    for ordinal, (before, after) in enumerate((("UNKNOWN", "SUBMITTED"),
                                              ("SUBMITTED", "OS_TESTING")), 1):
        store.record_transition(alpha_id=alpha_id, from_state=before, to_state=after,
                                observed_at=f"2026-09-0{ordinal}T00:00:00+00:00",
                                evidence_kind="PLATFORM_LIST")
    store.record_submission_day(submission_date="2026-09-01", day_rule="ONE_PER_DAY",
                                rule_source="PLATFORM", submissions_used=1,
                                recorded_at="2026-09-01T02:00:00+00:00")
    assert [row["to_state"] for row in store.transitions(alpha_id)] == [
        "SUBMITTED", "OS_TESTING"
    ]

    # ---- 11. the UI, live on real read models (`B8.md` §11.4's closing clause) ----
    real = provider_for(store, delegates=delegates(), candidate_id=CANDIDATE, updated_at=LATER,
                        check=True)
    live = LiveReadModelProvider(real, candidate_id=CANDIDATE)
    assert live.state is GlobalState.LIVE and live.marker == ""
    assert {getattr(getattr(real, name)(), "mock_marker", "?") for name in PROTOCOL_METHODS} == {""}

    ui_board = real.submission_board(CANDIDATE)
    assert ui_board.candidate_id == CANDIDATE
    assert [row["name"] for row in ui_board.checks_in_order] == [gate.value for gate in GateName]
    assert len(ui_board.ladder_checks) == 9
    assert ui_board.ladder_checks[0]["metric"] == 0.09, (
        "rung 1 is `checkWeight`, and the weight the band read is on the screen as its metric"
    )
    assert ui_board.approval_state == "BOUND", "the fold saw APPROVAL_BOUND, so the screen says so"
    assert ui_board.human_review_state == "NEEDS HUMAN REVIEW", "I4's default survives a green run"
    assert live.result_rows()[0]["candidate_id"] == CANDIDATE
    assert LiveReadModelProvider(real).result_rows() == [], (
        "unnamed, the B2 default is a fixture id; an UNKNOWN row called `candidate-fixture-001` "
        "would be a candidate this store has never seen"
    )

    # Four fields the screen cannot fill, each an absence rather than a plausible value. All four
    # are recorded in `docs/backend/B8_RESULTS.md`; asserting them here is what keeps a later
    # "helpful" default from landing silently.
    assert ui_board.evidence_packet_hash == "UNKNOWN", (
        "no candidate event payload carries `packet_hash` — the gate and council *rows* do, and "
        "section 6 above asserts them, but the fold never sees it"
    )
    assert ui_board.weight_observed is None
    assert ui_board.weight_verdict is WeightVerdict.UNKNOWN, (
        "`LADDER_EVALUATED` carries `weight_band` and not `weight_observed`, and the DTO refuses a "
        "verdict without the observation behind it, so the WARN_OS the board computed is on the "
        "screen only as rung 1's metric"
    )
    assert ui_board.rule_version == "", "R-8: no B1 bundle was supplied, and empty refuses approval"
    assert ui_board.missing_evidence == [], (
        "the DTO's `missing_evidence` answers 'were gate evaluations supplied', not 'which record "
        "sets are absent'; the board's thirteen-set gap has no field on this screen"
    )

    # ---- what the slice does *not* claim ----
    # Not asserted: `86,995 → ~15` (U-18 — an inventory count, not a property), the two-candidate
    # figure (§33.2 (4) is a cap, not an equality), and any rendered widget (I-31's docstring says
    # why). Also not asserted: that the ladder's metrics came out of this packet — they came from
    # §3.2's ladder fixture, for the reason the docstring gives above.
    assert variants.count == 3 and len(board.ladder.steps) == 9
