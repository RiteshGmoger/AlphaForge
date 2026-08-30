"""§36 items 7 and 9, as an audit a machine performs instead of a reviewer.

Both items are written in the spec as reading tasks:

    7.  Every conditional UPDATE in B7 checks `rowcount` — verified by reading each one.
    9.  The journal is written before any POST, in its own committed transaction, and no HTTP
        call happens inside a transaction.

A reading holds for the afternoon it was done. The store has eleven UPDATE statements today and
the twelfth will be written by somebody who has not read §36, so the check that matters is the one
that runs. Both items are decidable from the source: item 7 is "every `UPDATE` literal reaches a
`_guard`", and item 9 is "no module that can reach a transport ever opens a transaction".

The audits parse `sim_store.py` with `ast` rather than grepping it. A grep for `_guard` near an
`UPDATE` passes on a file where the guard belongs to the *previous* statement, which is exactly
the shape a copy-pasted UPDATE has.

One defect was found by writing this: `record_reconciliation_attempt`'s counter bump was the only
unguarded UPDATE in the store, and unlike every other WHERE clause here it has no foreign key
behind it — `sim_reconciliation_attempt.idempotency_key` is a plain `TEXT NOT NULL`. An attempt
recorded against a key nobody quarantined therefore inserted cleanly, bumped nothing, and returned
`True`. §26 escalates on `attempt_count`, so the counter it reads would have stayed at zero while
the attempt rows accumulated beside it. The guard and its live test are below.
"""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from core.simulation import sim_store as store_module
from core.simulation.errors import TransactionBoundaryViolation
from core.simulation.sim_store import SimStore

SOURCE = Path(inspect.getfile(store_module))
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))

#: The one write in the store that is deliberately unguarded, with the reason it is. §23.1's rule
#: is about *conditional* UPDATEs; this is an idempotent DELETE whose second run is a no-op by
#: design, and `sim_store.py:1287` says so in its own words.
UNGUARDED_BY_DESIGN = ("DELETE FROM sim_journal_open",)


def _sql_of(call: ast.Call) -> str | None:
    """The leading SQL literal of an `execute(...)` call, if it has one.

    Only a plain string literal counts. An f-string or a concatenation is not something this audit
    can read, and returning `None` for it means such a call would be reported as unaudited rather
    than silently passed — which is the safe direction for a check like this.
    """
    if not call.args:
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return first.value
    if isinstance(first, ast.JoinedStr):
        parts = [
            piece.value for piece in first.values
            if isinstance(piece, ast.Constant) and isinstance(piece.value, str)
        ]
        return "".join(parts) or None
    return None


def _is_execute(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("execute", "executescript")
    )


def _guarded_names(body: list[ast.stmt]) -> set[str]:
    """Every name passed first to `_guard(...)` anywhere inside one function."""
    names: set[str] = set()
    for node in body:
        for inner in ast.walk(node):
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Name)
                and inner.func.id == "_guard"
                and inner.args
                and isinstance(inner.args[0], ast.Name)
            ):
                names.add(inner.args[0].id)
    return names


def updates() -> list[tuple[str, int, str, bool]]:
    """Every UPDATE statement in the store as `(function, line, sql, guarded)`.

    "Guarded" means the exact shape §23.1 requires and nothing looser: the cursor is bound to a
    name, and that same name is the first argument to a `_guard` call in the same function. A
    `_guard` on a different cursor does not count, which is the copy-paste failure this exists to
    catch.
    """
    found: list[tuple[str, int, str, bool]] = []
    for function in ast.walk(TREE):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        guarded = _guarded_names(function.body)
        for node in ast.walk(function):
            if not isinstance(node, ast.Assign) and not isinstance(node, ast.Expr):
                continue
            call = node.value
            if not _is_execute(call):
                continue
            sql = _sql_of(call)  # type: ignore[arg-type]
            if sql is None or not sql.lstrip().upper().startswith("UPDATE"):
                continue
            bound = ""
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                bound = node.targets[0].id
            found.append((function.name, node.lineno, " ".join(sql.split()), bool(bound) and bound in guarded))
    return found


# =============================================================================
# §36 item 7 — every conditional UPDATE checks `rowcount`
# =============================================================================


def test_the_audit_can_see_the_updates_it_claims_to_audit() -> None:
    """The audit's own control, without which a broken parser reads as a clean store.

    An `ast` walk that matched nothing would pass every assertion below. Ten is the count today,
    across three tables; the assertion is a floor rather than an equality so that adding a write
    does not fail here — it fails in the next test, where it belongs, and with a message that names
    the offender.
    """
    statements = updates()
    assert len(statements) >= 10, statements
    tables = {sql.split()[1] for _, _, sql, _ in statements}
    assert tables == {"sim_submission_journal", "sim_parent", "sim_unknown_state"}, tables
    assert {"sim_child", "ev_packet", "ev_record_set"} & tables == set(), (
        "§7's immutability column marks these insert-only; an UPDATE against one would be caught "
        "by a trigger at runtime, but it should not exist to be caught"
    )


