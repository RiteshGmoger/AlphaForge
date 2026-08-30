"""B8 S7a: the submission layer — a board, a label, a checklist, an approval, and no `submit`.

§32's cases 183–192 live here, and so do the structural negatives, because this is the package
whose correctness is mostly a list of things it does not contain:

1. **There is no `submit()` anywhere in B8** (case 183). Walked as an AST fact over every B8
   package rather than asserted about `core/submission` alone: §9.6's closing line is "not
   disabled, not gated, not behind a flag. Absent", and a `submit` that moved to a neighbouring
   package would satisfy a test scoped to this one.
2. **The checklist touches no network** (case 184). A counting fake stands in for every socket
   the process could open, and the assertion is on the count. §11.3 keeps
   `APPROVE_FINAL_SUBMISSION` inert permanently, so text is what this layer can honestly produce.
3. **Seven fields or nothing** (cases 185–186). Each of the seven is dropped in turn and each
   omission raises; each of the seven is then flipped in turn and each flip moves the hash, which
   is what "the hash covers exactly those seven" means operationally.
4. **A changed artefact does not inherit yesterday's approval** (cases 187–188). §10.3 by way of
   the field that moved, named in the refusal, because "invalid" without the field is a message
   that sends a human looking through four hashes by hand.
5. **`WARN_OS` is never collapsed into `PASS`** (case 192). Four bands, four distinct sentences,
   and no boolean on `BoardView` that could answer "is the weight fine".

The ledger tests drive the real `B8Store`, because `sb_approval`'s immutability and §22's replay
collapse *are* the guarantees under test — a fake would prove the application half and nothing
else. Case 189 goes through raw SQL for the same reason `test_b8_store.py` does: the claim is
about the trigger, and a test that can only reach the guard through a method offering no `UPDATE`
would still pass after the trigger was dropped.
"""

from __future__ import annotations

import ast
import inspect
import pathlib
import socket
import sqlite3

import pytest

from core.b8_hash import HASH_PREFIX, digest
from core.b8_store import B8Store
from core.gates import evaluate_ladder
from core.gates.contracts import Metrics, WeightVerdict
from core.simulation.sim_store import SYSTEM_ACTORS
from core.submission import (
    APPROVAL_CITATION,
    APPROVAL_FIELD_ORDER,
    ATOM_MAX_DATASETS,
    CHECKLIST_CITATION,
    INVALIDATING_FIELDS,
    MANDATORY_OS_TESTS,
    POWER_POOL_MAX_FIELDS,
    POWER_POOL_MAX_OPERATORS,
    RATIONALE_MIN_CHARS,
    REQUIRED_TAG,
    Approval,
    ApprovalIncomplete,
    ApprovalInvalidated,
    ApprovalNotHuman,
    BindingCheck,
    BoardView,
    Checklist,
    ChecklistIncomplete,
    ClassLabel,
    Classification,
    SubmissionError,
    atom_eligible,
    bind_approval,
    build_board,
    build_tag_checklist,
    check_item,
    classify_alpha,
    complete_checklist,
    current_fields,
    missing_evidence,
    missing_record_sets,
    power_pool_eligible,
    quota_bucket_for,
    rationale_ok,
    refuse_a_machine_approving,
    revalidate,
    validate_approval,
    weight_note,
    withdraw_approval,
)
from core.submission import submission_ledger as ledger
from core.worldquant.capability_profile import ATOM, OS_TESTS_MANDATORY, POWER_POOL
from core.worldquant.thresholds import (
    FITNESS_MIN,
    SHARPE_MIN,
    WEIGHT_LIMIT_IS_SUBMISSION,
    WEIGHT_LIMIT_OS_MANDATORY,
)

REPO = pathlib.Path(__file__).resolve().parents[1]
SUBMISSION_DIR = REPO / "core" / "submission"

#: Every B8 package that exists today. Case 183's "module inspection across the package" is read
#: as *the whole backend*, not as `core/submission`: a `submit` in `core/tracking` would be the
#: same violation reached by a different import line, and the point of the case is that the verb
#: is absent from the system rather than missing from one directory.
B8_PACKAGES = ("council", "gates", "judges", "strategy", "submission", "sweep", "tracking")

#: The four working modules plus contracts and errors. `submission_ledger` is excluded from the
#: purity scans by design — it is the one module in the package that owns a store handle.
PURE_MODULES = ("approval.py", "board.py", "classifier.py", "contracts.py", "errors.py",
                "tag_checklist.py")

#: Verbs a submission layer would use if it had one. Matched exactly rather than by prefix:
#: `submitted_penalty` in B8's strategy layer is a scoring term about alphas already submitted,
#: and a substring scan that flagged it would train a reader to ignore this list.
FORBIDDEN_VERBS = frozenset({
    "submit", "submit_alpha", "submit_candidate", "do_submit", "send", "send_alpha", "post",
    "post_alpha", "publish", "publish_alpha", "transmit", "upload", "dispatch_submission",
})

#: HTTP clients. `socket` itself is not on this list: `uuid` and `email` pull it into every
#: process through the standard library, so its presence in `sys.modules` says nothing.
HTTP_MODULES = ("requests", "httpx", "aiohttp", "urllib3", "urllib.request", "http.client")


def _sources(names: tuple[str, ...] = PURE_MODULES) -> list[tuple[str, str]]:
    """The named modules as `(name, source)` pairs, for the AST scans."""
    return [(name, (SUBMISSION_DIR / name).read_text(encoding="utf-8")) for name in names]


