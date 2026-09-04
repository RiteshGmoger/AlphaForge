"""The guard on B8's two evidence maps: a citation that names no test fails the suite.

`docs/backend/B8_SPEC_CASE_MAP.md` and `docs/backend/B8_EXPANDED_COVERAGE_MAP.md` are the only
artefacts that answer "is B8 done". An unparsed map answers it wrongly the moment a test is
renamed, and it answers it *reassuringly* — which is worse than not answering. B6's map shipped
with seven node ids pointing at functions that no longer existed and read as green evidence for
months. So both files are parsed here.

Four things are asserted, and the fourth is the one that makes the other three worth trusting:

1. **No gaps and no extras.** §14's rows are 1–87 and §32's are 88–252, exactly.
2. **Every row names a test, or names an owner.** A row with no node id must appear in the map's
   own *Not covered* table with an owner and a reason. That table and the uncited rows must be the
   same set in both directions — an uncited row missing from it fails, and an entry for a row that
   is in fact covered fails too, because a stale exemption is how a real gap hides.
3. **Every node id resolves.** Through the AST of the file it names, not a substring search: a
   text search finds the name in a docstring, in a comment, and in the map's own prose, so it
   would call a renamed test covered.
4. **The stated counts are recomputed.** The closing table is derived from the rows above it, so
   the document cannot claim a number the tables do not support. A tally maintained by hand beside
   a machine-readable table drifts within one change.

Nothing here re-tests what another `tests/test_b8_*.py` file already covers. Where a test carries
a case, the map cites *that* test and this file stays out of it.
"""

from __future__ import annotations

import ast
import pathlib
import re

import pytest

REPO = pathlib.Path(__file__).resolve().parents[1]
SPEC_MAP = REPO / "docs" / "backend" / "B8_SPEC_CASE_MAP.md"
COVERAGE_MAP = REPO / "docs" / "backend" / "B8_EXPANDED_COVERAGE_MAP.md"
EXPANDED = REPO / "docs" / "backend" / "B8_EXPANDED.md"

#: A table row whose first cell is a number. The separator rows and the counts table (whose first
#: cell is a label) do not match, which is why the tables can share one regex.
_ROW = re.compile(r"^\|\s*(\d{1,3})\s*\|(.*)$", re.MULTILINE)
#: A table row whose first cell is one of §33–§35.1's ids. Used on both the coverage map and the
#: spec, so the two are compared by the same reading.
_ID_ROW = re.compile(r"^\|\s*((?:I|P|N|SEC|A)-\d{1,2})\s*\|(.*)$", re.MULTILINE)
_NODE_ID = re.compile(r"`tests/([A-Za-z0-9_]+)\.py::(test_[A-Za-z0-9_]+)`")
_BARE_NAME = re.compile(r"`(test_[a-z0-9_]+)`")
_STRUCK_NAME = re.compile(r"~~`(test_[a-z0-9_]+)`~~")
_COUNT_ROW = re.compile(r"^\|\s*([^|]*[a-z][^|]*?)\s*\|\s*(\d+)\s*\|$", re.MULTILINE)

#: §36.1's own id set, spelled out from the ranges it names. Built here rather than read from the
#: coverage map, so the map is compared against the spec instead of against itself.
CLAIMED_IDS = (
    [f"I-{number:02d}" for number in range(1, 33)]
    + [f"P-{number}" for number in range(1, 9)]
    + [f"N-{number:02d}" for number in range(1, 85)]
    + [f"SEC-{number:02d}" for number in range(1, 25)]
    + [f"A-{number}" for number in range(1, 13)]
)


def _sections(text: str) -> dict[str, str]:
    """The document split on its `## ` headings, heading text -> body."""
    parts = re.split(r"^## ", text, flags=re.MULTILINE)[1:]
    return {part.split("\n", 1)[0].strip(): part.split("\n", 1)[1] for part in parts}


