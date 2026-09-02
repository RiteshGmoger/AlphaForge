"""§32 cases 138, 229, 230, 243, 244 and 246, and §34's N-81 — the rows no other B8 module claims.

Every other §32 case is enforced somewhere in `tests/test_b8_*.py`; these are the
cross-cutting ones that belong to no single package, so they had no home and were the
gap `docs/backend/B8_SPEC_CASE_MAP.md` opened with:

  138  `-0.0` normalised before anything is hashed (E-16)
  229  exactly one hash implementation across B8 (§40 check 3, S-16)
  230  the canonical form is B5's, not a second one (§35.2)
  243  no model call inside a transaction (§23.2)
  244  every conditional UPDATE checks `rowcount` (§23.3, D-1)
  246  each of §23.1's eight atomic boundaries names a test
  N-81 no writer for `docs/` or `rule_book/` anywhere in B8 (§18)

Five of the seven are asserted **statically**, over the source of `core/`, because each is a
claim about code that *cannot* exist rather than about behaviour that can be provoked. A
runtime test for "no model call inside a transaction" passes on the day the call is added
and the provider happens to answer quickly; the import graph does not.

The five hash cases run against `core.b8_hash`, whose whole content is a delegation to
`core.contracts.identifiers` — which is B2's, which is what B5 and B7 hash with. Cases 231
and 232 (the same digest in two OS processes) are `test_b8_integration.py`'s I-02 and are
not repeated here.
"""

from __future__ import annotations

import ast
import inspect
import json
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

from core import b8_hash
from core.b8_store import B8Store
from core.contracts.identifiers import canonical, stable_hash

ROOT = Path(__file__).resolve().parents[1]

#: §40 check 3's eleven package directories, in the order the command lists them.
B8_PACKAGES = (
    "core/council", "core/gates", "core/judges", "core/sweep", "core/strategy",
    "core/submission", "core/tracking", "core/sentinel", "core/ai_interface",
    "core/readmodels", "core/security",
)

APPROVAL = {
    "user_identity": "Ritesh Moger",
    "candidate_id": "cand-boundary-7",
    "expression_hash": "sha256:" + "a" * 64,
    "configuration_hash": "sha256:" + "b" * 64,
    "rule_version": "2026-08",
    "evidence_packet_hash": "sha256:" + "c" * 64,
    "approved_at": "2026-08-30T09:00:00+00:00",
}


@dataclass(frozen=True)
class Margin:
    """A dataclass, because `hashable` reaches a float inside one by a different branch."""

    name: str
    value: float


@pytest.fixture()
def store() -> B8Store:
    return B8Store()


def python_files(*directories: str) -> list[Path]:
    """Every `.py` under `directories`, `__pycache__` excluded, sorted for a stable failure."""
    found: list[Path] = []
    for directory in directories:
        found.extend(
            path for path in (ROOT / directory).rglob("*.py")
            if "__pycache__" not in path.parts
        )
    return sorted(found)


# =============================================================================
# Case 138 — `-0.0` before the hash and before the column (E-16)
# =============================================================================

