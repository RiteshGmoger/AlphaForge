"""§5.7: journal the decision, act outside the transaction, then record what was done.

The Judge emitting a decision and the control plane carrying it out are two steps, and a crash can
land between them. Without a journal that crash produces one of two bad outcomes — a decision nobody
can find, or an action performed twice — and which one you get depends on the order the two writes
happened to be in. So the order is fixed here and enforced by the signature:

```
txn 1  record_decision(...)                       commit
       -- outside any transaction --
       the control plane acts
txn 2  mark_acted(..., action, idempotent)         commit
```

Three properties this module exists to hold, each of which is easy to lose:

- **The actor demands the receipt.** `act` refuses a `journal_id` with no `DECIDED` row behind it
  (`DecisionUnjournalled`). Without that refusal the ordering is a convention, and a convention is
  what the next caller in a hurry does not follow.
- **A restart re-presents; it does not re-execute.** `pending_decisions` splits the
  `DECIDED`-not-`ACTED` rows into the ones a machine may safely retry and the ones a human must
  confirm, and `IDEMPOTENT_ACTIONS` is an allow-list. An action this module does not recognise is
  *not* idempotent — the safe default for an unknown side effect is that it already happened.
- **Nothing here cancels anything.** There is no queue import, no slot manager, no scheduler. §5.1's
  "the Judge emits a decision; it never cancels jobs itself" survives because the journal gives the
  control plane a record to act from and no mechanism to act with.

Kept out of `core/judges/__init__.py` on purpose, exactly as `council_ledger` is kept out of
`core/council`. A caller that persists a decision names this module in its import line, where a
reviewer sees it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Mapping, Sequence

from .contracts import Decision
from .errors import DecisionUnjournalled
from .severity import Severity

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "IDEMPOTENT_ACTIONS",
    "NON_IDEMPOTENT_ACTIONS",
    "DecisionReceipt",
    "PendingDecisions",
    "act",
    "carry_out",
    "decide",
    "is_idempotent",
    "journal_history",
    "pending_decisions",
    "supersede",
]

#: Actions a restart may repeat without asking. §21's list, and no longer: pausing something already
#: paused is a no-op, and freezing a frozen budget is a no-op. Both are *state assertions* rather
#: than transitions, which is the property that makes them safe to replay.
IDEMPOTENT_ACTIONS: frozenset[str] = frozenset(
    {
        "PAUSE_HYPOTHESIS",
        "FREEZE_BUDGET",
        "BAR_SWEEP",
        "PRESENT_TO_HUMAN",
        "RECORD_ONLY",
        "MARK_FOR_REVIEW",
    }
)

#: Actions a restart must never repeat, named rather than merely absent. §21: cancelling jobs is not
#: idempotent, and neither is releasing a slot or pausing a queue — each one changes something a
#: second caller cannot un-change, and the second call is indistinguishable from the first.
#:
#: Listed explicitly so `is_idempotent` can tell "we know this is unsafe" from "we have never heard
#: of this", and so a test can assert the two sets do not overlap.
NON_IDEMPOTENT_ACTIONS: frozenset[str] = frozenset(
    {
        "CANCEL_JOBS",
        "RELEASE_SLOT",
        "PAUSE_QUEUE",
        "REQUEUE_JOB",
        "ROTATE_CREDENTIAL",
        "SUBMIT",
    }
)


def is_idempotent(action: str) -> bool:
    """Whether ``action`` may be replayed after a crash.

    `False` for anything unrecognised, which is the only defensible default: an action this module
    has never heard of has unknown side effects, and the recovery path that assumes an unknown action
    is safe to repeat is the one that cancels a batch of jobs twice.
    """
    return str(action) in IDEMPOTENT_ACTIONS


@dataclass(frozen=True)
class DecisionReceipt:
    """What journalling one decision did.

    ``written`` is `False` on a replay — the same decision, from the same inputs, hashing to the same
    `journal_id`. ``acted`` is `False` until the second transaction lands, and the gap between the
    two is the window §5.7 exists to make visible rather than to close.
    """

    journal_id: str
    written: bool
    state: str
    decision: str
    severity: str
    acted: bool = False
    action_taken: str | None = None


# ---------------------------------------------------------------------------
# Transaction 1.
# ---------------------------------------------------------------------------

def decide(store: "B8Store", decision: Decision, *, decided_at: str) -> DecisionReceipt:
    """Write the `DECIDED` row. Nothing has happened in the world yet, and that is the point.

    Returns a receipt whose ``written`` is `False` when the row already existed. A replay here is the
    normal shape of a retried commit: `Decision.journal_id` is derived from the target, the word, the
    severity and the inputs' hash, so the same judgement recorded twice is one row.
    """
    written = store.record_decision(**decision.as_row(), decided_at=decided_at)
    return DecisionReceipt(
        journal_id=decision.journal_id,
        written=written,
        state="DECIDED",
        decision=decision.decision,
        severity=Severity(decision.severity).value,
    )


# ---------------------------------------------------------------------------
# Transaction 2.
# ---------------------------------------------------------------------------

def act(
    store: "B8Store",
    journal_id: str,
    *,
    action_taken: str,
    acted_at: str,
    idempotent: bool | None = None,
) -> DecisionReceipt:
    """Record what the control plane did, for a decision that was journalled first.

    Refuses a `journal_id` with no `DECIDED` row (`DecisionUnjournalled`). That refusal is what turns
    §5.7's ordering from a convention into a mechanism: the actor cannot record an action it never had
    permission to take, so the only way to get an action into the record is to have decided first.

    ``idempotent`` defaults to `is_idempotent(action_taken)` rather than to `False`, so the allow-list
    is the single source of that judgement. A caller may override it — a bespoke action can be proven
    idempotent — but doing so is visible at the call site.
    """
    entry = store.journal_entry(journal_id)
    if entry is None:
        raise DecisionUnjournalled(
            "there is no journalled decision behind this action; §5.7 is journal-then-act",
            reason_code="DECISION_UNJOURNALLED",
            journal_id=str(journal_id),
            action_taken=str(action_taken),
        )
    safe = is_idempotent(action_taken) if idempotent is None else bool(idempotent)
    written = store.mark_acted(
        journal_id=journal_id,
        action_taken=action_taken,
        action_idempotent=safe,
        acted_at=acted_at,
    )
    return DecisionReceipt(
        journal_id=str(journal_id),
        written=written,
        state="ACTED",
        decision=str(entry["decision"]),
        severity=str(entry["severity"]),
        acted=True,
        action_taken=str(action_taken),
    )


def carry_out(
    store: "B8Store",
    decision: Decision,
    control_plane: Callable[[Decision], str],
    *,
    decided_at: str,
    acted_at: str,
) -> DecisionReceipt:
    """§5.7's whole sequence, in the only order it may happen in.

    ``control_plane`` is called **between** the two transactions, with neither open. That is not a
    tolerated gap — it is the design. An action performed inside the journal's transaction would be
    rolled back by a failure in the commit while remaining done in the world, which is the one
    inconsistency no amount of retrying can repair.

    The callable returns the action it performed, as a word. A control plane that returned nothing
    would leave §5.7's second `CHECK` — `state <> 'ACTED' OR action_taken IS NOT NULL` — to reject the
    write, after the action had already happened.
    """
    decide(store, decision, decided_at=decided_at)
    action_taken = str(control_plane(decision) or "").strip()
    if not action_taken:
        raise ValueError(
            "the control plane must name what it did; an unnamed action journals as an ACTED row "
            "nobody can audit"
        )
    return act(store, decision.journal_id, action_taken=action_taken, acted_at=acted_at)


def supersede(
    store: "B8Store", *, journal_id: str, superseded_by: str, superseded_at: str
) -> bool:
    """Replace an earlier decision without deleting it (§8.3).

    Only a `DECIDED` row may be superseded; the store enforces that. An `ACTED` row describes
    something that already happened in the world, and superseding it would claim the action was
    reconsidered when what actually needs recording is a *new* decision about its consequences.
    """
    return store.supersede_decision(
        journal_id=journal_id, superseded_by=superseded_by, superseded_at=superseded_at
    )


# ---------------------------------------------------------------------------
# Recovery. §24 step 5: re-present, never re-execute.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PendingDecisions:
    """The `DECIDED`-not-`ACTED` rows, split by whether a machine may touch them.

    Two lists rather than one with a flag, because the two are read by different things: ``for_human``
    goes to §36.15's owner as a queue, and ``replayable`` goes to a recovery routine. A single list
    with a boolean is a single list somebody iterates without checking the boolean.

    §25 calls `DECIDED`-not-`ACTED` B8's most dangerous unknown, and the reason is in the name of the
    first field: it is the only state where the world outside the database may already have changed.
    """

    rows: tuple[Mapping[str, Any], ...] = ()
    replayable: tuple[Mapping[str, Any], ...] = ()
    for_human: tuple[Mapping[str, Any], ...] = ()

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def needs_a_human(self) -> bool:
        return bool(self.for_human)


def pending_decisions(
    store: "B8Store", *, proven_idempotent: Sequence[str] = ()
) -> PendingDecisions:
    """§24 step 5's reconciliation list, classified but not acted on.

    A pending row carries no ``action_taken`` — the column is `NULL` until the second transaction — so
    the action a restart *would* perform is not in the row. It has to come from the decision word, and
    `_intended_action` is the mapping. Where that mapping is uncertain the row goes to a human, which
    is why the classification is a lookup with no fallback into `replayable`.

    ``proven_idempotent`` lets a deployment add its own actions to the safe set. §5.7 allows exactly
    that — "unless the action is idempotent and proven so" — and requiring it at the call site keeps
    the proof next to the claim.
    """
    safe = set(IDEMPOTENT_ACTIONS) | {str(name) for name in proven_idempotent}
    rows = tuple(store.pending_actions())
    replayable = tuple(row for row in rows if _intended_action(row) in safe)
    for_human = tuple(row for row in rows if _intended_action(row) not in safe)
    return PendingDecisions(rows=rows, replayable=replayable, for_human=for_human)


#: What each decision word asks the control plane to do. `KEEP` and `CONFIRM` map to
#: `PRESENT_TO_HUMAN` because that is literally all they authorise (I4); `REJECT` and `UNRESOLVED` map
#: to record-and-review rather than to anything that touches a queue.
#:
#: A word absent from this table has no intended action, and `_intended_action` returns the word
#: itself — which will not be in `IDEMPOTENT_ACTIONS`, so the row goes to a human. That is the correct
#: failure direction for an unrecognised decision.
INTENDED_ACTIONS: Mapping[str, str] = {
    "KEEP": "PRESENT_TO_HUMAN",
    "CONFIRM": "PRESENT_TO_HUMAN",
    "REJECT": "RECORD_ONLY",
    "UNRESOLVED": "MARK_FOR_REVIEW",
    "CONTINUE": "RECORD_ONLY",
    "NARROW": "RECORD_ONLY",
    "SWEEP": "RECORD_ONLY",
    "PAUSE": "PAUSE_HYPOTHESIS",
    "KILL": "FREEZE_BUDGET",
}


def _intended_action(row: Mapping[str, Any]) -> str:
    word = str(row.get("decision", ""))
    return INTENDED_ACTIONS.get(word, word)


def journal_history(
    store: "B8Store", *, target_kind: str, target_id: str
) -> list[dict[str, Any]]:
    """One target's decisions, oldest first, superseded rows included.

    Superseded rows are kept because the journal records what was *decided*, not what is currently
    believed. "Why did this run twice" is answerable only from the version that was later replaced.
    """
    return store.journal_for(target_kind=target_kind, target_id=target_id)