def _all_sources() -> list[tuple[str, str]]:
    return [
        (path.name, path.read_text(encoding="utf-8"))
        for path in sorted(SUBMISSION_DIR.glob("*.py"))
    ]


def _b8_sources() -> list[tuple[str, str]]:
    """Every module of every B8 package, as `(relative path, source)`."""
    found: list[tuple[str, str]] = []
    for package in B8_PACKAGES:
        for path in sorted((REPO / "core" / package).glob("*.py")):
            found.append((f"core/{package}/{path.name}", path.read_text(encoding="utf-8")))
    return found


def _export_order(name: str) -> tuple[int, str]:
    """The house order for an `__all__`: constants, then types, then functions.

    Matched against the rest of B8 rather than invented here — a package whose surface is listed
    in a different order every module is a surface nobody reads.
    """
    if name.isupper():
        return (0, name)
    return (1 if name[:1].isupper() else 2, name)


def clean(**overrides: object) -> Metrics:
    """A candidate that clears every ladder step, so a test can break exactly one thing.

    Built from B0's minimums rather than round numbers, for B2's reason: a fixture with a
    hardcoded Sharpe stops testing anything the day the platform raises its bar.
    """
    base = {
        "sharpe": SHARPE_MIN[1] * 1.5,
        "fitness": FITNESS_MIN[1] * 1.5,
        "turnover": 0.15,
        "correlation": 0.2,
        "max_weight": 0.04,
        "weight_concentrated": False,
        "delay1_sharpe": SHARPE_MIN[1] * 0.5,
        "subuniverse_sharpe": SHARPE_MIN[1],
        "illiquid_after_cost_sharpe": 0.5,
        "rank_sharpe_2y": SHARPE_MIN[1],
        "superuniverse_sharpe": SHARPE_MIN[1] * 1.4,
    }
    base.update(overrides)
    return Metrics(**base)  # type: ignore[arg-type]


def ladder(**overrides: object):
    """One `LadderReport` over `clean(**overrides)`, delay 1, USA."""
    return evaluate_ladder(clean(**overrides), "USA", 1)


APPROVED = {
    "expression_hash": digest("rank(anl4_rev_up)"),
    "configuration_hash": digest({"region": "USA", "delay": 1}),
    "rule_version": "2026.08",
    "evidence_packet_hash": digest("packet-1"),
}


def approval(**overrides: object) -> Approval:
    """A complete §6.5 approval, so a test can break exactly one of the seven fields."""
    fields: dict[str, object] = {
        "user_identity": "Ritesh Moger",
        "candidate_id": "cand-1",
        "approved_at": "2026-08-30T09:00:00Z",
        **APPROVED,
    }
    fields.update(overrides)
    return bind_approval(
        str(fields.pop("user_identity")),
        str(fields.pop("candidate_id")),
        **fields,  # type: ignore[arg-type]
    )