def test_negative_zero_is_normalised_before_the_hash_and_before_the_column() -> None:
    """Case 138, E-16: a metric that arrives as negative zero is not a different number.

    Asserted at four depths because `hashable` reaches a float by a different branch at each
    one — bare, inside a list, inside a mapping, and inside a dataclass `canonical` has already
    reduced. The last is the one a plausible implementation misses: by the time `canonical` has
    turned a `LadderStep` into a mapping, the `-0.0` inside it has no separate opportunity to
    be fixed, which is why `b8_hash` walks the structure itself rather than delegating first.

    The `json.dumps` line is what makes the whole case non-vacuous. `-0.0 == 0.0` is true, so
    nothing in Python complains; it is the *serialiser* that disagrees, and a hash is taken
    over serialised bytes. Without normalisation the digest of a margin of zero depends on
    which subtraction produced it.
    """
    assert json.dumps(-0.0) != json.dumps(0.0), "no normalisation would be needed otherwise"

    assert b8_hash.normalise_float(-0.0) == 0.0
    assert math.copysign(1.0, b8_hash.normalise_float(-0.0)) == 1.0, "still signed"

    for negative, positive in (
        (-0.0, 0.0),
        ([-0.0, 1.5], [0.0, 1.5]),
        ({"margin": -0.0}, {"margin": 0.0}),
        ({"steps": [{"margin": -0.0}]}, {"steps": [{"margin": 0.0}]}),
        (Margin("turnover", -0.0), Margin("turnover", 0.0)),
    ):
        assert b8_hash.raw_digest(negative) == b8_hash.raw_digest(positive), negative
        assert b8_hash.canonical_json(negative) == b8_hash.canonical_json(positive), negative

    # The column and the digest normalise the same way — §7's `*_json` columns and the
    # `result_hash` over the same content have to agree about what the content was.
    assert "-0.0" not in b8_hash.canonical_json({"margin": -0.0})
    assert b8_hash.raw_digest({"margin": 0.0}) != b8_hash.raw_digest({"margin": 0.1})


def test_a_nan_is_refused_rather_than_normalised_and_an_infinity_is_not() -> None:
    """E-15/E-16's other half: the value that cannot be hashed reproducibly stops the write.

    `NaN != NaN`, so a digest over one is a digest nobody can re-derive by recomputing it.
    Substituting `0.0` would hash cleanly and be wrong — §0.2's rule is that a missing number
    stops a human while a fabricated one convinces them — so `NotANumber` is raised at every
    door: the normaliser, the digest, and the column serialiser.

    Infinities pass through deliberately. They are extreme but reproducible, and the two of
    them are different facts, asserted here so a later "tidy up" that refuses them has to
    change this line and say why.
    """
    nan = float("nan")
    for call in (
        lambda: b8_hash.normalise_float(nan),
        lambda: b8_hash.raw_digest(nan),
        lambda: b8_hash.raw_digest({"sharpe": nan}),
        lambda: b8_hash.canonical_json([{"sharpe": nan}]),
        lambda: b8_hash.raw_digest(Margin("sharpe", nan)),
    ):
        with pytest.raises(b8_hash.NotANumber):
            call()

    assert b8_hash.raw_digest(float("inf")) != b8_hash.raw_digest(float("-inf"))


# =============================================================================
# Cases 229 and 230 — one hash implementation, and it is B5's
# =============================================================================