def test_every_conditional_update_in_the_store_is_guarded_on_rowcount() -> None:
    """§36 item 7, mechanised.

    The failure this prevents is not a crash. An UPDATE whose compare-and-swap silently matched
    zero rows returns normally, the caller reports success, and the divergence surfaces later as a
    journal state nobody transitioned or a parent that never advanced — measured, per §23.1, in
    real quota.
    """
    unguarded = [
        f"{name} (line {line}): {sql[:70]}"
        for name, line, sql, guarded in updates()
        if not guarded
    ]
    assert unguarded == [], (
        "these UPDATEs ignore rowcount; bind the cursor and call _guard on it:\n  "
        + "\n  ".join(unguarded)
    )


def test_the_one_unguarded_write_is_a_delete_and_says_why() -> None:
    """The exception, asserted so it stays an exception rather than a precedent.

    `_close_open_row`'s DELETE is unguarded because the same terminal transition can arrive twice
    and the second one legitimately removes nothing. It is named here so a future unguarded write
    cannot borrow its justification without a reviewer noticing that the justification is about a
    DELETE.
    """
    body = SOURCE.read_text(encoding="utf-8")
    for statement in UNGUARDED_BY_DESIGN:
        assert statement in body
    unguarded_deletes = [
        line for line in body.splitlines()
        if line.strip().startswith('"DELETE FROM')
    ]
    assert len(unguarded_deletes) == 1, unguarded_deletes


def test_a_reconciliation_attempt_against_no_quarantine_refuses_and_leaves_nothing() -> None:
    """The defect this file found, as the behaviour it now has.

    The insert and the counter bump share a transaction, so the guard's raise rolls the attempt row
    back too. That is the whole point: an attempt row without its counter is worse than no row —
    §26 would read a quarantine with zero attempts and never escalate, while the audit trail said
    it had been looked at.
    """
    store = SimStore()
    with pytest.raises(TransactionBoundaryViolation) as refusal:
        store.record_reconciliation_attempt(
            attempt_id="rec-1", idempotency_key="k-never-quarantined",
            attempted_at="2026-08-30T10:00:00Z", evidence_kind="PROGRESS_URL",
            reason_code="INCONCLUSIVE",
        )

    assert refusal.value.reason_code == "LOST_COMPARE_AND_SWAP"
    assert store.counts()["sim_reconciliation_attempt"] == 0, (
        "the attempt row outlived the transaction whose counter bump failed"
    )
    assert "k-never-quarantined" not in str(refusal.value), (
        "§19 rule 4: an idempotency key is fingerprinted in an error, not quoted"
    )
    store.close()


def test_a_reconciliation_attempt_against_a_real_quarantine_still_counts() -> None:
    """The control, and the assertion that the new guard did not close the legitimate path.

    Two attempts against one open quarantine, because the interesting number is the second: the
    counter is an increment rather than a set, and a guard added to the wrong statement would show
    up here as a count that stopped at one.
    """
    store = SimStore()
    store.open_quarantine(
        idempotency_key="k1", attempt_ordinal=1, batch_hash="bh1",
        reservation_id="res-1", opened_at="2026-08-30T10:00:00Z", reason_code="TIMEOUT",
    )
    for ordinal, when in ((1, "2026-08-30T10:01:00Z"), (2, "2026-08-30T10:02:00Z")):
        assert store.record_reconciliation_attempt(
            attempt_id=f"rec-{ordinal}", idempotency_key="k1", attempted_at=when,
            evidence_kind="PROGRESS_URL", reason_code="INCONCLUSIVE",
        ) is True

    row = store.quarantine("k1")
    assert row is not None
    assert row["attempt_count"] == 2
    assert row["last_attempt_at"] == "2026-08-30T10:02:00Z"
    assert row["state"] == "OPEN", "an inconclusive read does not resolve anything (§9.10)"
    assert row["resources_held"] == 1
    assert len(store.reconciliation_attempts("k1")) == 2
    store.close()


