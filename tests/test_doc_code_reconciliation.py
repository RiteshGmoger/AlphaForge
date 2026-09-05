"""`docs/DOC_CODE_RECONCILIATION.md` is evidence, so its tables are resolved rather than trusted.

Phase 1 of the recovery pass asks for every doc-vs-code discrepancy to be *recorded* rather than
silently patched. A record like that is only worth having if it stays true, and it decays in two
directions that are both silent:

* somebody implements one of the class-E absences, and the document still says nothing implements
  it — so the next reader re-derives a finding that was closed months ago, or worse, trusts it;
* somebody renames a registered event, and the document's "registered instead" column now points at
  a second name that does not exist either, which reads as a *worse* divergence than the real one.

So here the document is the input and the code is the oracle: each test parses one of its tables out
of the markdown and resolves every row against the live registries and DDL. A row that goes stale
fails. A row deleted to make a test pass shows up as a deletion inside an authoritative document,
which is exactly where a reviewer looks.

The audit ceiling is pinned for the same reason `min_passed` is pinned in the three review gates,
inverted: 127 unresolved references is a defect count, not a proof count, so the number may only
come down.
"""
from __future__ import annotations

import ast
import functools
import importlib.util
import re
import sys
from pathlib import Path

import pytest

from core.contracts.events import ALL_EVENT_TYPES, NEW_EVENT_TYPES
from core.governance.contracts import B5_EVENT_TYPES

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCUMENT = REPO_ROOT / "docs" / "DOC_CODE_RECONCILIATION.md"
TEXT = DOCUMENT.read_text(encoding="utf-8")

#: Every event name any registry in `core/` holds. Two modules define one — `core/contracts/events.py`
#: (whose per-part tuples all roll up into `ALL_EVENT_TYPES`) and `core/governance/contracts.py`. The
#: union is the right oracle because the document's claim is "no registry has it", and checking one
#: registry would turn B5's separate vocabulary into a false finding.
REGISTERED: frozenset[str] = frozenset(ALL_EVENT_TYPES) | frozenset(B5_EVENT_TYPES)

#: Every `CREATE TABLE` in `core/`, for F5's existence column. Scanned across the whole tree rather
#: than `core/governance/` alone: the claim in that table is "this table exists", and a table created
#: by a different part would still make the row wrong.
CORE_SOURCE = "\n".join(
    path.read_text(encoding="utf-8")
    for path in sorted((REPO_ROOT / "core").rglob("*.py"))
    if "__pycache__" not in path.parts
)