class CountingTransport:
    """Stands in for every socket the process could open, and counts instead of connecting.

    Counts rather than raises, so case 184's assertion is on the number of calls. A fake that
    raised would make a passing test indistinguishable from one whose call was swallowed by a
    `try/except` somewhere in the checklist path.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def __call__(self, *args: object, **kwargs: object) -> "CountingTransport":
        self.calls.append((args, kwargs))
        return self


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


# =============================================================================
# Case 183 — there is no `submit()` in B8, by module inspection
# =============================================================================

def test_no_submit_function_exists_anywhere_in_b8() -> None:
    """§9.6: "There is no `submit()` in B8. Not disabled, not gated, not behind a flag. Absent."

    Walked as an AST fact over every B8 package, at every nesting depth, because the three
    plausible hiding places are a method on a class, a nested closure, and a neighbouring
    package — and none of them is reachable by importing `core.submission` and looking at `dir`.
    """
    offenders: list[str] = []
    for path, source in _b8_sources():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.lower() in FORBIDDEN_VERBS:
                    offenders.append(f"{path}:{node.lineno} def {node.name}")
            if isinstance(node, ast.Lambda):
                continue
    assert offenders == [], f"B8 grew a submission verb: {offenders}"


def test_no_b8_package_exposes_a_submission_verb_at_runtime() -> None:
    """The same absence read off the imported packages, which is the surface a caller sees.

    Both halves are kept: the AST scan catches a private helper a `__all__` would hide, and this
    catches a name re-exported into a package from somewhere outside B8 entirely.
    """
    import importlib

    for package in B8_PACKAGES:
        module = importlib.import_module(f"core.{package}")
        for verb in sorted(FORBIDDEN_VERBS):
            assert not hasattr(module, verb), f"core.{package}.{verb} exists"


def test_nothing_in_the_submission_package_imports_an_http_client() -> None:
    """§3.2's purity requirement for this layer, as an import fact rather than a promise.

    `socket` is deliberately not on `HTTP_MODULES`: `uuid` and `email` pull it into the process
    through the standard library, so asserting its absence would fail for a reason that has
    nothing to do with this package.
    """
    for name, source in _all_sources():
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for imported in names:
                assert imported not in HTTP_MODULES, f"{name} imports {imported}"


def test_no_module_here_reads_a_clock() -> None:
    """Every timestamp in this package arrives as an argument, including the writer's.

    `record_approval`'s `recorded_at` is keyword-only and required for this reason: a module that
    could read a clock would eventually put its own timestamp on an approval, which is the system
    recording when it *thinks* a human approved.
    """
    for name, source in _all_sources():
        assert "datetime" not in source, f"{name} mentions datetime"
        assert "time.time" not in source, f"{name} reads a clock"
    signature = inspect.signature(ledger.record_approval)
    recorded_at = signature.parameters["recorded_at"]
    assert recorded_at.kind is inspect.Parameter.KEYWORD_ONLY
    assert recorded_at.default is inspect.Parameter.empty


# =============================================================================
# Case 184 — the checklist is text, and a fake transport sees zero calls
# =============================================================================

def test_tag_checklist_makes_no_network_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """Case 184: build the whole procedure, tick it, complete it — the transport sees 0 calls.

    Every socket entry point the standard library offers is replaced, so a call through
    `urllib`, through `http.client`, or through a hand-rolled connection all land in the same
    counter. §11.3 keeps `APPROVE_FINAL_SUBMISSION` inert permanently: there is nothing for this
    package to call, and this is what that looks like from outside.
    """
    transport = CountingTransport()
    monkeypatch.setattr(socket, "socket", transport)
    monkeypatch.setattr(socket, "create_connection", transport)
    monkeypatch.setattr(socket, "getaddrinfo", transport)

    found = classify_alpha({"expression": "rank(close)", "dataset_categories": ("analyst",)},
                           ["anl4_rev_up"], tags=[REQUIRED_TAG])
    checklist = build_tag_checklist("cand-1", found, alpha_name="analyst revision breadth",
                                   rationale="x" * RATIONALE_MIN_CHARS, issued_at="t0")
    ticked = checklist
    for item in checklist.items:
        ticked = check_item(ticked, item.key, checked_by="Ritesh Moger", checked_at="t1")
    complete_checklist(ticked, completed_by="Ritesh Moger", completed_at="t2")

    assert transport.calls == [], f"the checklist opened {len(transport.calls)} connection(s)"


def test_the_checklist_says_the_approval_action_is_inert_rather_than_offering_one() -> None:
    """§11.3's inertness is on the checklist's own reasons, where a human reads it.

    Not merely absent from the code: a person holding this procedure has to know that nothing in
    this system will press the button, because otherwise the honest answer looks like a bug.
    """
    checklist = build_tag_checklist("cand-1")
    assert isinstance(checklist, Checklist)
    assert any("inert" in reason for reason in checklist.reasons)
    assert "§11.3" in CHECKLIST_CITATION
    for item in checklist.items:
        assert item.instruction, "every item is text a person can act on"
        assert item.verifies, "every item says what it is for"


def test_a_power_pool_checklist_carries_b1s_tag_and_rationale_requirements() -> None:
    """Both of B1's Power Pool requirements, read from B1 rather than retyped (U-16)."""
    found = classify_alpha({"expression": "rank(close)", "dataset_categories": ("analyst",)},
                           ["anl4_rev_up"], tags=[REQUIRED_TAG])
    checklist = build_tag_checklist("cand-1", found)
    keys = tuple(item.key for item in checklist.items)
    assert "apply_tag" in keys and "paste_rationale" in keys
    assert REQUIRED_TAG == str(POWER_POOL["requires_tag"])
    assert RATIONALE_MIN_CHARS == int(POWER_POOL["requires_rationale_chars"])
    tag_item = next(item for item in checklist.items if item.key == "apply_tag")
    assert REQUIRED_TAG in tag_item.instruction


def test_a_regular_alpha_is_told_not_to_tag_rather_than_told_nothing() -> None:
    """A Regular alpha's checklist has the opposite item, because tagging one spends a bucket."""
    found = classify_alpha(
        {"expression": "+".join(f"ts_mean(f{index},{index})" for index in range(1, 12)),
         "dataset_categories": ("pv", "analyst", "news")},
        [f"f{index}" for index in range(1, 12)],
    )
    assert found.verdict is ClassLabel.REGULAR
    keys = tuple(item.key for item in build_tag_checklist("cand-1", found).items)
    assert "confirm_no_power_pool" in keys
    assert "apply_tag" not in keys


# =============================================================================
# Cases 185–186 — seven fields, and a hash over exactly those seven
# =============================================================================

@pytest.mark.parametrize("dropped", APPROVAL_FIELD_ORDER)
def test_approval_requires_all_seven_fields(dropped: str) -> None:
    """Case 185: drop any one of the seven and there is no approval, only a refusal.

    Parametrised over all seven rather than over "six raises", because which six are present is
    not the interesting variable: §6.5's rule is that a missing field is a missing approval, and
    the refusal names the field so a UI can point at it.
    """
    fields = {
        "user_identity": "Ritesh Moger",
        "candidate_id": "cand-1",
        "approved_at": "2026-08-30T09:00:00Z",
        **APPROVED,
    }
    fields[dropped] = ""
    with pytest.raises(ApprovalIncomplete) as raised:
        bind_approval(
            str(fields.pop("user_identity")),
            str(fields.pop("candidate_id")),
            **fields,  # type: ignore[arg-type]
        )
    assert dropped in str(raised.value.details.get("missing", ""))