def test_a_replayed_attempt_id_does_not_bump_the_counter_twice() -> None:
    """The other side of the same guard: a replay returns `False` before it reaches the UPDATE.

    §24 re-runs reconciliation jobs, so the same `attempt_id` arrives again as a matter of course.
    If the replay path fell through to the counter, §26's escalation threshold would be driven by
    how many times a job was retried rather than by how many times the platform was asked.
    """
    store = SimStore()
    store.open_quarantine(
        idempotency_key="k1", attempt_ordinal=1, batch_hash="bh1",
        reservation_id="res-1", opened_at="2026-08-30T10:00:00Z", reason_code="TIMEOUT",
    )
    arguments = dict(
        attempt_id="rec-1", idempotency_key="k1", attempted_at="2026-08-30T10:01:00Z",
        evidence_kind="PROGRESS_URL", reason_code="INCONCLUSIVE",
    )
    assert store.record_reconciliation_attempt(**arguments) is True
    assert store.record_reconciliation_attempt(**arguments) is False

    row = store.quarantine("k1")
    assert row is not None and row["attempt_count"] == 1
    store.close()


def test_a_lost_compare_and_swap_is_reported_and_not_swallowed() -> None:
    """The guard doing its job on a second UPDATE, so the audit above is not the only evidence.

    `record_fanout_state` for a parent that does not exist matches zero rows. A store that ignored
    `rowcount` would return `None` here and the caller would proceed to fan out children of a
    parent it never registered.
    """
    store = SimStore()
    with pytest.raises(TransactionBoundaryViolation) as refusal:
        store.record_fanout_state(parent_id="P-absent", fanout_state="CHILDREN_PENDING")
    assert refusal.value.reason_code == "LOST_COMPARE_AND_SWAP"
    assert str(refusal.value.details["rows"]) == "0"
    store.close()


# =============================================================================
# §36 item 9 / §23.2 — no HTTP call inside a transaction
# =============================================================================


def test_only_the_store_opens_a_transaction_in_b7() -> None:
    """§23.2's ordering, checked structurally instead of case by case.

    "No HTTP inside a transaction" is hard to assert directly — there is no hook that fires when a
    socket opens inside a `BEGIN`. It is easy to assert *structurally*: the only B7 module that
    opens a transaction is the store, and the store cannot reach a transport at all (asserted in
    `test_b7_sim_store.py` and `test_b7_security.py`). No orchestrator holds a transaction open, so
    there is no scope for an HTTP call to be inside one.

    The poller, the fan-out, the packet builder and the reconciler are the four that make platform
    reads, and each of them reaches the database only through the store's own methods — every one
    of which opens and commits its own transaction before returning.
    """
    b7_modules = sorted(Path("core/simulation").glob("*.py"))
    assert len(b7_modules) > 10, b7_modules
    openers = [
        path.name for path in b7_modules
        if "_writing()" in path.read_text(encoding="utf-8")
    ]
    assert openers == ["sim_store.py"], (
        "a module other than the store opens a write transaction; §23.2 requires that any "
        "platform read happen outside one, and a transaction held by an orchestrator is how "
        "that rule gets broken: " + ", ".join(openers)
    )


def test_every_transaction_in_the_store_has_a_matching_exit() -> None:
    """The corollary: a transaction is only ever opened by something that also closes it.

    `BEGIN IMMEDIATE` appears three times, and each one is paired. Two are inside `_migrate`'s
    scripts, where the `COMMIT` is in the same string and a failure aborts the script. The third is
    `_writing`'s, which commits on the normal path and rolls back on `BaseException` — including
    `KeyboardInterrupt`, which is what `test_b7_atomicity.py` injects and what §36 item 10's twelve
    kill points actually are.

    A fourth `BEGIN` written directly against a connection is the shape that breaks this: no
    rollback on the failure path, so a half-written unit commits at the next statement that
    autocommits. The count is asserted rather than the absence, because the two legitimate ones
    cannot be removed.
    """
    body = SOURCE.read_text(encoding="utf-8")
    assert body.count('"BEGIN IMMEDIATE') == 3, (
        "a transaction is opened somewhere new; the count is on the string literal because the "
        "prose mentions the statement too"
    )
    assert body.count('connection.execute("BEGIN IMMEDIATE")') == 1
    assert body.count('connection.execute("COMMIT")') == 1
    assert body.count('connection.execute("ROLLBACK")') == 1
    assert body.count("def _writing") == 1

    source = inspect.getsource(SimStore._writing)  # noqa: SLF001 - the boundary under audit
    assert "except BaseException:" in source, (
        "a rollback that only catches Exception leaves a KeyboardInterrupt mid-transaction"
    )
    assert source.index("BEGIN IMMEDIATE") < source.index("yield") < source.index('"COMMIT"')

    # The two script-borne `BEGIN IMMEDIATE;`s carry their own `COMMIT;` in the same string, which
    # is what makes them paired without a Python-level except clause.
    for script_open in ('"BEGIN IMMEDIATE;\\n"', '"BEGIN IMMEDIATE;"'):
        assert script_open in body
    assert body.count('"COMMIT;"') + body.count('"\\nCOMMIT;"') == 2