def _audit_module():
    """`scripts/doc_code_audit.py` by path, because `scripts/` is not an importable package.

    Same loader the gate tests use for `scripts/b8_review_gate.py`, and for the same reason: the
    script is executable rather than installed, and a test that shells out to it would measure its
    exit code instead of its constants.
    """
    spec = importlib.util.spec_from_file_location(
        "doc_code_audit", REPO_ROOT / "scripts" / "doc_code_audit.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _section(number: int) -> str:
    """One `## F<n> — …` section, up to the next heading of the same level."""
    match = re.search(rf"^## F{number} —.*?(?=^## |\Z)", TEXT, re.MULTILINE | re.DOTALL)
    assert match is not None, f"the document has no F{number} section"
    return match.group(0)


def _rows(body: str) -> list[list[str]]:
    """The data rows of every markdown table in one section.

    A table's header precedes its `|---|` separator, so nothing is collected until a separator has
    been seen — which also means a section with prose pipes in it contributes nothing rather than a
    row of nonsense.
    """
    rows: list[list[str]] = []
    in_body = False
    for line in body.splitlines():
        if not line.startswith("|"):
            in_body = False
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and all(cell and set(cell) <= {"-", ":"} for cell in cells):
            in_body = True
            continue
        if in_body:
            rows.append(cells)
    return rows


def _ticked(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def _first(cell: str) -> str:
    ticked = _ticked(cell)
    assert ticked, f"no backticked name in {cell!r}"
    return ticked[0]


F1_ROWS = _rows(_section(1))
F2_ROWS = _rows(_section(2))
F3_ROWS = _rows(_section(3))
F5_ROWS = _rows(_section(5))


def test_the_document_still_has_every_section_a_test_or_a_comment_cites() -> None:
    """The first twelve findings and four closing sections, checked as a set.

    Six call sites in `core/` and `tests/` say "Recorded in `docs/DOC_CODE_RECONCILIATION.md`"
    without naming a section, so a deleted section turns those into citations of a document that no
    longer contains the finding — the exact failure mode F10 catalogues for missing files.

    Twelve is a floor and not the count: the document is at F19. It is the range every one of those
    unnamed citations was written against, and a later finding is protected by whatever cites it.
    """
    missing = [number for number in range(1, 13) if f"\n## F{number} — " not in TEXT]
    assert missing == []
    for heading in (
        "## Classification",
        "## What changed in code during this pass",
        "## Open questions for a human",
        "## The ceiling",
    ):
        assert heading in TEXT, f"the document no longer has {heading!r}"
    assert F1_ROWS and F2_ROWS and F3_ROWS and F5_ROWS


@pytest.mark.parametrize("row", F1_ROWS, ids=lambda row: _first(row[0]))
def test_no_event_f1_reports_as_unregistered_is_in_any_registry(row: list[str]) -> None:
    """F1's operational claim: a §11 consumer cannot subscribe to these names.

    The table's third column is the document asserting `no` for itself, so it is checked too — a row
    that said `yes` would be a finding about nothing, and there is no reason for one to exist.
    """
    names = _ticked(row[0])
    assert names
    assert row[2] == "no", f"F1 row {names} no longer claims the name is unregistered"
    assert [name for name in names if name in REGISTERED] == []


@pytest.mark.parametrize("row", F2_ROWS, ids=lambda row: _first(row[0]))
def test_every_f2_row_is_exactly_a_transliteration(row: list[str]) -> None:
    """Class B is a *mechanical* relationship, and that is what makes it safe to leave alone.

    Asserting the case conversion — not merely that both names exist — is what separates F2 from F3:
    if a B5 event were ever genuinely renamed, this fails and the row belongs in the other table.
    """
    declared, registered = _first(row[0]), _first(row[1])
    assert declared not in REGISTERED
    assert registered in B5_EVENT_TYPES
    assert registered == "".join(part.capitalize() for part in declared.split("_"))


def test_f2_and_the_four_events_section_10_forgot_account_for_all_of_b5s_vocabulary() -> None:
    """Sixteen registered names = F2's twelve + §8.3 and §6.3's four. Closure, not a spot check.

    An equality here rather than a subset, because the point of the F2 table is to be *complete*: a
    seventeenth B5 event added without a row would otherwise be a divergence nobody recorded, which
    is how F2 came to exist in the first place.
    """
    unlisted = ("BudgetExhausted", "BudgetStateCorrupt", "ProgramBudgetExhausted", "LedgerSourcesDisagree")
    assert [name for name in unlisted if name not in B5_EVENT_TYPES] == []
    assert len(B5_EVENT_TYPES) == len(F2_ROWS) + len(unlisted)
    assert len(set(B5_EVENT_TYPES)) == len(B5_EVENT_TYPES)


def test_budget_reserved_is_registered_outside_b5s_own_vocabulary() -> None:
    """The seventeenth §10 name, and the one that is not a straight transliteration.

    B5 emits `BudgetReserved` more often than any other event and `B5_EVENT_TYPES` does not contain
    it. Harmless today because `ALL_EVENT_TYPES` is what `Event.__post_init__` validates against;
    recorded because a reader auditing B5's vocabulary from B5's own tuple will not find it.
    """
    assert "BudgetReserved" in NEW_EVENT_TYPES
    assert "BudgetReserved" not in B5_EVENT_TYPES
    assert "BudgetReserved" in ALL_EVENT_TYPES


@pytest.mark.parametrize("row", F3_ROWS, ids=lambda row: _first(row[0]))
def test_every_f3_row_names_an_absent_event_and_a_registered_replacement(row: list[str]) -> None:
    """Class C: the doc's name resolves to nothing and a differently-worded one carries the fact.

    *Every* backticked name in the second column is checked, not just the first, because three rows
    answer one declared name with two real ones — `AI_TOOL_CALLED` splits into `AI_TOOL_ALLOWED` and
    `AI_TOOL_DENIED`, which is a stronger design than the doc's and the reason that row is class C
    rather than a defect. `COUNCIL_DISAGREEMENT` is the row worth knowing about: its CamelCase
    transliteration *is* registered alongside `QUORUM_DISAGREEMENT`, so it is class B and C at once,
    and the parenthetical in the document is what keeps that visible.
    """
    declared = _first(row[0])
    replacements = _ticked(row[1])
    assert declared not in REGISTERED
    assert replacements
    assert [name for name in replacements if name not in REGISTERED] == []


#: The class-E absences the document states in prose rather than in a table, with the section that
#: claims each. An absence test, like `test_four_declared_reasons_are_defined_and_deliberately_never_emitted`
#: in `tests/test_governance_reason_codes.py`: implementing any of these is a scope decision, and the
#: day somebody makes it, this fails and names the row to delete.
DECLARED_AND_ABSENT: tuple[tuple[str, str], ...] = (
    # F3: a seat that finishes or times out leaves no event of its own. `SEAT_FAILED` exists, so the
    # failure path is recorded and the slow path is not — the pair that would matter in an incident.
    ("COUNCIL_SEAT_COMPLETED", "F3"),
    ("COUNCIL_SEAT_TIMEOUT", "F3"),
    ("SEAT_COMPLETED", "F3"),
    ("SEAT_TIMEOUT", "F3"),
    # F3: B8 §10 names with no mechanism anywhere.
    ("THIN_EVIDENCE", "F3"),
    ("GATE_INSUFFICIENT_TRIALS", "F3"),
    ("JUDGE_UNRESOLVED", "F3"),
    ("SWEEP_DIMENSION_REFUSED", "F3"),
    ("PYRAMID_MULTIPLIER_UNAVAILABLE", "F3"),
    ("AI_PROPOSAL_PREVIEWED", "F3"),
    ("DETERMINISM_DRIFT_DETECTED", "F3"),
    # F2: three B5 names that are not §10 or §11 rows and resolve to nothing in `core/`.
    ("WAIT_FOR_QUARTER", "F2"),
    ("NON_FINITE_STATISTIC", "F2"),
    ("GOVERNANCE_RECONCILED", "F2"),
    # F4: the code's claim, which is the correct one.
    ("REPLAY_MISMATCH", "F4"),
)


@pytest.mark.parametrize("name,section", DECLARED_AND_ABSENT, ids=[item[0] for item in DECLARED_AND_ABSENT])
def test_a_name_the_document_calls_absent_is_still_absent(name: str, section: str) -> None:
    assert name in _section(int(section[1:])), f"{section} no longer mentions {name}"
    assert name not in REGISTERED


def test_determinism_drift_has_a_registered_name_that_is_not_the_documented_one() -> None:
    """The one row above where "absent" would be misleading on its own.

    `DETERMINISM_DRIFT_DETECTED` is unregistered and `DETERMINISM_VIOLATION` is registered, so drift
    detection has an event and only the doc's spelling is missing. Pinned separately so the absence
    above is never read as "B8 cannot report drift".
    """
    assert "DETERMINISM_VIOLATION" in REGISTERED


@pytest.mark.parametrize("row", F5_ROWS, ids=lambda row: _first(row[0]))
def test_every_f5_table_row_agrees_with_the_ddl(row: list[str]) -> None:
    """§7.1's ten tables against the `CREATE TABLE` statements that actually run.

    The document's own yes/no column is the assertion, so this fails in both directions: a table that
    appears (somebody implements `gov_family_adjustment`) and a table that vanishes are both changes
    to what §7.1 means, and both need the row updated.
    """
    table, claimed = _first(row[0]), row[1]
    assert claimed in {"yes", "no"}, f"F5 row {table} has an unreadable existence column"
    created = re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{re.escape(table)}\b", CORE_SOURCE)
    assert (created is not None) is (claimed == "yes")


def test_f5s_three_unnamed_tables_exist_and_the_migration_scratch_table_does_not_persist() -> None:
    """The three tables the code creates and §7.1 does not name, plus the one that is not a table.

    `gov_attempt_ledger_migrated` also appears in a `CREATE TABLE`, and it is deliberately not a row
    in F5: the same transaction renames it over `gov_attempt_ledger`, so it never survives a
    connection. Pinned here so a future reader counting DDL statements does not add a fourth row.
    """
    for table in ("gov_attempt_ledger", "gov_audit_event", "gov_budget_program"):
        assert re.search(rf"CREATE TABLE (?:IF NOT EXISTS )?{table}\b", CORE_SOURCE)
    assert "ALTER TABLE gov_attempt_ledger_migrated RENAME TO gov_attempt_ledger" in CORE_SOURCE


def test_f4s_two_sentences_still_contradict_each_other() -> None:
    """The open question, pinned in the only form that cannot rot: both sentences, verbatim.

    This test fails the day a human answers open question 2, and that is the design. Whichever way it
    is answered, one of these two strings changes, and the row in F4 must come out of the document in
    the same commit. A divergence recorded in prose alone would quietly become a lie about the code.
    """
    results = (REPO_ROOT / "docs" / "backend" / "B8_RESULTS.md").read_text(encoding="utf-8")
    contracts = (REPO_ROOT / "core" / "readmodels" / "contracts.py").read_text(encoding="utf-8")
    assert "Registered, emitted nowhere, on purpose." in results
    assert "it is registered nowhere and emitted nowhere," in contracts
    assert "REPLAY_MISMATCH" not in REGISTERED


def test_f12s_confirmation_axis_helpers_are_still_the_dead_copy() -> None:
    """One policy, two definitions, and B5's is the one with no production caller.

    The sweep itself is protected — `NEVER_SWEEPABLE` is consulted in `core/sweep/enumerator.py`
    before the `Dimension` allow-list — so this is a drift risk rather than a hole: an axis added to
    B5's list would change nothing, which is the worst kind of false comfort in a governance module.
    Asserted as an absence of callers so that wiring B5's copy up *closes* the finding loudly.
    """
    callers = [
        path.relative_to(REPO_ROOT).as_posix()
        for path in sorted((REPO_ROOT / "core").rglob("*.py"))
        if "__pycache__" not in path.parts
        and "assert_sweep_axes_allowed" in path.read_text(encoding="utf-8")
    ]
    assert callers == ["core/governance/confirmation_firewall.py"]
    assert "NEVER_SWEEPABLE" in (REPO_ROOT / "core" / "sweep" / "enumerator.py").read_text(
        encoding="utf-8"
    )


def test_the_audit_reports_no_more_than_its_recorded_ceiling() -> None:
    """`scripts/doc_code_audit.py` run for real, because a ceiling nobody measures is a comment.

    Costs about one and a half seconds: it indexes every module in the code trees and resolves ~4,000
    backticked tokens across 45 documents. That is worth paying on every run — the failure it catches
    is a rename that orphans a documentation reference, and nothing else in the suite looks for one.

    `unparsed` is asserted empty separately from the count. A module that fails to parse silently
    removes every name it defines from the index, which would *raise* the unresolved count for
    reasons that have nothing to do with the documents.
    """
    audit = _audit_module()
    findings, counts, index = audit.audit()
    counted = [item for item in findings if item.doc not in audit.FORWARD_LOOKING]

    assert index.unparsed == []
    assert counts["claims"] > 3000
    assert len(counted) <= audit.MAX_UNRESOLVED
    assert audit.MAX_UNRESOLVED <= 127, "the ceiling only ever comes down"


def test_this_module_cannot_resolve_the_names_it_pins_as_absent() -> None:
    """The circularity guard, and it is here because this file created the problem it fixes.

    `DECLARED_AND_ABSENT` pins fourteen names by writing each one as a string. `scripts/doc_code_audit.py`
    indexes the string literals of every module under `tests/`, so on the first run after this file
    was added the unresolved count fell from 127 to 113 — fourteen documentation references started
    resolving against the test that asserts nothing implements them. Nothing had been reconciled.

    `NON_DEFINING_MODULES` skips this module's literals and keeps its AST names, and this test is
    what keeps the exemption honest: it fails if the entry is dropped, and it fails if the exemption
    is ever widened into "skip the file", because the module's own functions must still be indexed.
    """
    audit = _audit_module()
    assert __name__.split(".")[-1] == "test_doc_code_reconciliation"
    relative = "tests/test_doc_code_reconciliation.py"
    assert relative in audit.NON_DEFINING_MODULES
    assert audit.NON_DEFINING_MODULES[relative].strip()

    index = audit.build_index()
    quoted = [name for name, section in DECLARED_AND_ABSENT if section != "F4"]
    assert quoted, "nothing is pinned as absent, so this guard is measuring nothing"
    assert [name for name in quoted if name in index.literals] == []
    # F4's `REPLAY_MISMATCH` is excluded from the list above rather than exempted: it *is* a string
    # in the code — an error `code` at `core/readmodels/errors.py:90` and a `reason_code` at
    # `replay_guard.py:211` — and F4's claim is only that it is not a registered *event*. A name
    # existing somewhere and meaning what a document says are different questions, which is the
    # caveat this whole report opens with.
    assert "REPLAY_MISMATCH" in index.literals
    assert "REPLAY_MISMATCH" not in REGISTERED
    # The AST half still has to work: a document citing a test in this module must resolve.
    assert "test_this_module_cannot_resolve_the_names_it_pins_as_absent" in (
        index.functions_by_file[relative]
    )



def test_the_reconciliation_document_is_excluded_from_its_own_audit_with_a_stated_reason() -> None:
    """Auditing the report would double every finding it records.

    Every backticked name in the document is, by construction, a name that does not resolve — that is
    what the document *is*. It is not in `AUDITED_DOCS` and does not match `BACKEND_GLOB`, so it is
    already unscanned; the row in `EXCLUDED_REASONS` is there so the reason is on the record rather
    than being an accident of two list definitions, and this test is what keeps the two in step.
    """
    audit = _audit_module()
    key = "docs/DOC_CODE_RECONCILIATION.md"
    assert key in audit.EXCLUDED_REASONS
    assert audit.EXCLUDED_REASONS[key].strip()
    audited = [path.relative_to(REPO_ROOT).as_posix() for path in audit._audited_paths()]
    assert key not in audited
    assert all(reason.strip() for reason in audit.EXCLUDED_REASONS.values())


@functools.lru_cache(maxsize=1)
def _basenames() -> frozenset[str]:
    """Every filename in the repository, `.git` and build caches excluded."""
    skip = {".git", "__pycache__", ".venv", "venv", ".mypy_cache", ".pytest_cache", "node_modules"}
    return frozenset(
        path.name
        for path in REPO_ROOT.rglob("*")
        if path.is_file() and not skip & set(path.parts)
    )


@pytest.mark.parametrize("row", _rows(_section(10)), ids=lambda row: _first(row[0]))
def test_every_f10_artefact_is_still_missing(row: list[str]) -> None:
    """Class F, and the row to delete is the row that starts passing something else.

    Resolved by basename as well as by path, the same way `scripts/doc_code_audit.py` resolves a
    reference, so the two instruments cannot disagree about whether a file exists. Half of these are
    fixtures a future change might legitimately check in — at which point the reference stops being
    dangling, the ceiling drops, and this test says which row to remove.
    """
    for token in _ticked(row[0]):
        name = token[len("generation_two/") :] if token.startswith("generation_two/") else token
        assert not (REPO_ROOT / name).exists(), f"F10 lists {name}, which now exists"
        assert name.rsplit("/", 1)[-1] not in _basenames(), f"F10 lists {name}, now in the tree"


def test_f11s_one_row_with_a_real_behavioural_claim_resolves_both_ways() -> None:
    """`Funnel._resolve_prereg` is gone and `Funnel._config_for` does what the paragraph describes.

    The interesting half of this row is not the rename — it is that `_config_for`'s own docstring
    cites the same §35.1 adversarial finding `B6_ADVERSARIAL_PASS.md:118` does, so the *behaviour* the
    document describes is present line for line and only the name a reader would grep for is wrong.
    That is class C at its most benign, and it is worth one test to keep it distinguishable from
    class E, which reads identically in a grep.
    """
    funnel = (REPO_ROOT / "core" / "fields" / "funnel.py").read_text(encoding="utf-8")
    assert "def _resolve_prereg" not in funnel
    assert "def _config_for" in funnel
    for absent in ("def compile_rules", "def to_row", "fld_funnel_survivor"):
        assert absent not in CORE_SOURCE, f"F11 calls {absent} absent"
    assert "def reauthorize" in CORE_SOURCE and "def evaluate" in CORE_SOURCE


# -- F13: the counts ------------------------------------------------------------------------------

#: The three review gates, which each hold the whole-suite floor as a private constant. Loaded by
#: path and named explicitly rather than discovered with a glob: the whole point of this test is that
#: *these three* files agree, and a glob that silently matched two would still pass.
GATE_SCRIPTS: tuple[str, ...] = (
    "scripts/b6_review_gate.py",
    "scripts/b7_review_gate.py",
    "scripts/b8_review_gate.py",
)

#: Where a document states the whole-suite floor **as the current one**, and the pattern that pulls
#: the number out of that sentence. One capture group each, and the sentence is quoted narrowly
#: enough that rewording it fails this test rather than escaping it — which is the actual failure
#: being prevented: eleven present-tense figures had drifted, and nothing noticed because nothing
#: was looking. A dated measurement is deliberately *not* registered here; see F13(c).
FLOOR_CITATIONS: tuple[tuple[str, str], ...] = (
    ("docs/backend/B6_RESULTS.md", r"baselines `62 / 344 / (\d+)`"),
    ("docs/backend/B6_RESULTS.md", r"It is `(\d+) passed, 1 skipped, 5 warnings` measured"),
    ("docs/backend/B6_REVIEW_RUNBOOK.md", r"Expected baseline: `(\d+) passed, 5 warnings`"),
    ("docs/backend/B7_RESULTS.md", r"It is `(\d+) passed, 1 skipped,\n5 warnings` measured"),
    ("docs/development_state.md", r"full repository `(\d+) passed, 1 skipped, 5\npre-existing"),
    ("docs/DOC_CODE_RECONCILIATION.md", r"min_passed=(\d+), max_warnings=5"),
)


def _gate_module(relative: str):
    """One review gate, loaded by path. Same loader and same reason as :func:`_audit_module`."""
    spec = importlib.util.spec_from_file_location(
        relative.replace("/", "_").removesuffix(".py"), REPO_ROOT / relative
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_three_review_gates_hold_one_whole_suite_floor() -> None:
    """One number, three copies, and until now nothing compared the copies to each other.

    Each gate's own test asserts its floor against a *historical* baseline with `>=` —
    `tests/test_b6_review_gate.py` allows `>= 1326`, `tests/test_b7_review_gate.py` `>= 2900`,
    `tests/test_b8_review_gate.py` `>= 4237` — and those three baselines differ by design, because
    each records the suite on the day that part shipped. The consequence is that any one gate's
    floor can be dropped by thousands of tests and all three of those tests still pass. This is the
    check that does not: the floors are equal, so lowering one is a failure somewhere.

    `max_warnings` is included because it is the other half of the same claim. A floor met with
    warnings suppressed is not the run the floor describes.
    """
    floors = {name: _gate_module(name).FULL for name in GATE_SCRIPTS}
    passed = {name: step.min_passed for name, step in floors.items()}
    warnings = {name: step.max_warnings for name, step in floors.items()}
    assert len(set(passed.values())) == 1, f"the gates disagree about the floor: {passed}"
    assert len(set(warnings.values())) == 1, f"the gates disagree about warnings: {warnings}"


@pytest.mark.parametrize(("relative", "pattern"), FLOOR_CITATIONS)
def test_a_document_stating_the_current_floor_states_the_gates_number(
    relative: str, pattern: str
) -> None:
    """F13(a): seven documents stated the whole-suite floor in the present tense and had drifted.

    Registered by `(path, pattern)` rather than by scanning for four-digit numbers, because a scan
    would have to guess which numbers are floors and which are dated measurements — and F13(c) is
    that rewriting a dated measurement destroys the only record that the suite was ever that size.
    The cost of registering is that a reworded sentence fails here; that is the intended behaviour,
    since the reword is exactly how these eleven figures went unnoticed for two parts.

    The floor is read out of the gate, never written here. It moved twice while this test was being
    added, which is the whole argument for the test.
    """
    floor = str(_gate_module(GATE_SCRIPTS[0]).FULL.min_passed)
    found = re.findall(pattern, (REPO_ROOT / relative).read_text(encoding="utf-8"))
    assert found, f"{relative} no longer states the floor as {pattern!r} — reword or deregister it"
    assert set(found) == {floor}, f"{relative} states {found}, the gates hold {floor}"


#: The two collaboration charters. One per agent kind, and both are authoritative: `CLAUDE.md` is
#: the Builder's and `AGENTS.md` is the Defender's, so a rule stated in only one is a rule half the
#: agents in this repository have never read.
AGENT_CHARTERS: tuple[str, ...] = ("CLAUDE.md", "AGENTS.md")


def test_both_agent_charters_name_every_review_gate_in_the_tree() -> None:
    """F20: `AGENTS.md` named the B6 gate and neither of the other two.

    Discovered with a glob here, deliberately the opposite of :data:`GATE_SCRIPTS` above. That tuple
    is an explicit list because its test is that *those three* agree with each other, and a glob
    matching two would still pass. This test is the other shape: the failure it prevents is a gate
    landing in `scripts/` that a charter never mentions, so the gate set has to be read off the tree.

    The three non-pytest checks are named separately because they are the ones a reviewer cannot
    substitute by running the suite. `frozen_paths` in particular is the only check in the repository
    that catches a scope made green by editing B4's arithmetic (R-12), and the agent whose declared
    role is to validate safety was not told it exists.
    """
    gates = sorted(path.name for path in (REPO_ROOT / "scripts").glob("b*_review_gate.py"))
    assert len(gates) >= 3, f"expected at least the b6/b7/b8 gates, found {gates}"
    non_pytest = [check.name for check in _gate_module("scripts/b8_review_gate.py").CHECKS]
    for charter in AGENT_CHARTERS:
        text = (REPO_ROOT / charter).read_text(encoding="utf-8")
        unnamed = [gate for gate in gates if gate not in text]
        assert unnamed == [], f"{charter} never names {unnamed}; a gate nobody runs is not a gate"
        missing = [name for name in non_pytest if f"`{name}`" not in text]
        assert missing == [], (
            f"{charter} does not name b8's non-pytest checks {missing}, which no suite run performs"
        )


@pytest.mark.parametrize("charter", AGENT_CHARTERS)
def test_both_agent_charters_state_that_the_floor_is_a_floor(charter: str) -> None:
    """The one rule that makes a red gate expensive to unblock, and it was in one charter only.

    Pinned as a phrase, with the same trade-off :func:`test_a_document_stating_the_current_floor_states_the_gates_number`
    accepts: rewording either charter fails here. That is intended. `min_passed` is the cheapest
    thing in this repository to lower, the gate's own output stays green afterwards, and the number
    is three copies of one constant — so the prohibition has to be readable by whichever agent is
    handed the failing run.
    """
    text = (REPO_ROOT / charter).read_text(encoding="utf-8")
    assert re.search(r"min_passed`?[^.\n]{0,60}\bfloor", text), (
        f"{charter} does not say `min_passed` is a floor near the word itself"
    )
    assert "never lower it" in text, f"{charter} does not prohibit lowering the floor"


def test_the_documented_qm_table_inventory_is_the_one_the_code_creates() -> None:
    """F13's `qm_*` row: `B3_RESULTS.md` named four of the seven tables, and needed a fifth itself.

    The pair to F5. There, a specification declares ten tables and four exist; here a results
    document declares four and seven exist, and `B3_RESULTS.md:149` depends on
    `qm_rate_limit_observations`, which its own inventory does not list. F5's rows are resolved
    against the DDL by the tests above and cannot rot; nothing did the same for an inventory
    published in a results document, which is the entire reason one of them was wrong.

    Read from the document rather than asserted as a literal list, so adding a table to
    `schema.py` fails here until the row that describes it is updated.
    """
    row = next(
        line
        for line in (REPO_ROOT / "docs" / "backend" / "B3_RESULTS.md").read_text(
            encoding="utf-8"
        ).splitlines()
        if line.startswith("| `core/quartermaster/schema.py`")
    )
    documented = {token for token in _ticked(row) if token.startswith("qm_")}
    schema = (REPO_ROOT / "core" / "quartermaster" / "schema.py").read_text(encoding="utf-8")
    created = set(re.findall(r"CREATE TABLE IF NOT EXISTS (qm_[a-z_]+)", schema))
    assert documented == created, (
        f"B3_RESULTS.md lists {sorted(documented)}; schema.py creates {sorted(created)}"
    )


# -- F14: one POST path ---------------------------------------------------------------------------

#: The three modules that may post a reservation to the platform. B7's own check
#: (`tests/test_b7_expanded_contracts.py:250`) walks `core/simulation/`, `core/evidence/` and
#: `core/quartermaster/`, so it cannot see the third one, which lives at
#: `core/simulator_tester.py:488` and is declared by `B3_RESULTS.md:70` as B3's legacy path. I2 is
#: stated repository-wide in `B7_RESULTS.md:131-134`; this is that sentence's check.
RESERVATION_POSTERS: frozenset[str] = frozenset(
    {
        "core/simulation/multisim_client.py",
        "core/quartermaster/b7_boundary.py",
        "core/simulator_tester.py",
    }
)


def test_only_three_modules_in_the_repository_post_a_reservation() -> None:
    """I2 widened from three directories to the tree, which is where the sentence claims it holds.

    A fourth poster is the failure this exists for: one path to the platform is what makes a
    reservation, an idempotency key and an attempt-ledger row unavoidable, and a second path that
    skips them is invisible to every count B7 keeps. It is pinned outside `tests/test_b7_*` on
    purpose — the modules named span B3, B7 and the legacy tester, and a check living inside one
    part gets narrowed by whoever needs to land a change in that part.

    Thread-pool submits are separated by reading the receiver expression rather than by listing the
    call sites, because a list is a snapshot: `B7`'s helper matches any `.submit(` and would flag
    the first `ThreadPoolExecutor` added under `core/evidence/` as a second POST path. Renaming an
    executor attribute makes this test fail rather than pass, which is the safe direction.
    """
    posters: dict[str, list[str]] = {}
    executors: list[str] = []
    for path in sorted((REPO_ROOT / "core").rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "submit"
            ):
                continue
            receiver = ast.unparse(node.func.value)
            if "executor" in receiver.lower():
                executors.append(f"{relative}:{node.lineno} {receiver}")
            else:
                posters.setdefault(relative, []).append(f"{node.lineno} {receiver}")
    assert set(posters) == RESERVATION_POSTERS, f"the POST paths changed: {posters}"
    assert executors, "the receiver rule stopped matching any thread pool, so it proves nothing"


#: F16, class K. Each row is a sentence that misstates whether a module is built, and the file
#: that says otherwise. `docs/system_architecture.md` carried five at once, every one of them
#: contradicted further down the same document, because §20 is an append-only "Next Sequential
#: Work" log: a module graduating out of it left the sentence that had deferred it standing above.
#:
#: The sixth row is a different subtype and was found later, by role 2 of `docs/REVIEW_PASSES.md`
#: reading the code rather than the document. The first five *under*-claim — a deferral left
#: standing over finished work — and a hunt for deferrals finds them. This one **mis-describes**:
#: it asserts a completed state ("remains future work") that reads as current and is false, so no
#: search for "will own" or "not yet implemented" would surface it. See Q-1.
#:
#: The phrase is the *stale* wording, not the corrected wording. An absence check survives a
#: rewrite of the fix and fails only if the claim comes back; the six `FLOOR_CITATIONS` above are
#: presence checks and do fail on a rewording, which is the cost of pinning an exact figure. What
#: an absence check cannot do is notice that the replacement is *also* false — that is what
#: `test_the_multiple_testing_tracker_still_reserves_bindingly` below is for.
STALE_STATUS_CLAIMS: tuple[tuple[str, str, str], ...] = (
    (
        "docs/system_architecture.md",
        "Module 7.1's unified research funnel dashboard is not yet implemented",
        "gui/components/unified_dashboard.py",
    ),
    (
        "docs/system_architecture.md",
        "Future 3.1 and 3.3 modules will own",
        "core/multiple_testing/budget_tracker.py",
    ),
    (
        "docs/system_architecture.md",
        "2.7 will own joining regimes to alpha PnL",
        "core/defender/regime_breakdown.py",
    ),
    (
        "docs/system_architecture.md",
        "Sleep Mode remains deliberately deferred",
        "core/sleep_mode/sleep_mode.py",
    ),
    (
        "docs/system_architecture.md",
        "Module 2.15 Judge AI remains deferred",
        "core/judge/judge_ai.py",
    ),
    (
        "docs/system_architecture.md",
        "atomic reservation at submission remains future work",
        "core/quartermaster/reservation_store.py",
    ),
)


@pytest.mark.parametrize(("document", "phrase", "module"), STALE_STATUS_CLAIMS)
def test_no_document_says_a_module_is_unbuilt_while_the_file_exists(
    document: str, phrase: str, module: str
) -> None:
    """A tense is not a name, so `scripts/doc_code_audit.py` scores these documents perfectly.

    Every repository name in `system_architecture.md` resolves — `core/judge/judge_ai.py` exists,
    which is exactly the problem. The audit reads names; "will own" and "not yet implemented" are
    not names, so a document can hold six false status claims at zero unresolved references. This
    is the same blindness as F13's drifted figures in a second dimension.

    The module's existence is asserted first and separately. A row whose file has been deleted
    would pass vacuously for ever while reading as coverage, so a legitimate deletion has to come
    here and delete the row.
    """
    target = REPO_ROOT / module
    assert target.exists(), (
        f"{module} is gone, so this row proves nothing: delete it from STALE_STATUS_CLAIMS, "
        f"and check whether {document} now needs the opposite correction"
    )
    text = (REPO_ROOT / document).read_text(encoding="utf-8")
    assert phrase not in text, (
        f"{document} says {phrase!r} but {module} exists — class K, stale status. "
        "Correct the tense; do not delete the module to make the sentence true."
    )


def test_the_architecture_record_names_what_supersedes_it_for_the_backend() -> None:
    """`system_architecture.md` names B0-B8 zero times and 30 commits have touched `core/` since.

    Its §19 makes it the living record of the whole system; `docs/ARCHITECTURE.md:16` makes it the
    record of "the existing miner as built", to be "superseded stage by stage". Both cannot be
    true, and which one wins is open question 11 — a human's call, because the answer is either a
    section per backend part or a formal retirement.

    Until then the one thing a reader must not lose is the pointer out. This asserts the pointer,
    not the prose around it: a path, so rewording the Scope paragraph is free and deleting the
    successor's name is not.
    """
    text = (REPO_ROOT / "docs/system_architecture.md").read_text(encoding="utf-8")
    assert "docs/backend/INDEX.md" in text, (
        "the architecture record no longer names the backend's own record; a reader who trusts "
        "its scope line will conclude B0-B8 does not exist"
    )
    assert (REPO_ROOT / "docs/backend/INDEX.md").exists(), "the successor document moved"


# -- Q-1: the replacement sentence is pinned to behaviour, not to its own absence ------------------


def _dotted(node: ast.AST) -> str:
    """`self.governance.reserve` from the AST of that expression; "" for anything else."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    return ""


def _calls_in(path: str, *, function: str | None = None) -> set[str]:
    tree = ast.parse((REPO_ROOT / path).read_text(encoding="utf-8"))
    if function is not None:
        tree = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == function
            ),
            None,
        )
        assert tree is not None, f"{path} no longer defines {function}(), so this proves nothing"
    return {
        _dotted(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _dotted(node.func)
    }


def test_the_multiple_testing_tracker_still_reserves_bindingly() -> None:
    """Q-1's real lesson: an absence check cannot notice that the *replacement* is false.

    `STALE_STATUS_CLAIMS` above forbids the sentence "atomic reservation at submission remains
    future work" from coming back. That guard would have passed just as happily over the sentence
    this pass replaced it with, because a phrase-absence test asserts only that the old words are
    gone — and the wrong words that went in during Phase 1 were new words. Six months of that and
    the register reads as coverage while the document says something no one measured.

    So this pins the two behaviours §12 now asserts, and it fails in the direction that matters: if
    3.1's binding half is ever removed, or the production path stops reserving, the document is
    wrong again and a test says which sentence to fix. It deliberately does **not** pin the line
    numbers §12 cites — `scripts/doc_code_audit.py` does not classify `file.py:123` citations at
    all, so a rotted line is invisible to the audit and would make this test noisy for no gain.
    """
    for method in ("reserve", "consume"):
        calls = _calls_in("core/multiple_testing/budget_tracker.py", function=method)
        assert f"self.governance.{method}" in calls, (
            f"MultipleTestingBudgetTracker.{method}() no longer delegates to the governance gate, "
            "so system_architecture.md §12's 'is a binding reservation that spends program budget' "
            f"is false; §20's Module 3.1 entry says the same thing. Found: {sorted(calls)}"
        )

    assert "budget.reserve" in _calls_in("core/runtime/controller.py"), (
        "the round loop no longer reserves program budget before submitting; §12 and §20's Sleep "
        "Mode 8.1 boundary both claim it does, and 8.1 makes it a condition on going live"
    )
    assert "self._handle.reserve" in _calls_in("core/simulation/jobs.py"), (
        "the simulation worker no longer takes a Quartermaster reservation before posting; §12 "
        "claims two reservations happen before any request is posted"
    )