@pytest.mark.parametrize("dropped", APPROVAL_FIELD_ORDER)
def test_the_type_itself_refuses_six_fields(dropped: str) -> None:
    """The same refusal at construction, so a half-bound `Approval` never exists as a value.

    Both halves are deliberate (§7.2): `bind_approval` is the half a refactor removes, and
    `Approval.__post_init__` is the one that survives it. A caller that assembled the dataclass
    directly would otherwise get the thing `bind_approval` exists to refuse.
    """
    fields = {name: "x" for name in APPROVAL_FIELD_ORDER}
    fields[dropped] = "   "
    with pytest.raises(ApprovalIncomplete) as raised:
        Approval(**fields)  # type: ignore[arg-type]
    assert dropped in str(raised.value.details.get("missing", ""))


@pytest.mark.parametrize("flipped", APPROVAL_FIELD_ORDER)
def test_approval_hash_covers_all_seven(flipped: str) -> None:
    """Case 186: flipping any one of the seven changes the hash.

    Seven separate assertions rather than one over a set, so a failure names the field whose
    change the hash stopped covering — which is the only fact that matters when it breaks.
    """
    base = approval()
    moved = approval(**{flipped: f"{getattr(base, flipped)}-moved"})
    assert moved.approval_hash != base.approval_hash
    assert base.approval_hash.startswith(HASH_PREFIX)


def test_the_seven_hashes_are_all_distinct_from_each_other() -> None:
    """Eight values, eight hashes: no two fields collapse onto one another's contribution."""
    hashes = {approval().approval_hash}
    for name in APPROVAL_FIELD_ORDER:
        hashes.add(approval(**{name: f"{name}-moved"}).approval_hash)
    assert len(hashes) == len(APPROVAL_FIELD_ORDER) + 1


def test_the_hash_binds_and_is_never_called_a_signature() -> None:
    """§6.5: it **binds; it does not authenticate**. Calling it a signature in a UI is a lie.

    Asserted as a naming fact over the whole package, because the failure mode is a screen that
    says "signed by Ritesh Moger" over a value that proves only which seven strings were hashed
    together — nobody's identity was verified by anything here.
    """
    assert not hasattr(Approval, "signature")
    assert not hasattr(Approval, "verify")
    for name, source in _all_sources():
        for node in ast.walk(ast.parse(source)):
            identifier = ""
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                identifier = node.name
            elif isinstance(node, ast.Name):
                identifier = node.id
            elif isinstance(node, ast.Attribute):
                identifier = node.attr
            elif isinstance(node, ast.arg):
                identifier = node.arg
            assert "signature" not in identifier.lower(), f"{name} names a signature"


def test_an_approval_is_bound_to_the_values_a_human_saw() -> None:
    """The five non-positional fields may be read off the board the human was looking at.

    That is the point of `source`: an approval assembled from freshly recomputed values would bind
    to an artefact nobody reviewed, even though every field would look right.
    """
    board = build_board("cand-1", ladder(), config={"expression": "rank(close)"}, fields=["f1"])
    source = dict(APPROVED, approved_at="2026-08-30T09:00:00Z")
    bound = bind_approval("Ritesh Moger", board.candidate_id, source=source)
    assert bound.fields == approval().fields
    assert bound.candidate_id == board.candidate_id


def test_a_machine_may_not_approve() -> None:
    """I4's most consequential instance, refused against B7's `SYSTEM_ACTORS` as read (U-5)."""
    for actor in ("scheduler", "AI", " agent "):
        with pytest.raises(ApprovalNotHuman):
            refuse_a_machine_approving(actor)
        with pytest.raises(ApprovalNotHuman):
            approval(user_identity=actor)
    assert "scheduler" in SYSTEM_ACTORS
    source = (SUBMISSION_DIR / "approval.py").read_text(encoding="utf-8")
    assert "SYSTEM_ACTORS" in source and "\"bot\"" not in source, "the tuple is read, not retyped"


def test_a_blank_identity_is_incomplete_rather_than_inhuman() -> None:
    """Two different refusals for two different facts, because the remedies differ.

    A blank field is a form nobody filled in; `automation` is a machine claiming authority. One
    is fixed by typing a name and the other cannot be fixed at all.
    """
    with pytest.raises(ApprovalIncomplete):
        refuse_a_machine_approving("   ")
    with pytest.raises(ApprovalNotHuman):
        refuse_a_machine_approving("automation")
    assert issubclass(ApprovalIncomplete, SubmissionError)
    assert issubclass(ApprovalNotHuman, SubmissionError)


# =============================================================================
# Cases 187–188 — §10.3: approving a candidate does not approve its future
# =============================================================================

def test_changed_candidate_invalidates_approval() -> None:
    """Case 187: the expression moved after approval, and the refusal names the field.

    Naming it is the requirement (F-23). "This approval is invalid" sends a human comparing four
    hashes by hand; "expression_hash changed" sends them to the one thing that happened.
    """
    bound = approval()
    now = dict(APPROVED, expression_hash=digest("rank(anl4_rev_up) * 2"))
    with pytest.raises(ApprovalInvalidated) as raised:
        validate_approval(bound, now)
    assert raised.value.details["field"] == "expression_hash"
    assert "expression_hash" in str(raised.value)

    check = revalidate(bound, now)
    assert check.valid is False
    assert check.changed_fields == ("expression_hash",)
    assert check.first_changed == "expression_hash"


def test_rule_version_change_invalidates() -> None:
    """Case 188, E-35: the artefact did not move, the rules did, and the binding still lapses.

    This is the case that makes §10.3 more than a hash comparison: a human who approved under
    `2026.08` approved what that rule version permitted, and re-approving under `2026.09` is a
    decision somebody has to make again.
    """
    bound = approval()
    with pytest.raises(ApprovalInvalidated) as raised:
        validate_approval(bound, dict(APPROVED, rule_version="2026.09"))
    assert raised.value.details["field"] == "rule_version"
    assert "rule_version" in INVALIDATING_FIELDS
    reasons = revalidate(bound, dict(APPROVED, rule_version="2026.09")).reasons
    assert any("§10.3" in reason for reason in reasons)


