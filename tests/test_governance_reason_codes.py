"""B5's refusal vocabulary: every distinguishable cause reports its own code.

`B5_EXPANDED.md` §6.3 requires "each producing a **distinct enum reason**" and §8.3 maps a
family budget's state to a `remedy`. Before this module existed, `Refusal.reason_code` and
`Refusal.remedy` were class defaults no call site set, so every refusal in the repository said
`BUDGET_EXHAUSTED` / `REQUEST_REAUTHORISATION` — including the two cases for which that is the
wrong answer. These tests are the difference, measured rather than asserted.

The control that matters is :func:`test_a_family_scoped_refusal_keeps_the_original_code`: the fix
had to *add* precision without renaming the case that was already right, because §10's
`BudgetRefused` event has always meant family scope.
"""
from __future__ import annotations

import sqlite3

import pytest

from core.governance import (
    INTERPRETABILITY_REASON_SENTENCES,
    AttemptLedger,
    BudgetGate,
    ExperimentStatistician,
    InterpretabilityReason,
    RefusalReason,
    Remedy,
)
from core.quartermaster.reservation_store import ReservationStore


def _gate(tmp_path, *, program_trial_budget: int = 100) -> BudgetGate:
    return BudgetGate(tmp_path / "gov.db", program_trial_budget=program_trial_budget)


def test_a_family_scoped_refusal_keeps_the_original_code(tmp_path) -> None:
    """The family's own allocation is spent: `BUDGET_EXHAUSTED`, re-authorisation is the remedy.

    Unchanged behaviour, pinned here as well as in `tests/test_budget_gate.py`, because the risk
    in adding codes is that the case which was already correct acquires a new name and every
    caller reading the old one silently stops matching.
    """
    gate = _gate(tmp_path)
    gate.register_family("f", program_id="p", trial_budget=2)
    assert gate.reserve("f", 2).allowed is True

    refusal = gate.reserve("f", 1)

    assert refusal.allowed is False
    assert refusal.reason_code == RefusalReason.BUDGET_EXHAUSTED.value
    assert refusal.remedy == Remedy.REQUEST_REAUTHORISATION.value
    assert [event["event_type"] for event in gate.events(family_id="f")].count("BudgetRefused") == 1


def test_a_program_scoped_refusal_says_so_while_the_family_still_has_trials(tmp_path) -> None:
    """The program ceiling binds and the family is untouched, so the code names the program.

    Two families of 40 under a program of 50. The second family asks for the 40 it was allocated
    and is refused with all 40 still available to it — the constraint is somewhere else. Reported
    as plain `BUDGET_EXHAUSTED` this sends an operator to re-authorise a family that is not the
    problem; they raise the wrong ceiling and are refused again on the next attempt.
    """
    gate = _gate(tmp_path, program_trial_budget=50)
    gate.register_family("a", program_id="p", trial_budget=40)
    gate.register_family("b", program_id="p", trial_budget=40)
    assert gate.reserve("a", 40).allowed is True

    refusal = gate.reserve("b", 40)

    assert refusal.allowed is False
    assert refusal.reason_code == RefusalReason.PROGRAM_BUDGET_EXHAUSTED.value
    assert refusal.family_remaining == 40
    assert refusal.program_remaining == 10
    assert [event["event_type"] for event in gate.events(family_id="b")].count(
        "ProgramBudgetExhausted"
    ) == 1


def _overspent_by_b3(tmp_path, *, allocated: int = 2, remote_attempts: int = 3) -> BudgetGate:
    """A family whose ledger holds more attempts than it was ever allocated.

    This is the one mechanism in the repository that produces `available < 0`, and it is not a
    hypothetical: `record_attempt` refuses past the allocation (`BudgetExhausted`), so B5 cannot
    overspend itself. `_sync_quartermaster_attempts` imports B3's `qm_attempt_ledger` rows into
    `gov_attempt_ledger` with `consumed=1` and **no budget check at all** — B3 owns remote quota
    and reserves against the platform, not against B5's statistical allocation. When the two
    disagree the import wins, silently, and the next read is negative. Both `state()` and
    `reserve()` call the import, so the corruption is visible on whichever the caller reaches
    first, which is why the two tests below assert on the same fixture.

    Rows are written with SQL rather than through `Quartermaster.submit`, matching
    `tests/test_attempt_ledger.py`, because the real writer needs a scripted HTTP seam and the
    column tuple is what this test is about.
    """
    quartermaster_db = tmp_path / "qm.db"
    ReservationStore(quartermaster_db)
    connection = sqlite3.connect(quartermaster_db)
    try:
        for index in range(remote_attempts):
            connection.execute(
                "INSERT INTO qm_attempt_ledger VALUES(?,?,?,?,?,?,?,?)",
                (
                    f"qm-{index}", f"key-{index}", "v1", "f", "SUBMITTED", 1,
                    "REMOTE_API", "2026-08-01T00:00:00+00:00",
                ),
            )
        connection.commit()
    finally:
        connection.close()
    gate = BudgetGate(
        tmp_path / "gov.db",
        program_trial_budget=100,
        quartermaster_db_path=quartermaster_db,
    )
    gate.register_family("f", program_id="p", trial_budget=allocated)
    return gate