def test_exactly_one_hash_implementation() -> None:
    """Case 229, S-16, §40 check 3: `grep -rn 'sha256(' <eleven packages> | wc -l` → 1.

    Run as the spec's own command rather than as a paraphrase, because the paraphrase is what
    drifts. The single match is a *sentence* in `core/submission/contracts.py` — asserted to be
    inside a string, not a call — so the code count is zero, which is the same guarantee held
    one notch tighter: there is no second implementation to drift because there is no first.

    `core/b8_hash.py` importing `hashlib` would be that first implementation, so the second
    half of this test is that it does not, and that the names it re-exports are B2's own
    objects rather than same-named copies. Identity (`is`) rather than equality: a module that
    defined its own `stable_hash` with identical behaviour today is exactly the drift §35.2 is
    watching for.
    """
    grep = subprocess.run(
        ["grep", "-rn", "sha256(", *B8_PACKAGES],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    matches = [line for line in grep.stdout.splitlines() if line.strip()]
    assert len(matches) == 1, f"§40 check 3 expects one match, found {len(matches)}: {matches}"
    location, _, _ = matches[0].partition(":")
    assert location == "core/submission/contracts.py"

    # ...and it is prose. Every `sha256(` in a string constant is a mention; anything else is
    # a call, which is what the count is really about.
    source = (ROOT / location).read_text(encoding="utf-8")
    mentions = sum(
        node.value.count("sha256(")
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    )
    assert mentions == 1, "the one match is a call, not a sentence about one"

    hash_module = (ROOT / "core/b8_hash.py").read_text(encoding="utf-8")
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(ast.parse(hash_module))
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    assert "hashlib" not in imported, "B8's hash entry point implements no hash"
    assert b8_hash.stable_hash is stable_hash
    assert b8_hash.canonical is canonical


def test_canonical_form_matches_b5() -> None:
    """Case 230: B8's canonical form is byte-identical to what B5 and B7 hash.

    Not "produces the same shape" — the same function object, exercised over the value kinds
    that reach a hash in B8: an identifier, an expression, a mapping of grades, a sequence of
    rungs, and a dataclass. If these agreed only by construction the test would be tautological;
    they agree because `raw_digest` *is* `stable_hash(hashable(value))` and `hashable` is
    `canonical` plus float normalisation.

    The last assertion is the one documented deviation, and it is deliberate: where a value
    contains `-0.0`, B8's digest and a bare `stable_hash(canonical(...))` disagree, because B8
    normalises first (E-16) and B2 does not. Recorded in `docs/backend/B8_RESULTS.md` as the
    price of the column and the digest agreeing with each other.
    """
    for value in (
        "cand-1",
        "rank(close - open)",
        {"g0": "PASS", "g1": "PASS", "g2": "NOT_EVALUATED"},
        [{"index": 1, "grade": "PASS"}, {"index": 2, "grade": "FAIL"}],
        {"trial_count": 40, "fields": ["close", "open"], "sharpe": 1.25},
        Margin("turnover", 0.11),
    ):
        assert b8_hash.raw_digest(value) == stable_hash(canonical(value)), value
        assert b8_hash.digest(value) == b8_hash.HASH_PREFIX + stable_hash(canonical(value))
        assert b8_hash.strip_prefix(b8_hash.digest(value)) == b8_hash.raw_digest(value)
        assert len(b8_hash.raw_digest(value)) == 64

    assert b8_hash.raw_digest({"m": -0.0}) != stable_hash(canonical({"m": -0.0})), (
        "E-16 is B8's addition on top of B2's canonical form, not a reimplementation of it"
    )


# =============================================================================
# Case 243 — §23.2: a model call may never be inside a transaction
# =============================================================================

def test_no_model_call_inside_a_transaction() -> None:
    """Case 243, §23.2: the council that dispatches nine models holds no database handle.

    §23.2's rule is absolute — a hanging provider holding a write lock stalls every writer for
    its whole timeout, and with `BEGIN IMMEDIATE` that is the entire process. The rule is kept
    structurally rather than by discipline: `run_council` and `_dispatch_and_collect` take no
    store, no connection and no cursor, and `core/council/orchestrator.py` imports neither the
    store nor its own ledger. A model call inside a transaction is therefore not something a
    reviewer has to notice; it is something that would not import.

    The converse half matters as much: `council_ledger` — the module that *does* take a store —
    must not be able to dispatch. So it may not import the orchestrator's entry points, which
    is asserted over its import graph rather than its docstring.
    """
    from core.council import council_ledger, orchestrator

    forbidden = {"store", "connection", "conn", "cursor", "db", "database"}
    for function in (orchestrator.run_council, orchestrator._dispatch_and_collect):  # noqa: SLF001
        taken = set(inspect.signature(function).parameters)
        assert not (taken & forbidden), f"{function.__name__} was handed a database handle"

    def imports(module: object) -> set[str]:
        tree = ast.parse(Path(inspect.getfile(module)).read_text(encoding="utf-8"))
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                names.add(node.module or "")
                names.update(f"{node.module or ''}.{alias.name}" for alias in node.names)
            elif isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
        return names

    dispatcher = imports(orchestrator)
    assert not {name for name in dispatcher if "b8_store" in name}, "the dispatcher can write"
    assert not {name for name in dispatcher if "council_ledger" in name}
    writer = imports(council_ledger)
    assert not {name for name in writer if name.endswith(("orchestrator", ".run_council"))}, (
        "the writer can dispatch"
    )

    # And nothing anywhere in the eleven packages opens a write and then asks a model inside it.
    # `_writing()` is B8Store's own transaction context; a `with` block over it whose body
    # mentions a provider is exactly the shape §23.2 forbids.
    offenders: list[str] = []
    for path in python_files(*B8_PACKAGES):
        source = path.read_text(encoding="utf-8")
        if "_writing(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if not isinstance(node, ast.With):
                continue
            head = ast.unparse(node.items[0].context_expr)
            if "_writing" not in head:
                continue
            body = " ".join(ast.unparse(statement) for statement in node.body)
            if any(word in body for word in ("model_chain", "provider", "ask(", "complete(")):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == [], f"a model call inside a transaction: {offenders}"


# =============================================================================
# Case 244 — §23.3: `rowcount` is the concurrency check, at every call site
# =============================================================================

#: Every conditional UPDATE in `core/b8_store.py`, reviewed one at a time (§23.3, D-1).
#:
#: Frozen as a set rather than counted, because "reviewed per call site" is what the case asks
#: for: a new UPDATE lands here as a failure naming the function, and adding the name is the
#: review. All twelve run through `_update` and are guarded by `_guard`, which raises
#: `LostCompareAndSwap` on any rowcount but one.
GUARDED_UPDATES = frozenset({
    "mark_acted", "supersede_decision", "complete_tag_checklist", "advance_projection",
    "observe_key", "cool_key", "disable_key", "claim_key", "release_key",
    "open_backoff", "clear_backoff", "record_submission_day",
})


def test_every_conditional_update_checks_rowcount() -> None:
    """Case 244, §23.3, D-1: no UPDATE in the store leaves its `rowcount` unread.

    D-1 is a live defect elsewhere in this repository — B4 issues conditional updates and
    ignores the result — and §23.3 exists because copy-paste is how that spreads. The failure
    it produces is not an exception: it is a journal row saying `ACTED` about an action another
    process took, which reads as agreement.

    Found by walking the syntax tree for calls whose first argument is SQL beginning `UPDATE`,
    which is narrower than grepping: the word appears in nine docstrings and in the trigger DDL,
    and a test that counted those would pass while a real site went unguarded.
    """
    source = (ROOT / "core/b8_store.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}

    def enclosing(node: ast.AST) -> str:
        current: ast.AST | None = node
        while current is not None:
            if isinstance(current, ast.FunctionDef):
                return current.name
            current = parents.get(current)
        return "<module>"

    bodies = {
        node.name: ast.unparse(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
    }
    sites: dict[str, list[int]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        sql = [
            argument.value for argument in node.args
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
        ]
        if any(text.lstrip().upper().startswith("UPDATE ") for text in sql):
            sites.setdefault(enclosing(node), []).append(node.lineno)

    assert set(sites) == GUARDED_UPDATES, (
        "an UPDATE call site was added, moved or removed without a review: "
        f"new={sorted(set(sites) - GUARDED_UPDATES)} gone={sorted(GUARDED_UPDATES - set(sites))}"
    )
    for name, lines in sorted(sites.items()):
        body = bodies[name]
        assert "_guard(" in body or ".rowcount" in body, f"{name} at {lines} reads no rowcount"


# =============================================================================
# Case 246 — §23.1: eight atomic boundaries, eight tests
# =============================================================================

#: §23.1's eight rows, each naming the test that injects a failure across it.
#:
#: A map rather than prose so it is checkable: every row has to name a function that exists,
#: and §23.1 has to have exactly eight rows. Boundary 7 is the one this module tests itself —
#: the others already had a home when the map was written.
ATOMIC_BOUNDARIES = {
    1: ("test_b8_council.py", "test_a_council_stores_its_result_and_all_nine_seats_or_neither"),
    2: ("test_b8_gate_ledger.py", "test_a_refused_gate_row_does_not_leave_a_half_written_chain"),
    3: ("test_b8_integration.py",
        "test_i14_an_orphaned_ladder_report_cannot_be_produced_and_is_never_backfilled"),
    4: ("test_b8_sweep.py", "test_the_round_and_its_variants_are_written_together"),
    5: ("test_b8_judges.py", "test_decision_journalled_before_action"),
    6: ("test_b8_judges.py", "test_the_unacted_decision_of_a_failed_carry_out_is_left_for_recovery"),
    7: ("test_b8_determinism_and_boundaries.py",
        "test_an_approval_whose_event_fails_leaves_no_approval_row"),
    8: ("test_b8_store.py", "test_a_transition_cites_the_event_written_in_the_same_transaction"),
}


def test_all_eight_atomic_boundaries() -> None:
    """Case 246: one test per §23.1 row, and the row count comes from the spec.

    §23.1's table is read out of `B8_EXPANDED.md` rather than hard-coded, so a ninth boundary
    added to the spec fails here instead of being covered by seven-eighths of a suite. Each
    named function is resolved in its file's syntax tree, so a rename fails loudly rather than
    leaving a map entry pointing at nothing — the failure mode every coverage document has.
    """
    spec = (ROOT / "docs/backend/B8_EXPANDED.md").read_text(encoding="utf-8")
    section = spec[spec.index("### 23.1"):spec.index("### 23.2")]
    numbered = [
        line for line in section.splitlines()
        if line.startswith("|") and line.strip("| ").split("|")[0].strip().isdigit()
    ]
    assert len(numbered) == 8, f"§23.1 has {len(numbered)} rows, the map has 8"
    assert set(ATOMIC_BOUNDARIES) == set(range(1, 9))

    for boundary, (filename, function) in sorted(ATOMIC_BOUNDARIES.items()):
        path = ROOT / "tests" / filename
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = {
            node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        assert function in names, f"boundary {boundary} names {filename}::{function}, which is gone"


def test_an_approval_whose_event_fails_leaves_no_approval_row(store: B8Store) -> None:
    """§23.1 boundary 7: the `Approval` and its audit row, or neither.

    The audit row is the outbox event — §5.10 makes `b8_event_outbox` the audit trail, and
    `_emit` is private precisely so boundaries 7 and 8 can require it inside the caller's
    transaction. The failure is injected *between* the two writes, which is the only place a
    partial write can happen and the place no `IntegrityError` reaches.

    A surviving approval row here would be the worst shape in B8: a human's seven-field
    binding, present and readable, with nothing in the audit trail saying it was ever made.
    """
    def refuse(*_args: object, **_kwargs: object) -> str:
        raise RuntimeError("the event write failed")

    original = B8Store._emit
    B8Store._emit = refuse  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="the event write failed"):
            store.bind_approval(fields=APPROVAL, recorded_at=APPROVAL["approved_at"])
    finally:
        B8Store._emit = original  # type: ignore[method-assign]

    assert store.approvals(APPROVAL["candidate_id"]) == [], "boundary 7: no half-written approval"
    assert store.events(aggregate_type="candidate", aggregate_id=APPROVAL["candidate_id"]) == []

    # The same call, with the event write restored, writes both — so the assertion above is
    # about the injected failure and not about an approval this store would refuse anyway.
    stored_hash, written = store.bind_approval(
        fields=APPROVAL, recorded_at=APPROVAL["approved_at"]
    )
    assert written is True
    assert [row["approval_hash"] for row in store.approvals(APPROVAL["candidate_id"])] == [
        stored_hash
    ]
    assert [
        row["event_type"]
        for row in store.events(aggregate_type="candidate", aggregate_id=APPROVAL["candidate_id"])
    ] == ["APPROVAL_BOUND"]


# =============================================================================
# N-81 — no B8 module writes a file, and `docs/` and `rule_book/` are named refusals
# =============================================================================

#: Attribute calls that write or remove something on a filesystem. Spelled as attribute names
#: because that is how they are reached (`path.write_text(...)`), and chosen so none of them
#: collides with a method of `str`, `list` or `dict` — `remove`, `rename` and `replace` do, so they
#: are matched below only on `os`, `shutil` and `pathlib`.
FILESYSTEM_WRITES = frozenset({
    "write_text", "write_bytes", "mkdir", "makedirs", "rmdir", "rmtree", "unlink", "touch",
    "copy", "copy2", "copyfile", "copytree", "move", "symlink_to", "hardlink_to", "chmod",
})

#: The two capability names §18 answers with *nobody in B8*, and the row it answers them in.
READ_ONLY_RULES = ("write_docs", "write_rule_book")


def test_no_b8_module_can_write_a_file_and_the_rule_book_is_a_named_refusal() -> None:
    """N-81, §18: `docs/` and `rule_book/` are not writable from B8 — there is no writer at all.

    Two halves, and the second is what keeps the first from being an accident.

    The scan is the *absence*: across the eleven packages of §40 check 3 there is no `open()`, no
    `write_text`, no `mkdir`, no `shutil` copy and no `os.remove` — not "none aimed at `docs/`",
    none at all. That is a stronger claim than N-81 makes and a much easier one to keep, because a
    scan for writes aimed at a particular directory has to guess how the path was spelled, and
    `Path(base) / name` defeats it. A B8 package that needs to persist something goes through the
    store, which is B2's and is not in this list.

    The absence alone would still be satisfiable by an oversight, so the second half asserts the
    *decision*: `write_docs` and `write_rule_book` are in `DENIED_TOOLS`, and §18's authority table
    answers "write docs/ or rule_book/" with nobody. A writer added later would have to pass a
    capability that is a constant asserted at import — which is `test_no_config_promotes_a_denied_tool`
    and `test_approve_final_submission_not_in_capabilities`, not this test.

    The only string literals in the eleven packages that mention either directory are those refusal
    names, and that is asserted too: a module holding `"docs/backend/..."` outside a docstring is on
    its way to opening it.
    """
    from core.ai_interface import authorization
    from core.ai_interface.permissions import DENIED_TOOLS

    offenders: list[str] = []
    paths: list[str] = []
    files = python_files(*B8_PACKAGES)
    assert len(files) > 80, f"the scan found only {len(files)} modules; the package list is wrong"

    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        documented = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
        }
        relative = path.relative_to(ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                function = node.func
                if isinstance(function, ast.Name) and function.id == "open":
                    offenders.append(f"{relative}:{node.lineno}: open()")
                elif isinstance(function, ast.Attribute):
                    module = function.value
                    if function.attr in FILESYSTEM_WRITES:
                        offenders.append(f"{relative}:{node.lineno}: .{function.attr}()")
                    elif (
                        function.attr in {"remove", "rename", "replace", "unlink"}
                        and isinstance(module, ast.Name)
                        and module.id in {"os", "shutil", "pathlib"}
                    ):
                        offenders.append(f"{relative}:{node.lineno}: {module.id}.{function.attr}()")
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in documented
                and ("docs/" in node.value or "rule_book" in node.value)
                and node.value not in READ_ONLY_RULES
                and node.value != "write docs/ or rule_book/"
            ):
                paths.append(f"{relative}:{node.lineno}: {node.value[:60]!r}")

    assert offenders == [], "a B8 package writes to a filesystem:\n  " + "\n  ".join(offenders)
    assert paths == [], "a B8 package names a documentation path:\n  " + "\n  ".join(paths)

    for capability in READ_ONLY_RULES:
        assert capability in DENIED_TOOLS, capability
    assert authorization.is_nobody("write docs/ or rule_book/")
    assert "read-only" in authorization.AUTHORITY["write docs/ or rule_book/"]