def test_an_unreadable_current_value_is_not_a_match() -> None:
    """Revalidation that treats "could not compute" as "unchanged" passes hardest when blind.

    `current_fields` reports `None` for a field it could not read and `BindingCheck` keeps the two
    tuples apart, so a board can say "the configuration hash could not be recomputed" instead of
    showing a binding that holds for a reason nobody checked.
    """
    bound = approval()
    partial = {name: value for name, value in APPROVED.items() if name != "configuration_hash"}
    assert current_fields(partial)["configuration_hash"] is None
    check = revalidate(bound, partial)
    assert check.valid is False
    assert check.unreadable == ("configuration_hash",)
    assert check.changed == ()
    with pytest.raises(ApprovalInvalidated) as raised:
        validate_approval(bound, partial)
    assert raised.value.details["unreadable"] == "configuration_hash"


def test_an_unchanged_candidate_still_binds() -> None:
    """The other half: §10.3 invalidates a *changed* artefact and leaves an unchanged one alone."""
    check = revalidate(approval(), APPROVED)
    assert check.valid is True
    assert check.changed == () and check.unreadable == ()
    assert validate_approval(approval(), APPROVED) is None
    assert "§6.5" in APPROVAL_CITATION or "6.5" in APPROVAL_CITATION


# =============================================================================
# Cases 189–190 — the store: append-only, and one row per binding
# =============================================================================

def test_approval_immutable_and_undeletable_by_trigger(store: B8Store) -> None:
    """Case 189, through raw SQL, because the claim is about `sb_approval`'s triggers.

    A test that could only reach the guard through `record_approval` — which offers no `UPDATE` —
    would still pass after `trg_approval_immutable` was dropped. An edited approval is invariant
    I4 defeated in place, so the refusal has to be the database's.
    """
    bound = approval()
    receipt = ledger.record_approval(store, bound, recorded_at="2026-08-30T09:00:05Z")
    assert receipt.written is True and receipt.approval_hash == bound.approval_hash

    for statement in (
        "UPDATE sb_approval SET rule_version = '2027.01' WHERE approval_hash = ?",
        "DELETE FROM sb_approval WHERE approval_hash = ?",
    ):
        with pytest.raises(sqlite3.IntegrityError) as raised:
            with store._writing() as connection:
                connection.execute(statement, (bound.approval_hash,))
        assert "IMMUTABLE:" in str(raised.value)
    assert store.approval(bound.approval_hash) is not None


def test_a_withdrawal_is_a_new_row_and_the_approval_stays(store: B8Store) -> None:
    """§7.2 and §18's "delete an approval — nobody": withdrawal supersedes, never erases."""
    bound = approval()
    ledger.record_approval(store, bound, recorded_at="2026-08-30T09:00:05Z")
    pulled = withdraw_approval(bound, withdrawn_at="2026-08-30T12:00:00Z")
    receipt = ledger.record_withdrawal(store, pulled, recorded_at="2026-08-30T12:00:01Z")

    assert receipt.kind == "WITHDRAWAL"
    assert receipt.supersedes_hash == bound.approval_hash
    rows = ledger.approvals_for(store, bound.candidate_id)
    assert len(rows) == 2
    assert {str(row["kind"]) for row in rows} == {"APPROVAL", "WITHDRAWAL"}
    assert store.approval(bound.approval_hash) is not None, "the withdrawn approval is still there"

    check = ledger.binding_now(store, bound)
    assert check.valid is False and check.withdrawn is True
    assert any("§7.2" in reason for reason in check.reasons)


def test_a_withdrawal_sharing_all_seven_fields_is_refused() -> None:
    """Seven identical values hash to one primary key, so a withdrawal has to differ by its clock.

    Refused in the pure layer with the reason stated, rather than arriving at `sb_approval` as a
    primary-key collision whose message names a column.
    """
    bound = approval()
    with pytest.raises(ApprovalIncomplete) as raised:
        withdraw_approval(bound, withdrawn_at=bound.approved_at)
    assert "approved_at" in str(raised.value)


def test_identical_binding_collapses_to_one_row(store: B8Store) -> None:
    """Case 190, E-36: the same seven values bound twice are one row and the second is a retry.

    Reported rather than hidden — `written=False` is what makes a retry distinguishable from a
    second approval, and two rows for one act would make an audit read as two humans agreeing.
    """
    bound = approval()
    first = ledger.record_approval(store, bound, recorded_at="2026-08-30T09:00:05Z")
    second = ledger.record_approval(store, bound, recorded_at="2026-08-30T11:00:00Z")

    assert first.written is True and second.written is False
    assert second.replayed is True
    assert first.approval_hash == second.approval_hash
    assert len(ledger.approvals_for(store, bound.candidate_id)) == 1


def test_an_approval_that_is_not_in_the_store_does_not_bind(store: B8Store) -> None:
    """Valid values are not a binding. `binding_now` asks the store as well as §10.3.

    Two questions because they fail differently: the values can match perfectly while no row
    exists, which is an approval somebody built and never persisted.
    """
    check = ledger.binding_now(store, approval())
    assert check.valid is False
    assert any("no live approval row" in reason for reason in check.reasons)