def test_a_negative_remainder_is_corrupt_and_offers_no_remedy(tmp_path) -> None:
    """§8.3: "`available < 0` must be loud." More budget on top of bad arithmetic is not a remedy.

    Three imported attempts against an allocation of two puts the family at `-1`. The refusal that
    follows used to advise re-authorisation, which would have granted trials on top of a ledger
    that disagrees with its own allocation — and left the disagreement in place to be re-discovered
    at the new ceiling. `remedy=NONE` is §8.3's answer and a human reconciles the two ledgers.
    """
    gate = _overspent_by_b3(tmp_path)

    refusal = gate.reserve("f", 1)

    assert refusal.allowed is False
    assert refusal.reason_code == RefusalReason.BUDGET_STATE_CORRUPT.value
    assert refusal.remedy == Remedy.NONE.value
    # The clamp stays on the *reported* remainder — a negative number on an operator's screen is
    # not an improvement — and the corruption travels in the code instead of being lost with it.
    assert refusal.family_remaining == 0
    assert [event["event_type"] for event in gate.events(family_id="f")].count(
        "BudgetStateCorrupt"
    ) == 1


def test_the_corrupt_state_is_visible_without_asking_for_a_reservation(tmp_path) -> None:
    """`state()` already reported `over_budget`; this pins that the two agree on the same family.

    Two surfaces disagreeing about whether a budget is sound is worse than either being wrong,
    because whichever one a reviewer happens to read becomes the answer. `state()` had the
    arithmetic right and no test; `reserve()` had it right and reported the wrong cause.
    """
    gate = _overspent_by_b3(tmp_path)

    state = gate.state("f")

    assert (state.allocated, state.consumed) == (2, 3)
    assert state.status == "over_budget"
    assert state.remaining == 0
    assert gate.reserve("f", 1).reason_code == RefusalReason.BUDGET_STATE_CORRUPT.value


def test_a_family_whose_own_ledger_is_full_is_exhausted_and_not_corrupt(tmp_path) -> None:
    """The boundary: `available == 0` is a spent budget, not a broken one.

    Off-by-one here is the whole difference between "ask for more trials" and "stop and reconcile
    two ledgers", so the case one row below corruption is pinned explicitly.
    """
    gate = _overspent_by_b3(tmp_path, allocated=3, remote_attempts=3)

    refusal = gate.reserve("f", 1)

    assert gate.state("f").status == "exhausted"
    assert refusal.reason_code == RefusalReason.BUDGET_EXHAUSTED.value
    assert refusal.remedy == Remedy.REQUEST_REAUTHORISATION.value


def test_an_unregistered_family_raises_instead_of_refusing_with_no_remedy(tmp_path) -> None:
    """§8.3 gives `UNALLOCATED` "refuse, `remedy=NONE`"; the code raises `KeyError`. Deliberate.

    Turning an unknown `family_id` into a `Refusal` is the one change this session's work argues
    against: a mistyped family would then be indistinguishable from a real budget state, and a
    caller reading `remedy=NONE` would conclude a human must reconcile a ledger that does not
    exist. `KeyError` names the actual fault — the family was never registered — and every caller
    in `core/runtime/` already handles it that way.

    Pinned, not fixed. Recorded in `docs/DOC_CODE_RECONCILIATION.md`.
    """
    gate = _gate(tmp_path)

    with pytest.raises(KeyError):
        gate.reserve("never-registered", 1)