def _section(text: str, needle: str) -> str:
    """The one section whose heading contains `needle`, or a failure naming what was there."""
    found = [body for heading, body in _sections(text).items() if needle in heading]
    assert len(found) == 1, (
        f"expected exactly one section mentioning {needle!r}, found {len(found)} in "
        f"{sorted(_sections(text))}"
    )
    return found[0]


def _rows(body: str) -> dict[int, str]:
    return {int(number): rest for number, rest in _ROW.findall(body)}


def _b8_test_functions() -> dict[str, set[str]]:
    """Every `test_` function defined in every `tests/test_b8_*.py`, by file name.

    Resolved from the AST, and from *all* of the files rather than the one a citation names, so the
    error message for a moved test can say where it went instead of only that it is gone.
    """
    out: dict[str, set[str]] = {}
    for path in sorted((REPO / "tests").glob("test_b8_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        out[path.name] = {
            node.name
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith("test_")
        }
    return out


def _resolve(citations: list[tuple[str, str]], suite: dict[str, set[str]]) -> list[str]:
    """The citations that do not resolve, each with the reason it did not."""
    broken: list[str] = []
    for module, function in citations:
        defined = suite.get(f"{module}.py")
        if defined is None:
            broken.append(f"tests/{module}.py::{function} — the file does not exist")
        elif function not in defined:
            elsewhere = sorted(name for name, funcs in suite.items() if function in funcs)
            broken.append(
                f"tests/{module}.py::{function} — not defined there"
                + (f" (it is in {', '.join(elsewhere)})" if elsewhere else "")
            )
    return broken


# -- the spec case map --------------------------------------------------------------------------


def test_every_spec_row_has_a_named_home_or_a_named_owner() -> None:
    """§14's 87 rows and §32's 165, each naming a test that exists or an owner who does not.

    The two halves are asserted together because they are one claim. A map may say "no test covers
    this" — B8 has six such rows, and five of them are a human's — but it may only say it in the
    one place a reviewer reads, and the sets must match exactly. A row that names nothing and is
    absent from *Not covered* is a silent gap; an exemption for a row that is covered is a stale
    note that will outlive the reason for it.
    """
    text = SPEC_MAP.read_text(encoding="utf-8")
    rows14 = _rows(_section(text, "§14"))
    rows32 = _rows(_section(text, "§32"))
    assert sorted(rows14) == list(range(1, 88)), f"§14 rows are not 1–87: {sorted(rows14)}"
    assert sorted(rows32) == list(range(88, 253)), f"§32 rows are not 88–252: {sorted(rows32)}"

    suite = _b8_test_functions()
    broken: list[str] = []
    uncited: list[int] = []
    for number, row in sorted(rows14.items()) + sorted(rows32.items()):
        citations = _NODE_ID.findall(row)
        if not citations:
            uncited.append(number)
            continue
        broken += [f"row {number}: {reason}" for reason in _resolve(citations, suite)]
    assert broken == [], "the map cites node ids that do not exist:\n  " + "\n  ".join(broken)

    exempt = sorted(_rows(_section(text, "Not covered")))
    assert exempt == sorted(uncited), (
        f"Not covered lists {exempt} and the uncited rows are {sorted(uncited)}; a row is either "
        "enforced by a test or exempted by name, never neither and never both"
    )
    owners = [
        row for number, row in sorted(_rows(_section(text, "Not covered")).items())
        if len([cell for cell in row.split("|") if cell.strip()]) < 3
    ]
    assert owners == [], f"an exempt row with no owner and no reason: {owners}"


def test_the_stated_counts_are_recomputed_from_the_tables() -> None:
    """The closing table is derived from the rows above it, never maintained beside them.

    Eight numbers, each one a count a reviewer would otherwise take on faith. `cited by no row` is
    the one worth reading: most of the suite is not cited here at all, because the invariant,
    negative-path and security tests are indexed by id in `B8_EXPANDED_COVERAGE_MAP.md`. A map that
    quietly implied 966 functions enforce 252 rows would be overstating itself by a factor of four.

    Two labels say *names* rather than functions, and the wording is load-bearing:
    :func:`_b8_test_functions` returns one name set per module and these two counts union them, so
    a name defined in two modules is counted once. Thirteen structural names shared by
    `tests/test_b8_ai_interface.py` and `tests/test_b8_readmodels.py` are, which is why an AST walk
    over the same files finds 1,008 functions where this says 992. Neither number is wrong; a row
    labelled "test functions" holding a count of names would have been. Citations are unaffected —
    :func:`_resolve` looks each one up in the module it names.
    """
    text = SPEC_MAP.read_text(encoding="utf-8")
    rows14 = _rows(_section(text, "§14"))
    rows32 = _rows(_section(text, "§32"))
    suite = _b8_test_functions()
    everywhere: set[str] = set()
    for functions in suite.values():
        everywhere |= functions
    cited = {function for _module, function in _NODE_ID.findall(text)}

    computed = {
        "§14 rows": len(rows14),
        "§32 rows": len(rows32),
        "§14 rows with no test": sum(1 for row in rows14.values() if not _NODE_ID.search(row)),
        "§32 rows with no test": sum(1 for row in rows32.values() if not _NODE_ID.search(row)),
        "distinct test functions cited": len(cited),
        "distinct test function names in `tests/test_b8_*.py`": len(everywhere),
        "names cited by no row": len(everywhere - cited),
        "divergences": len(re.findall(r"^### \d+\. ", _section(text, "Divergences"), re.M)),
    }
    stated = {
        label: int(number)
        for label, number in _COUNT_ROW.findall(_section(text, "§36.1"))
    }
    assert stated == computed, (
        "the map's closing counts and its tables disagree: "
        + "; ".join(
            f"{label}: says {stated.get(label)}, tables say {value}"
            for label, value in computed.items()
            if stated.get(label) != value
        )
    )


def test_the_section_32_column_names_cases_that_exist() -> None:
    """A §14 row's §32 column is a real case number or an em dash, never a plausible one."""
    text = SPEC_MAP.read_text(encoding="utf-8")
    cases = set(_rows(_section(text, "§32")))
    bad: list[str] = []
    for number, row in sorted(_rows(_section(text, "§14")).items()):
        cell = row.split("|")[1].strip()
        if cell in {"—", ""}:
            continue
        if not cell.isdigit() or int(cell) not in cases:
            bad.append(f"§14 row {number} points at §32 case {cell!r}")
    assert bad == [], "; ".join(bad)


# -- the expanded coverage map ------------------------------------------------------------------


def _canon(key: str) -> str:
    """`N-1` and `N-01` are the same id; `P-01` and `P-1` are too. One spelling, so sets compare."""
    prefix, number = key.split("-")
    return f"{prefix}-{int(number)}" if prefix in {"P", "A"} else f"{prefix}-{int(number):02d}"


#: A cell boundary. `\|` inside a cell is an escaped pipe, not a boundary — the coverage map's Claim
#: column is the spec's two columns joined, so every one of its rows contains one.
_CELL_BREAK = re.compile(r"(?<!\\)\|")


def _claim_cell(row: str) -> str:
    """The Claim column of an id row: everything up to the first unescaped pipe."""
    return _CELL_BREAK.split(row)[0]


def _coverage_ids() -> dict[str, list[tuple[str, str]]]:
    """Every id the coverage map has a row for, mapped to the node ids that row names.

    Unioned across occurrences rather than taken from the first, because the two exempt ids appear
    twice — once in their §34 row and once in *Not covered* — and a row that names nothing has to
    stay named-nothing after the union.
    """
    found: dict[str, list[tuple[str, str]]] = {}
    for key, row in _ID_ROW.findall(COVERAGE_MAP.read_text(encoding="utf-8")):
        found.setdefault(_canon(key), []).extend(_NODE_ID.findall(row))
    return found


def _spec_ids() -> set[str]:
    """§33, §33.1, §34, §35 and §35.1's id rows, read out of `B8_EXPANDED.md` itself."""
    text = EXPANDED.read_text(encoding="utf-8")
    start = text.index("## 33. INTEGRATION TESTS")
    return {_canon(key) for key, _rest in _ID_ROW.findall(text[start:text.index("## 36. ACCEPT")])}


def test_the_coverage_map_claims_exactly_the_ids_the_spec_defines() -> None:
    """Three sets, one comparison: the map's rows, §36.1's ranges, and §33–§35.1's own tables.

    Both directions matter and they fail differently. An id the spec defines and the map omits is a
    gap, and it is the one a reader would eventually notice. An id the map claims and the spec never
    defined is worse: it reads as coverage of something nobody asked for, and there is no document to
    check it against unless this test does it.

    §36.1's ranges are spelled out in `CLAIMED_IDS` rather than parsed, so a range edited in the spec
    fails here instead of quietly redefining what complete means.
    """
    mapped = set(_coverage_ids())
    claimed = {_canon(key) for key in CLAIMED_IDS}
    assert mapped == claimed, (
        f"in the map and not in §36.1: {sorted(mapped - claimed)}; "
        f"in §36.1 and not in the map: {sorted(claimed - mapped)}"
    )
    assert claimed == _spec_ids(), (
        f"§36.1's ranges and §33–§35.1's tables disagree: only in the ranges "
        f"{sorted(claimed - _spec_ids())}; only in the tables {sorted(_spec_ids() - claimed)}"
    )


def test_every_coverage_map_id_names_a_test_or_an_owner() -> None:
    """160 ids, each naming a test that exists or an owner that does — and the owner exists too.

    The *Not covered* set and the set of ids naming no test must match exactly, for the same reason
    as in the spec map: an uncited id missing from the table is a silent gap, and an exemption for an
    id that is in fact covered is a note that will outlive its reason.

    B8 has two exempt ids and they share one cause — both are review checks that would be wrong as
    pytest functions — so the owner they name is a script, and the script is asserted to exist. An
    owner that cannot be run is not an owner.
    """
    text = COVERAGE_MAP.read_text(encoding="utf-8")
    suite = _b8_test_functions()
    broken: list[str] = []
    uncited: list[str] = []
    for key, citations in sorted(_coverage_ids().items()):
        if not citations:
            uncited.append(key)
            continue
        broken += [f"{key}: {reason}" for reason in _resolve(citations, suite)]
    assert broken == [], "the coverage map cites node ids that do not exist:\n  " + "\n  ".join(broken)

    exempt = {_canon(key) for key, _row in _ID_ROW.findall(_section(text, "Not covered"))}
    assert exempt == set(uncited), (
        f"Not covered lists {sorted(exempt)} and the ids naming no test are {sorted(uncited)}; an id "
        "is either enforced by a test or exempted by name, never neither and never both"
    )
    owners = re.findall(r"\*\*Owner: `([^`]+)`\*\*", _section(text, "Not covered"))
    assert len(owners) == len(exempt), f"{len(exempt)} exempt ids and {len(owners)} named owners"
    for owner in owners:
        assert (REPO / owner).exists(), f"the named owner does not exist: {owner}"


def test_the_coverage_maps_counts_are_recomputed_from_its_tables() -> None:
    """Eight numbers, each derived from the rows above them.

    Two are worth reading. `§35's canonical names that resolve` is 9 of 24: §35 is the only section
    that spells a test name instead of describing the case, and fifteen of those names are not the
    suite's. `§35.2 names that resolve` is 1 of 3. Both are exactly the rot these maps exist to catch,
    recorded as numbers so neither can be quietly fixed by deleting the sentence that admits it.
    """
    text = COVERAGE_MAP.read_text(encoding="utf-8")
    ids = _coverage_ids()
    everywhere: set[str] = set()
    for functions in _b8_test_functions().values():
        everywhere |= functions
    design = _section(text, "§35.2")
    named = _BARE_NAME.findall(design.split("| Named in §35.2")[1].split("\n\n")[0])
    struck = set(_STRUCK_NAME.findall(text))
    #: The spec's own names, from the Claim column of each id row — deduplicated by id, because the
    #: two exempt ids have a row in §34's table and a second one in *Not covered*.
    canonical = {
        (_canon(key), name)
        for key, row in _ID_ROW.findall(text)
        for name in _BARE_NAME.findall(_claim_cell(row))
    }

    computed = {
        "ids claimed by §36.1": len(ids),
        "ids parsed from §33–§35.1": len(_spec_ids()),
        "ids with no test": sum(1 for citations in ids.values() if not citations),
        "ids whose claim needs more than one test": sum(
            1 for citations in ids.values() if len({function for _module, function in citations}) > 1
        ),
        "distinct test functions cited": len(
            {function for _module, function in _NODE_ID.findall(text)}
        ),
        "§35's canonical names that resolve": sum(
            1 for _key, name in canonical if name not in struck and name in everywhere
        ),
        "§35.2 names that resolve": sum(
            1 for name in named if name not in struck and name in everywhere
        ),
        "divergences": len(re.findall(r"^### \d+\. ", _section(text, "Divergences"), re.M)),
    }
    stated = {
        label: int(number)
        for label, number in _COUNT_ROW.findall(_section(text, "§36.1's second clause"))
    }
    assert stated == computed, (
        "the coverage map's closing counts and its tables disagree: "
        + "; ".join(
            f"{label}: says {stated.get(label)}, tables say {value}"
            for label, value in computed.items()
            if stated.get(label) != value
        )
    )


def test_every_test_named_in_either_map_exists_unless_it_is_struck_through() -> None:
    """Bare `test_...` names in the prose resolve too, not only the node ids in the tables.

    The divergence sections argue from named tests — *`test_warn_os_passes_g4_but_says_so_out_loud`
    asserts the pass and the recorded band* — and an argument resting on a test that was renamed
    away is worse than no argument, because it reads as verified. Bare names are checked against the
    whole B8 suite rather than one file, since the prose does not say where they live.

    A name in `~~strikethrough~~` is the opposite claim and is asserted the opposite way. Seventeen
    names are struck: §35.2's two dead ones, and the fifteen of §35's twenty-four canonical test names
    that the suite does not use. They are struck rather than deleted because a reviewer holding §35
    open searches for the name they are reading, and because deleting them would lose the divergence
    they are evidence for — which makes the strike-through load-bearing: if one of them is later added
    to the suite, the map's *this name does not exist* claim becomes false and nothing else would
    notice.
    """
    everywhere: set[str] = set()
    for functions in _b8_test_functions().values():
        everywhere |= functions
    for path in (SPEC_MAP, COVERAGE_MAP):
        text = path.read_text(encoding="utf-8")
        struck = set(_STRUCK_NAME.findall(text))
        for name in sorted(struck):
            assert name not in everywhere, (
                f"{path.name} strikes through `{name}` as a test that does not exist, and it does"
            )
        named = set(_BARE_NAME.findall(text)) - struck - {
            function for _module, function in _NODE_ID.findall(text)
        }
        missing = sorted(name for name in named if name not in everywhere)
        assert missing == [], f"{path.name} names tests that do not exist: {missing}"


@pytest.mark.parametrize("path", [SPEC_MAP, COVERAGE_MAP], ids=["spec_map", "coverage_map"])
def test_every_divergence_marker_in_either_map_points_at_a_divergence(path: pathlib.Path) -> None:
    """The same both-directions check as above, applied to the coverage map's three divergences.

    Parametrised rather than copied: the two documents number their divergences independently, and a
    marker in one that resolves only against the other's sections is the kind of near-miss a shared
    implementation catches and two copies do not.
    """
    text = path.read_text(encoding="utf-8")
    sections = {int(n) for n in re.findall(r"^### (\d+)\. ", _section(text, "Divergences"), re.M)}
    marked = {int(n) for n in re.findall(r"\*\*divergence (\d+)", text)}
    assert sections == set(range(1, len(sections) + 1)), f"divergences are not 1..N: {sections}"
    assert marked <= sections, f"notes cite divergences with no section: {sorted(marked - sections)}"
    assert sections <= marked, f"divergences no row points at: {sorted(sections - marked)}"