def test_a_checklist_completion_is_refused_before_the_row_is_attempted(store: B8Store) -> None:
    """§18's row enforced in the application *and* in SQL; this proves the application half.

    `ChecklistIncomplete` rather than an `IntegrityError` means the caller gets the unchecked item
    names back, which is the actionable half — and `sb_tag_checklist`'s `CHECK` is still there.
    """
    found = classify_alpha({"expression": "rank(close)", "dataset_categories": ("analyst",)},
                           ["f1"], tags=[REQUIRED_TAG])
    checklist = build_tag_checklist("cand-1", found, issued_at="t0")
    opened = ledger.open_checklist(store, checklist, created_at="t1")
    assert opened.written is True and opened.complete is False
    assert opened.unchecked_count == checklist.item_count

    with pytest.raises(ChecklistIncomplete) as raised:
        ledger.record_checklist_completion(
            store, checklist, completed_by="Ritesh Moger", completed_at="t2"
        )
    assert "unchecked" in str(raised.value)

    ticked = checklist
    for item in checklist.items:
        ticked = check_item(ticked, item.key, checked_by="Ritesh Moger", checked_at="t2")
    with pytest.raises(ChecklistIncomplete):
        ledger.record_checklist_completion(store, ticked, completed_by="  ", completed_at="t3")

    done = ledger.record_checklist_completion(
        store, ticked, completed_by="Ritesh Moger", completed_at="t3"
    )
    assert done.written is True and done.complete is True
    stored = ledger.stored_checklist(store, checklist.checklist_id)
    assert stored is not None and str(stored["completed_by"]) == "Ritesh Moger"


def test_ticking_an_item_does_not_open_a_new_checklist(store: B8Store) -> None:
    """`checklist_id` is over the procedure's shape, not over the boxes.

    An id that moved as the boxes were ticked would write one row per tick, and §22's replay
    collapse would then never fire for the thing it exists for.
    """
    checklist = build_tag_checklist("cand-1", issued_at="t0")
    ticked = check_item(checklist, checklist.items[0].key, checked_by="Ritesh Moger",
                        checked_at="t1")
    assert ticked.checklist_id == checklist.checklist_id
    assert ticked.items[0].checked_by == "Ritesh Moger"
    with pytest.raises(ChecklistIncomplete):
        check_item(checklist, "not_an_item", checked_by="Ritesh Moger", checked_at="t1")
    with pytest.raises(ChecklistIncomplete):
        check_item(checklist, checklist.items[0].key, checked_by="", checked_at="t1")


# =============================================================================
# Case 191 — E-34: both labels, and the classifier does not pick
# =============================================================================

def test_ambiguous_classification_returns_both_labels() -> None:
    """Case 191: a one-dataset alpha inside Power Pool's caps is both, and stays both.

    `2.md:2790` is the platform naming this case itself. F-22 says this module does not pick, so
    `AMBIGUOUS` is the verdict and the labels are both in the tuple — a classifier that chose
    would be choosing which quota bucket a human spends.
    """
    found = classify_alpha({"expression": "rank(close)", "dataset_categories": ("analyst",)},
                           ["anl4_rev_up"])
    assert found.verdict is ClassLabel.AMBIGUOUS
    assert found.ambiguous is True
    assert found.label_names == ("POWER_POOL", "ATOM")
    assert found.hybrid_name == "POWER_POOL+ATOM"
    assert any("F-22" in reason for reason in found.reasons)


def test_the_classifier_has_no_way_to_pick() -> None:
    """The absence is structural: there is no name on the type through which a pick could arrive.

    A `primary_label` property would be picked by the first UI that needed one string, and the
    reason E-34 exists is that the platform's own hybrid case has no single right answer.
    """
    for name in ("primary_label", "best_label", "label", "pick", "resolve"):
        assert not hasattr(Classification, name), f"Classification.{name} exists"
    assert "tie_break" not in (SUBMISSION_DIR / "classifier.py").read_text(encoding="utf-8")


def test_a_hybrid_escapes_the_pure_power_pool_bucket() -> None:
    """U-10: the hybrid spends the daily alpha bucket, and the Quartermaster owns that."""
    found = classify_alpha({"expression": "rank(close)", "dataset_categories": ("analyst",)},
                           ["anl4_rev_up"])
    bucket, escaped = quota_bucket_for(list(found.labels))
    assert escaped is True and bucket is None
    assert found.hybrid_escape is True and found.quota_bucket is None
    pure, pure_escaped = quota_bucket_for([ClassLabel.POWER_POOL])
    assert pure_escaped is False and pure is not None


def test_a_tag_is_evidence_and_not_authority() -> None:
    """A tagged alpha over B1's caps is not Power Pool: the platform's caps decide.

    The tag is still recorded in the reasons, because "a human selected Power Pool and the caps
    say no" is a different situation from "nobody selected it" and both need saying.
    """
    over_cap = {"expression": "+".join(f"ts_mean(f{index},{index})" for index in range(1, 12)),
                "dataset_categories": ("analyst",)}
    fields = [f"f{index}" for index in range(1, 12)]
    found = classify_alpha(over_cap, fields, tags=[REQUIRED_TAG])
    assert ClassLabel.POWER_POOL not in found.labels
    assert any(REQUIRED_TAG in reason for reason in found.reasons)
    eligible, reasons = power_pool_eligible(str(over_cap["expression"]), fields)
    assert eligible is False and reasons