def test_fork_family_is_defined_and_has_no_emitter(tmp_path) -> None:
    """§8.3's `CLOSED` state and its `FORK_FAMILY` remedy are unimplemented, and this says so.

    A family is never closed anywhere in `core/`: `register_family` and `reauthorize` are the only
    writers of an allocation, and neither has a terminal state. `FORK_FAMILY` is kept as a member
    because §8.3 is the contract and a remedy silently missing from the enum reads as a remedy that
    does not exist; the absence belongs in a test, where implementing the state will fail it.

    Recorded in `docs/DOC_CODE_RECONCILIATION.md`.
    """
    assert Remedy.FORK_FAMILY.value == "FORK_FAMILY"
    gate = _gate(tmp_path)
    gate.register_family("f", program_id="p", trial_budget=1)
    assert gate.reserve("f", 1).allowed is True

    refusal = gate.reserve("f", 1)

    assert refusal.remedy != Remedy.FORK_FAMILY.value


def test_every_interpretability_reason_has_a_sentence() -> None:
    """A member without a sentence is a `KeyError` on the first refusal, not an empty verdict.

    The mapping is keyed by the enum precisely so that adding a code and forgetting its wording
    fails here rather than in a council seat's reasoning, where an empty string reads as "no
    objection".
    """
    missing = [
        item.name for item in InterpretabilityReason if item not in INTERPRETABILITY_REASON_SENTENCES
    ]
    assert missing == []
    assert all(text.strip() for text in INTERPRETABILITY_REASON_SENTENCES.values())


def test_the_verdict_pairs_each_sentence_with_its_code(tmp_path) -> None:
    """`reasons` and `reason_codes` are the same refusals in the same order.

    A verdict with three sentences and two codes would let a caller branch on the wrong one. The
    empty family is the useful fixture here: it fails DSR and PBO for two genuinely different
    reasons, so the pairing is tested on a case with more than one entry.
    """
    gate = _gate(tmp_path)
    gate.register_family("f", program_id="p", trial_budget=10)
    ledger = AttemptLedger(tmp_path / "gov.db")

    verdict = ExperimentStatistician(ledger, gate).evaluate("f", pnl_observation_count=0)

    assert verdict.interpretable is False
    assert len(verdict.reasons) == len(verdict.reason_codes)
    assert verdict.reason_codes == (
        InterpretabilityReason.TRIALS_BELOW_DSR_MINIMUM.value,
        InterpretabilityReason.PNL_TOO_SHORT_FOR_CSCV.value,
    )
    assert verdict.reasons == tuple(
        INTERPRETABILITY_REASON_SENTENCES[InterpretabilityReason(code)]
        for code in verdict.reason_codes
    )


def test_an_interpretable_family_reports_no_codes_at_all(tmp_path) -> None:
    """The positive case, so the codes cannot be mistaken for something always populated."""
    gate = _gate(tmp_path)
    gate.register_family("f", program_id="p", trial_budget=10)
    ledger = AttemptLedger(tmp_path / "gov.db")
    for index in range(2):
        ledger.record_local_screen("f", f"hash-{index}", budget_gate=gate)

    verdict = ExperimentStatistician(ledger, gate).evaluate("f", pnl_observation_count=4)

    assert verdict.interpretable is True
    assert verdict.reason_codes == ()
    assert verdict.reasons == ()


@pytest.mark.parametrize(
    "code",
    [
        InterpretabilityReason.DSR_MINIMUM_UNCONFIGURED,
        InterpretabilityReason.PBO_MINIMUM_UNKNOWN,
        InterpretabilityReason.ALPHA_UNCONFIGURED,
        InterpretabilityReason.LEDGER_SOURCES_DISAGREE,
    ],
)
def test_four_declared_reasons_are_defined_and_deliberately_never_emitted(code, tmp_path) -> None:
    """§6.3 declares ten conditions; `evaluate` can determine six of them.

    This is an *absence* test, and it is here rather than in a document because the day somebody
    implements one of these four it must fail and say so. Each needs something the repository does
    not compute: a configured DSR minimum and PBO threshold (§1.4 — the point of those two codes is
    that "unknown" is not "passed", but nothing in `core/` configures either), a per-trial alpha on
    the family, and a cross-source comparison that `AttemptLedger.count` currently resolves by
    de-duplicating in favour of the governance rows. Inventing any of those conditions here would
    change whether real evidence counts as interpretable, which is a research-policy call.

    Recorded in `docs/DOC_CODE_RECONCILIATION.md`.
    """
    gate = _gate(tmp_path)
    gate.register_family("f", program_id="p", trial_budget=10)
    ledger = AttemptLedger(tmp_path / "gov.db")

    verdict = ExperimentStatistician(ledger, gate).evaluate("f", pnl_observation_count=0)

    assert code in INTERPRETABILITY_REASON_SENTENCES
    assert code.value not in verdict.reason_codes
