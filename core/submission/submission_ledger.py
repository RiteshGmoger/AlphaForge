"""§7.4 rows 11-12: the only module in `core/submission` that touches a store or a clock.

Everything else in this package is arithmetic and text over values. This is the seam, and it is
a separate file for the same reason `gate_ledger`, `council_ledger` and `strategy_ledger` are: a
reviewer reading an import line can tell whether a caller merely built a board or wrote a row
that can never be deleted.

What it holds that the pure modules cannot:

- **`recorded_at` arrives as an argument.** `Approval.approved_at` is the *human's* clock — when
  a person approved — and `recorded_at` is the *writer's*. Both go in the row, and the pair is
  what makes a row recorded three hours after it was approved visible rather than plausible.
- **Replay is reported, not hidden.** `record_approval` returns `written=False` when the hash was
  already there. §6.5 makes the hash the primary key, so the same seven values bound twice are
  one row and the second call is a retry (E-36). Reporting that as a new approval would make an
  idempotent retry look like a second person signing.
- **A withdrawal is a second write, never an update.** `record_withdrawal` calls the store's own
  `withdraw_approval`, which is `bind_approval` with `kind="WITHDRAWAL"` and a `supersedes_hash`.
  §18: nobody may delete an approval, so there is no delete here to call.
- **`binding_now` is the only function that answers "does this still bind?" against a store.**
  It reads `live_approval` on all four of candidate, expression, configuration and rule version —
  the store's match, not a re-implementation — and then hands the row to `approval.revalidate` so
  the *reason* comes from one place. A second comparison here would eventually disagree with the
  one the board renders.

There is no `submit`, no `submit_and_record`, and nothing here takes a provider or an HTTP
client. §9.6: "There is no `submit()` in B8. Not disabled, not gated, not behind a flag. Absent."
The store this module writes to has no alpha-submission table for it to write to either.

Deliberately **not** re-exported from `core/submission/__init__.py`, following `gate_ledger`,
`council_ledger`, `decision_journal`, `sweep_ledger` and `strategy_ledger`.
`from core.submission import record_approval` raises `ImportError`, and a test asserts it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from .approval import revalidate
from .contracts import Approval, BindingCheck, Checklist
from .errors import ApprovalIncomplete
from .tag_checklist import complete_checklist

if TYPE_CHECKING:  # pragma: no cover - import cycle avoidance only
    from ..b8_store import B8Store

__all__ = [
    "ApprovalReceipt",
    "ChecklistReceipt",
    "approvals_for",
    "binding_now",
    "open_checklist",
    "record_approval",
    "record_checklist_completion",
    "record_withdrawal",
    "stored_checklist",
]


@dataclass(frozen=True)
class ApprovalReceipt:
    """What recording one approval did.

    ``written`` is `False` on a replay — the same seven values, the same hash, one row (E-36).
    ``kind`` is carried so a caller looping over receipts can tell an approval from a withdrawal
    without re-reading the store, which matters for E-37's double decommission/reinstate: four
    rows, and the caller has to be able to say which four.
    """

    approval_hash: str
    written: bool
    candidate_id: str
    kind: str
    supersedes_hash: str | None = None

    @property
    def replayed(self) -> bool:
        return not self.written

    @property
    def withdrawal(self) -> bool:
        return str(self.kind).upper() == "WITHDRAWAL"


@dataclass(frozen=True)
class ChecklistReceipt:
    """What opening or completing one checklist did.

    ``written`` is `False` on a replay, and both operations can replay for the same reason: the
    `checklist_id` is a digest over the candidate and the `(key, instruction)` pairs, so
    re-issuing the same procedure for the same candidate collapses onto one row (§22) and a
    *changed* procedure gets its own. A second completion of an already-completed checklist is
    also a replay rather than an error — `trg_tag_checklist_complete_immutable` means the first
    completion is the only one there will ever be.
    """

    checklist_id: str
    candidate_id: str
    written: bool
    complete: bool
    unchecked_count: int

    @property
    def replayed(self) -> bool:
        return not self.written


def record_approval(
    store: "B8Store", approval: Approval, *, recorded_at: str
) -> ApprovalReceipt:
    """Write one `Approval` to `sb_approval`. The hash is the store's, not this module's.

    ``recorded_at`` is keyword-only and required: it is the writer's clock, the pure layer has
    none, and defaulting it here would put a timestamp on the row that this module invented.

    A `WITHDRAWAL` passed here is routed to `record_withdrawal`, so the two paths cannot diverge
    on which store method gets called for which kind.
    """
    if approval.withdrawal:
        return record_withdrawal(store, approval, recorded_at=recorded_at)
    stored_hash, written = store.bind_approval(
        fields=approval.fields, recorded_at=str(recorded_at), kind="APPROVAL"
    )
    return ApprovalReceipt(
        approval_hash=str(stored_hash),
        written=bool(written),
        candidate_id=str(approval.candidate_id),
        kind="APPROVAL",
    )


def record_withdrawal(
    store: "B8Store", withdrawal: Approval, *, recorded_at: str
) -> ApprovalReceipt:
    """Write a `WITHDRAWAL` row naming the approval it supersedes (§7.2).

    ``withdrawal.supersedes_hash`` is required: a withdrawal that names nothing is a row nobody
    can act on, and §18's "delete an approval — nobody" only holds if the replacement says what
    it replaced. Built by `approval.withdraw_approval`, which sets it.
    """
    if not str(withdrawal.supersedes_hash or "").strip():
        raise ApprovalIncomplete(
            "a withdrawal names the approval it withdraws; §18 says nobody may delete an "
            "approval, and a withdrawal with no supersedes_hash is a row nobody can act on",
            reason_code="APPROVAL_INCOMPLETE",
            missing="supersedes_hash",
            candidate_id=str(withdrawal.candidate_id),
        )
    stored_hash, written = store.withdraw_approval(
        fields=withdrawal.fields,
        supersedes_hash=str(withdrawal.supersedes_hash),
        recorded_at=str(recorded_at),
    )
    return ApprovalReceipt(
        approval_hash=str(stored_hash),
        written=bool(written),
        candidate_id=str(withdrawal.candidate_id),
        kind="WITHDRAWAL",
        supersedes_hash=str(withdrawal.supersedes_hash),
    )


def approvals_for(store: "B8Store", candidate_id: str) -> list[dict[str, Any]]:
    """Every approval row for one candidate, oldest first. Withdrawals are in here too (§22)."""
    return store.approvals(str(candidate_id))


def binding_now(
    store: "B8Store",
    approval: Approval,
    current: Mapping[str, Any] | Any = None,
) -> BindingCheck:
    """Does this approval still bind, according to the store *and* §10.3's comparison?

    Two questions, both asked, because they fail differently. The store's `live_approval` matches
    on all four of candidate, expression, configuration and rule version and lets a `WITHDRAWAL`
    win regardless of clock order; that answers "is there a live row". `approval.revalidate`
    answers "do the values still match", and it is what produces the reason a human reads.

    ``current`` is the artefact as it is now. When it is `None` the approval's own values are
    used, which makes this a pure store check: the result then says whether a live row exists,
    and reports every field as unchanged because nothing was offered to compare against.
    """
    live = store.live_approval(
        candidate_id=str(approval.candidate_id),
        expression_hash=str(approval.expression_hash),
        configuration_hash=str(approval.configuration_hash),
        rule_version=str(approval.rule_version),
    )
    superseded = tuple(
        str(row.get("approval_hash", ""))
        for row in store.approvals(str(approval.candidate_id))
        if str(row.get("kind", "")).upper() == "WITHDRAWAL"
        and str(row.get("supersedes_hash", "")) == approval.approval_hash
    )
    withdrawn = bool(superseded) or (
        live is not None and str(live.get("kind", "")).upper() == "WITHDRAWAL"
    )
    check = revalidate(
        approval,
        approval.fields if current is None else current,
        withdrawn=withdrawn,
    )
    if live is not None and not withdrawn:
        return check
    reasons: tuple[str, ...] = ()
    if superseded:
        reasons += (
            "withdrawn by " + ", ".join(superseded)
            + "; §7.2 records a withdrawal as a new row, so the approval it withdraws is still "
            "in sb_approval and still does not bind",
        )
    elif live is None:
        reasons += (
            "no live approval row matches this candidate's expression, configuration and rule "
            "version; an approval that is not in the store does not bind however valid its "
            "values are",
        )
    return BindingCheck(
        approval_hash=check.approval_hash,
        valid=False,
        changed=check.changed,
        unreadable=check.unreadable,
        reasons=reasons + check.reasons,
        withdrawn=withdrawn,
    )


def open_checklist(
    store: "B8Store", checklist: Checklist, *, created_at: str
) -> ChecklistReceipt:
    """Open a tag checklist row with every item as the pure layer built it.

    ``created_at`` is the writer's clock. `Checklist.issued_at` is separate and may differ: one
    is when the procedure was produced for a human, the other when a row was written, and a
    checklist issued in a UI and persisted a minute later says both.
    """
    written = bool(
        store.open_tag_checklist(
            checklist_id=checklist.checklist_id,
            candidate_id=str(checklist.candidate_id),
            items=_items(checklist),
            created_at=str(created_at),
        )
    )
    return ChecklistReceipt(
        checklist_id=checklist.checklist_id,
        candidate_id=str(checklist.candidate_id),
        written=written,
        complete=checklist.complete,
        unchecked_count=checklist.unchecked_count,
    )


def record_checklist_completion(
    store: "B8Store", checklist: Checklist, *, completed_by: str, completed_at: str
) -> ChecklistReceipt:
    """Mark a stored checklist complete, refusing what §18 refuses before the row is attempted.

    `complete_checklist` runs first, so an unticked item or a blank `completed_by` raises
    `ChecklistIncomplete` here rather than arriving at `sb_tag_checklist`'s `CHECK` as an
    `IntegrityError`. Both refusals exist and that is deliberate (§7.2): the application check is
    the one a refactor removes, the trigger is the one that survives it.
    """
    completed = complete_checklist(
        checklist, completed_by=completed_by, completed_at=completed_at
    )
    written = bool(
        store.complete_tag_checklist(
            checklist_id=completed.checklist_id,
            items=_items(completed),
            completed_by=str(completed.completed_by),
            completed_at=str(completed.completed_at),
        )
    )
    return ChecklistReceipt(
        checklist_id=completed.checklist_id,
        candidate_id=str(completed.candidate_id),
        written=written,
        complete=True,
        unchecked_count=0,
    )


def stored_checklist(store: "B8Store", checklist_id: str) -> dict[str, Any] | None:
    """One stored checklist row, or `None`. The items come back as the stored JSON."""
    return store.checklist(str(checklist_id))


def _items(checklist: Checklist) -> list[Mapping[str, Any]]:
    """The item rows, which is what `sb_tag_checklist.items_json` is serialised from.

    Row dicts rather than pre-serialised JSON: the store owns the serialisation (`_json`), and a
    module that JSON-encoded first would produce a column of quoted strings inside a JSON array.
    """
    return list(checklist.rows)