def test_an_absent_expression_is_unknown_rather_than_regular() -> None:
    """`REGULAR` is a positive finding; `UNKNOWN` is an absence. Collapsing them loses the fetch.

    An alpha classified `REGULAR` because nobody supplied its expression would be filed against a
    quota bucket on the strength of a missing input.
    """
    found = classify_alpha(None, [])
    assert found.verdict is ClassLabel.UNKNOWN
    assert found.labels == ()
    assert any("UNKNOWN rather than REGULAR" in reason for reason in found.reasons)
    assert build_tag_checklist("cand-1", found).classification is ClassLabel.UNKNOWN


def test_atom_reads_b1s_dataset_cap() -> None:
    """`ATOM_MAX_DATASETS` is B1's number, and the eligibility test is against it (U-16)."""
    assert ATOM_MAX_DATASETS == int(ATOM["max_datasets"])
    assert POWER_POOL_MAX_FIELDS == int(POWER_POOL["max_data_fields"])
    assert POWER_POOL_MAX_OPERATORS == int(POWER_POOL["max_operators"])
    assert MANDATORY_OS_TESTS == tuple(OS_TESTS_MANDATORY)
    ok, reasons = atom_eligible(("analyst",))
    assert ok is True and reasons
    over, _reasons = atom_eligible(("analyst", "pv"))
    assert over is False


# =============================================================================
# Case 192 — the board: `WARN_OS` is a third state, not a shade of `PASS`
# =============================================================================

def test_board_never_collapses_warn_os() -> None:
    """Case 192, §3.1's must-not for `board.py`, and §30.4/U-4's reason for it.

    An alpha at 0.09 clears the submission gate and fails the mandatory OS Weight test. Both are
    true at once, and a board that rendered either one alone would be telling a human to spend a
    submission or to abandon an alpha for the wrong reason.
    """
    board = build_board("cand-1", ladder(max_weight=0.09), config={"expression": "rank(close)"},
                        fields=["f1"])
    assert board.weight_band is WeightVerdict.WARN_OS
    assert board.warns_os is True
    note = weight_note(board.weight_band, board.ladder)
    assert str(WEIGHT_LIMIT_OS_MANDATORY) in note and str(WEIGHT_LIMIT_IS_SUBMISSION) in note
    assert "passes the submission gate" in note and "fails the mandatory OS Weight test" in note
    assert any("U-4" in reason for reason in board.reasons)


def test_the_four_bands_produce_four_different_sentences() -> None:
    """Four bands in, four distinct notes out: no two of them can be read as the same answer.

    This is the collapse case 192 forbids, tested as a counting fact. A `WARN_OS` that shared its
    sentence with `PASS` would be a collapse however the enum was spelled.
    """
    bands = {}
    for weight in (0.04, 0.09, 0.5, None):
        report = ladder(max_weight=weight)
        bands[report.weight_band] = weight_note(report.weight_band, report)
    assert set(bands) == {WeightVerdict.PASS, WeightVerdict.WARN_OS, WeightVerdict.FAIL_IS,
                         WeightVerdict.UNKNOWN}
    assert len(set(bands.values())) == 4
    assert "not a pass" in bands[WeightVerdict.UNKNOWN]


def test_the_board_offers_no_boolean_about_the_weight() -> None:
    """No `weight_ok` for a UI to reach for. The band is three-valued and stays three-valued."""
    for name in ("weight_ok", "weight_pass", "weight_passes", "passes_weight", "submittable"):
        assert not hasattr(BoardView, name), f"BoardView.{name} exists"
    assert not hasattr(BoardView, "submit")


def test_the_board_enumerates_what_it_could_not_read() -> None:
    """E-5: a board over a partial packet shows *what* is missing, not a shorter ladder.

    "Step 8 has no verdict" is a symptom; "subuniverse_sharpe was not measurable" is the thing to
    go and fetch, and only one of them tells a human whether to tune or to fetch.
    """
    report = ladder(sharpe=None)
    board = build_board("cand-1", report)
    assert board.not_evaluated, "some steps could not be evaluated"
    named = {entry.what for entry in board.missing}
    assert any("step" in what for what in named)
    assert "classification" in named, "an unclassifiable board says so"
    for entry in board.missing:
        assert entry.why and entry.blocks, "each gap names its reason and what it blocks"
    assert any("E-5" in reason for reason in board.reasons)


def test_clears_at_none_is_not_a_dash() -> None:
    """E-19: clearing no grade and clearing 0.75 are different facts and stay different types."""
    report = ladder(sharpe=None)
    board = build_board("cand-1", report)
    assert board.clears_at is None
    assert any("E-19" in reason for reason in board.reasons)
    cleared = build_board("cand-1", ladder())
    assert isinstance(cleared.clears_at, str)


def test_a_board_without_a_ladder_is_refused_rather_than_synthesised() -> None:
    """An absent ladder would render as nine passes, which is the worst available default."""
    with pytest.raises(ValueError) as raised:
        build_board("cand-1", None)
    assert "nine passes" in str(raised.value)


def test_a_stale_approval_appears_on_the_board_but_does_not_bind() -> None:
    """`approved` needs a row *and* a passing revalidation, because either alone is a lie.

    An approval with no revalidation is yesterday's signature; a passing revalidation with no row
    is a candidate nobody approved. The stale one is still shown, with the reason it lapsed.
    """
    bound = approval()
    check = revalidate(bound, dict(APPROVED, configuration_hash=digest("moved")))
    board = build_board("cand-1", ladder(), config={"expression": "rank(close)"},
                        fields=["f1"], approval=bound, binding=check)
    assert board.approval is bound
    assert board.approved is False
    assert any("configuration_hash changed" in reason for reason in board.reasons)

    unrevalidated = build_board("cand-1", ladder(), config={"expression": "rank(close)"},
                                fields=["f1"], approval=bound)
    assert unrevalidated.approved is False
    assert any("has not been revalidated" in reason for reason in unrevalidated.reasons)


def test_a_bound_and_revalidated_approval_reads_as_approved() -> None:
    """The positive case, so `approved` is a fact about two things rather than always `False`."""
    bound = approval()
    board = build_board("cand-1", ladder(), config={"expression": "rank(close)"},
                        fields=["f1"], approval=bound, binding=revalidate(bound, APPROVED))
    assert isinstance(board.binding, BindingCheck) and board.binding.valid is True
    assert board.approved is True


def test_the_board_says_its_own_last_word() -> None:
    """Every board ends by saying that deciding is a human act in the platform's UI (§18)."""
    board = build_board("cand-1", ladder())
    assert any("no submit() in B8" in reason for reason in board.reasons)


def test_an_undescribed_packet_is_not_nineteen_missing_record_sets() -> None:
    """E-5's enumeration is meant to be read, so an empty `available` reports nothing.

    Nineteen names for a caller that did not say what it had would bury the gaps that were
    actually measured — and the remedy for "nobody described the packet" is not nineteen fetches.
    """
    assert missing_record_sets(()) == ()
    partial = missing_record_sets(["pnl"])
    assert partial and "pnl" not in partial
    assert missing_record_sets(["not-a-record-set"]) != ()


def test_missing_evidence_does_not_report_steps_masked_by_an_earlier_failure() -> None:
    """The platform stopped; nothing after the stop is absent, and nine gaps for one failure
    is the summary this function exists to avoid."""
    report = ladder(sharpe=SHARPE_MIN[1] * 0.1)
    assert report.first_failure is not None
    gaps = missing_evidence(report)
    masked = {entry.what for entry in gaps if entry.what.startswith("step")}
    assert masked == set(), f"masked steps were reported as missing: {masked}"


def test_rationale_ok_measures_a_length_and_says_so() -> None:
    """B1's `requires_rationale_chars` is a length, not a quality bar, and the note says which."""
    short_ok, short_length, short_note = rationale_ok("too short")
    assert short_ok is False and short_length == len("too short")
    assert str(RATIONALE_MIN_CHARS) in short_note
    long_ok, long_length, _note = rationale_ok("y" * (RATIONALE_MIN_CHARS + 1))
    assert long_ok is True and long_length == RATIONALE_MIN_CHARS + 1
    absent_ok, absent_length, _absent_note = rationale_ok(None)
    assert absent_ok is False and absent_length == 0


# =============================================================================
# The package surface
# =============================================================================

def test_the_writer_is_not_re_exported() -> None:
    """`submission_ledger` follows `gate_ledger`, `council_ledger`, `sweep_ledger` and the rest.

    A caller that persists an approval says `core.submission.submission_ledger` in its import
    line, where a reviewer sees it.
    """
    import core.submission as package

    for name in ("record_approval", "record_withdrawal", "binding_now", "open_checklist"):
        assert name not in package.__all__
        assert not hasattr(package, name), f"{name} is reachable from core.submission"
    assert "submission_ledger" not in package.__all__
    for name in ledger.__all__:
        assert name not in package.__all__, f"{name} leaked into the package surface"
    with pytest.raises(ImportError):
        exec("from core.submission import record_approval")
    assert hasattr(ledger, "record_approval"), "the writer exists; it is just not re-exported"


def test_every_module_lists_its_surface_in_house_order() -> None:
    """Constants, then types, then functions — the same order as the rest of B8."""
    import importlib

    import core.submission as package

    modules = [package] + [
        importlib.import_module(f"core.submission.{name[:-3]}")
        for name in (*PURE_MODULES, "submission_ledger.py")
    ]
    for module in modules:
        exported = list(getattr(module, "__all__", []))
        assert exported == sorted(exported, key=_export_order), f"{module.__name__}.__all__"
        for name in exported:
            assert hasattr(module, name), f"{module.__name__} exports a missing {name}"


def test_the_package_surface_matches_the_modules_it_re_exports() -> None:
    """Nothing on `core.submission` that no module owns, which is how a stale export survives."""
    import importlib

    import core.submission as package

    owned: set[str] = set()
    for name in PURE_MODULES:
        owned.update(getattr(importlib.import_module(f"core.submission.{name[:-3]}"), "__all__", []))
    assert set(package.__all__) <= owned
    assert set(package.__all__) == set(package.__all__), "no duplicates"
    assert len(package.__all__) == len(set(package.__all__))


def test_the_errors_are_one_family_under_b8error() -> None:
    """One base per stage, so a caller can catch the layer without catching everything."""
    from core.b8_errors import B8Error

    for error in (ApprovalIncomplete, ApprovalInvalidated, ApprovalNotHuman, ChecklistIncomplete):
        assert issubclass(error, SubmissionError)
        assert issubclass(error, B8Error)
        assert getattr(error, "code", "") not in ("", None)
    assert SubmissionError.code == "SUBMISSION_ERROR"
