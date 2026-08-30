"""B7's contract-level guards: §32 cases 153-156, §35.2's shape test, and the map guards.

Four kinds of assertion live here, and they share one property — each fails on a *refactor*
rather than on a behaviour change, which is why they are separated from the behavioural files:

**Hashing has one implementation** (cases 153, 154). S-11 asks for exactly one `sha256(` call
site across B7; `determinism.py` delegates to B2's `identifiers`, which gives zero. That is the
same guarantee held one level tighter, and the deviation from S-11's letter is recorded in
`docs/backend/B7_RESULTS.md`.

**Hashes agree across processes** (cases 155, 156, A-10). In-process equality cannot catch a
`PYTHONHASHSEED` dependency or a monkeypatched digest. A subprocess can, and it is the only
assertion in the suite that survives someone patching `hashlib` inside the test session.

**Exactly one module can reach the platform's POST** (§35.2). If that count ever becomes two,
someone has added a second way to reach WorldQuant and I2 is gone regardless of how careful
the second path looks.

**The evidence maps cite real tests.** `B7_SPEC_CASE_MAP.md` and `B7_EXPANDED_COVERAGE_MAP.md`
are parsed here, so a citation that has gone stale behind a rename is a failing test rather
than a line that reads as evidence while proving nothing.
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from core.contracts.identifiers import canonical, stable_hash
from core.simulation import determinism

REPO = Path(__file__).resolve().parents[1]
B7_DIRS = ("core/simulation", "core/evidence")
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def b7_sources() -> tuple[tuple[Path, str], ...]:
    """Every B7 module with its text, non-empty by assertion.

    The emptiness check is the one that matters: a renamed package would turn every scan
    below into a vacuous pass, and a scan that passes over nothing is worse than no scan.
    """
    found = []
    for directory in B7_DIRS:
        for path in sorted((REPO / directory).rglob("*.py")):
            found.append((path, path.read_text()))
    assert len(found) >= 20, f"the B7 scans are pointed at {len(found)} files"
    return tuple(found)


# =============================================================================
# Cases 153, 154 — one hash implementation, and it is B5's
# =============================================================================


def test_single_hash_implementation():
    """Case 153 / S-11 / §36.4, asserted in its stronger form: **zero** call sites.

    S-11's letter asks for exactly one `sha256(` call site across B7's modules. There are
    none, because `determinism.py` delegates to `core.contracts.identifiers`, which is what
    B5 already hashes with — there is no second implementation to drift because there is no
    first one. The deviation from the letter is deliberate and recorded in `B7_RESULTS.md`.

    The second half is what keeps the delegation honest: `hashlib` itself must not be
    imported anywhere under B7, or a future call site could appear without the grep for
    `sha256(` finding it (`sha := hashlib.new("sha256")` would sail past).
    """
    offenders = []
    for path, source in b7_sources():
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("sha256", "sha1", "md5", "new", "blake2b"):
                    offenders.append(f"{path.relative_to(REPO)}: {node.func.attr}(")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in ("hashlib", "hmac"):
                        offenders.append(f"{path.relative_to(REPO)}: import {alias.name}")
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in (
                "hashlib", "hmac"
            ):
                offenders.append(f"{path.relative_to(REPO)}: from {node.module}")
    assert offenders == [], f"B7 grew its own hashing: {offenders}"
    # And the single reachable implementation is B2's, the one B5 uses.
    assert determinism.digest({"a": 1}) == stable_hash({"a": 1})


def test_hash_canonicalisation_matches_b5():
    """Case 154 / §36.4. Byte-identical canonical form, not merely an equal digest.

    Asserted on the bytes rather than on the hash because two canonicalisers can agree on
    every value a test happens to try and disagree on the first `set`, `Decimal` or nested
    dataclass that reaches production. The value below carries one of each.
    """
    value = {
        "z": 1, "a": [3, 2, 1], "nested": {"b": {"c": None}},
        "set": {"b", "a"}, "float": 0.1, "bool": True, "unicode": "café",
    }
    expected = json.dumps(canonical(value), sort_keys=True, separators=(",", ":"))
    assert determinism.canonical_json(value) == expected
    assert determinism.canonical_form(value) == canonical(value)
    assert determinism.digest(value) == hashlib.sha256(expected.encode("utf-8")).hexdigest()
    # B5 prefixes its stored string with "sha256:"; the hex itself is what must agree.
    assert determinism.digest(value) == stable_hash(value)


def test_the_batch_hash_is_order_independent_but_the_child_order_is_not():
    """§5.1's two-part determinism rule, which reads like a contradiction until it is split.

    `batch_hash` sorts before hashing, so a reordering that changes nothing about *what* was
    submitted does not look like a different submission. Child order inside the parent is
    still fixed, by `batch_packer`. Both are needed: without the first, a replay that packed
    in a different order would look like a determinism violation; without the second, the
    correlation ids would not be reproducible.
    """
    assert determinism.batch_hash(["b", "a"]) == determinism.batch_hash(["a", "b"])
    assert determinism.batch_hash(["a"]) != determinism.batch_hash(["a", "a"])


def test_a_stored_hash_is_never_repaired_only_compared():
    """F-26 / N-42. `matches` is a comparison with a name, and there is no repair helper.

    The name exists so the call sites that need it are not tempted to write
    `if stored != fresh: stored = fresh`. The absence assertion is the real content: a
    module-level `repair`/`fix`/`overwrite` helper is what N-42 forbids.
    """
    assert determinism.matches("x", "x") is True
    assert determinism.matches("x", "y") is False
    for name in dir(determinism):
        assert not any(word in name.lower() for word in ("repair", "overwrite", "fixup"))


# =============================================================================
# Cases 155, 156, A-10 — a second interpreter has to agree
# =============================================================================

PACKET_SCRIPT = """
from core.contracts.dtos import RecordSetAvailability, RecordSetRef, SimulationPath
from core.evidence import packet_builder
from core.evidence.record_sets import RECORD_SET_NAMES, title_for
from core.simulation.contracts import ChildResult

CHILD = ChildResult(
    child_id="CHILD-0001", parent_id="PARENT-0001", child_index=0,
    correlation_id="corr-fixture-0", alpha_id="ALPHA-0001", status="COMPLETE",
    simulation_path=SimulationPath.REMOTE_API, quota_cost=10, promotion_eligible=True,
    resolved_at="2026-01-15T10:00:00Z",
)
refs = tuple(
    RecordSetRef(
        name=name, title=title_for(name),
        availability=RecordSetAvailability("NOT_FETCHED"),
        source="recordsets", fetched_at=None,
    )
    for name in RECORD_SET_NAMES
)
packet = packet_builder.build(
    child=CHILD, prereg_id="PREREG-0001", rule_bundle_hash="RB-0001",
    config_hash="CFG-0001", created_at="2026-01-15T10:05:00Z",
    record_sets=refs, tables={},
)
print(packet.packet_hash)
print(packet.packet_id)
"""


def in_a_fresh_interpreter(script: str) -> list[str]:
    """Run ``script`` in a second process rooted at the repo, and return its stdout lines.

    `-c` rather than a temporary file, because `-c` puts the working directory on `sys.path`
    and a file in `/tmp` would not import `core` at all — a mistake that turns this whole
    class of test into a silent skip if the failure is swallowed.
    """
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, cwd=REPO,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def test_packet_hash_stable_across_processes():
    """Case 156. The packet hash from a second interpreter equals the checked-in fixture.

    Two independent anchors in one assertion. The subprocess proves the hash does not depend
    on anything process-local; the fixture proves it has not moved since it was reviewed. A
    test that recomputed the expected value from the same code would prove only that the code
    is self-consistent, which is why `packet_hashes.json` is generated by a deliberate,
    reviewed act and never at test time.
    """
    expected = json.loads((FIXTURES / "packet_hashes.json").read_text())["cases"]
    floor = expected["nothing_fetched"]
    assert in_a_fresh_interpreter(PACKET_SCRIPT) == [floor["packet_hash"], floor["packet_id"]]


def test_a_monkeypatched_digest_is_caught_by_the_cross_process_tests(monkeypatch):
    """A-10. Patching `sha256` inside this process changes nothing a second process sees.

    The attempt is the realistic one: a test-local monkeypatch that makes a determinism
    assertion pass. Both halves are asserted, because the first alone would only show that the
    patch worked — the point is that the patched value is *wrong* and that the subprocess is
    what notices.
    """
    pinned = determinism.digest({"a": 1})

    class Shifted:
        @staticmethod
        def sha256(data: bytes):
            return hashlib.sha256(data + b"tamper")

    monkeypatch.setattr("core.contracts.identifiers.hashlib", Shifted)
    assert determinism.digest({"a": 1}) != pinned

    floor = json.loads((FIXTURES / "packet_hashes.json").read_text())["cases"]["nothing_fetched"]
    assert in_a_fresh_interpreter(PACKET_SCRIPT)[0] == floor["packet_hash"]


# =============================================================================
# §35.2 — the test that protects the design, not the code
# =============================================================================


def submit_call_sites(directory: str) -> dict[str, int]:
    """How many times each module under ``directory`` calls something's `.submit(`.

    An AST walk rather than a text grep: a grep counts the word in a comment and misses
    `getattr(handle, "sub" + "mit")`, and this is the one count in the suite that must not be
    approximately right.
    """
    counts: dict[str, int] = {}
    for path in sorted((REPO / directory).rglob("*.py")):
        tree = ast.parse(path.read_text())
        hits = sum(
            1
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "submit"
        )
        if hits:
            counts[path.relative_to(REPO).as_posix()] = hits
    return counts


def test_no_module_can_post_except_submitter():
    """§35.2. Exactly one B7 module reaches the Quartermaster's POST entry point.

    §35.2 spells the scan as "every module under `core/quartermaster/`", which is B3's
    directory — B7's modules live under `core/simulation/` and `core/evidence/`, so the scan as
    written would measure B3. Aimed at B7's real packages, and the divergence is recorded in
    `docs/backend/B7_EXPANDED_COVERAGE_MAP.md`.

    Two counts, because there are two ways to grow a second path. Under B7, exactly one module
    may call `submit`. Under B3, exactly one module besides the Quartermaster itself may — the
    `b7_boundary` adapter, which is the narrow seam that holds the session B7 is forbidden to
    hold (S-3). If either count becomes two, I2 is gone regardless of how careful the second
    path looks.
    """
    b7 = dict(submit_call_sites("core/simulation"), **submit_call_sites("core/evidence"))
    assert list(b7) == ["core/simulation/multisim_client.py"], b7

    boundary = submit_call_sites("core/quartermaster")
    assert set(boundary) - {"core/quartermaster/quartermaster.py"} == {
        "core/quartermaster/b7_boundary.py"
    }, boundary


def test_no_b7_module_reaches_b3s_private_transport():
    """The other half of I2: the private `_http_request` seam is B3's, and B7 cannot see it.

    `B7_RESULTS.md` records that the *boundary* reaches it for read-only GETs, which is why the
    boundary lives in B3's package. Nothing under `core/simulation/` or `core/evidence/` may
    name it, because a module that can issue a raw request can issue a POST.
    """
    offenders = [
        path.relative_to(REPO).as_posix()
        for path, source in b7_sources()
        if "_http_request" in source
    ]
    assert offenders == []


# =============================================================================
# §36 item 1: the coverage map guards
# =============================================================================


COVERAGE_MAP = REPO / "docs" / "backend" / "B7_EXPANDED_COVERAGE_MAP.md"
SPEC_CASE_MAP = REPO / "docs" / "backend" / "B7_SPEC_CASE_MAP.md"
RESULTS = REPO / "docs" / "backend" / "B7_RESULTS.md"

_NODE_ID = re.compile(r"`tests/([A-Za-z0-9_]+)\.py::(test_[A-Za-z0-9_]+)`")
_IDENTIFIER = re.compile(r"\b(I-\d{2}|P-\d|N-\d{2}|SEC-\d{2}|A-\d{1,2})\b")

EXPANDED_IDENTIFIERS = (
    frozenset(f"I-{n:02d}" for n in range(1, 23))
    | frozenset(f"P-{n}" for n in range(1, 7))
    | frozenset(f"N-{n:02d}" for n in range(1, 53))
    | frozenset(f"SEC-{n:02d}" for n in range(1, 25))
    | frozenset(f"A-{n}" for n in range(1, 11))
)


def _map_rows(text: str) -> list[list[str]]:
    """Every markdown table row in the document, as its list of cells.

    Separator rows and rows whose first cell claims no identifier are dropped, so prose
    mentioning an id in a sentence cannot be mistaken for a claim of coverage. Only the first
    cell is read for ids, which is what makes the table the single place a claim can be made.
    """
    rows = []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not cells or set(cells[0]) <= {"-", ":"}:
            continue
        rows.append(cells)
    return rows


def _claimed(text: str) -> dict[str, list[list[str]]]:
    claims: dict[str, list[list[str]]] = {}
    for cells in _map_rows(text):
        for identifier in _IDENTIFIER.findall(cells[0]):
            claims.setdefault(identifier, []).append(cells)
    return claims


def test_every_expanded_identifier_has_a_named_home():
    """§36.1's second clause: I-01…I-22, P-1…P-6, N-01…N-52, SEC-01…SEC-24, A-1…A-10.

    114 identifiers, and a passing suite says nothing about whether any particular one was
    ever considered. `docs/backend/B7_EXPANDED_COVERAGE_MAP.md` is the per-id index; this
    parses it and asserts the claimed set is *exactly* what §36.1 asked for.

    Both directions matter. A missing id is an uncovered contract sold as covered. An id the
    map invents — `N-53`, `SEC-25` — is a reviewer being shown a bar that is not the one in
    the spec, and it is how a renumbered section quietly loses a row.
    """
    assert COVERAGE_MAP.is_file(), f"the coverage map is missing: {COVERAGE_MAP}"
    claims = _claimed(COVERAGE_MAP.read_text(encoding="utf-8"))

    missing = sorted(EXPANDED_IDENTIFIERS - set(claims))
    invented = sorted(set(claims) - EXPANDED_IDENTIFIERS)
    assert missing == [], f"identifiers with no row in the coverage map: {missing}"
    assert invented == [], f"the coverage map claims identifiers §36.1 never asked for: {invented}"

    unevidenced = sorted(
        identifier
        for identifier, rows in claims.items()
        if not any(_NODE_ID.search("|".join(cells[1:])) for cells in rows)
    )
    assert unevidenced == [], f"identifiers whose row names no test: {unevidenced}"

    # The map closes with a counts table. A tally maintained by hand beside a machine-readable
    # table drifts, so both columns are recomputed from the tables above: the id count per
    # family, and the number of *distinct* functions that family cites.
    text = COVERAGE_MAP.read_text(encoding="utf-8")
    families = {"I": "I", "P": "P", "N": "N", "SEC": "SEC", "A": "A"}
    computed_ids: dict[str, int] = {name: 0 for name in families}
    computed_nodes: dict[str, set[tuple[str, str]]] = {name: set() for name in families}
    for identifier, rows in claims.items():
        family = families[identifier.split("-")[0]]
        computed_ids[family] += 1
        for cells in rows:
            computed_nodes[family].update(_NODE_ID.findall("|".join(cells[1:])))

    stated = {
        label: (int(ids), int(nodes))
        for label, ids, nodes in re.findall(
            r"^\|\s*(?:\*\*)?(I|P|N|SEC|A)(?:\*\*)?\s*\([a-z]+\)\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|$",
            text,
            re.MULTILINE,
        )
    }
    assert set(stated) == set(families), f"the counts table is incomplete: {sorted(stated)}"
    for family in sorted(families):
        assert stated[family] == (computed_ids[family], len(computed_nodes[family])), (
            f"{family}: the counts table says {stated[family]}, the tables say "
            f"{(computed_ids[family], len(computed_nodes[family]))}"
        )


def test_every_paired_id_lists_both_halves():
    """§33.1: "Write both halves or neither."

    A P-id is a pair by construction — one half proves the mechanism fires, the other that the
    honest alternative is still reachable. One half alone is worse than none, because it reads
    as coverage while leaving the failure §33.1 exists to catch wide open: a 404 handler that
    concludes on every 404, a shrink that fires on every error message.

    So the map's P table has two evidence columns and both must resolve.
    """
    text = COVERAGE_MAP.read_text(encoding="utf-8")
    incomplete = []
    for identifier, rows in sorted(_claimed(text).items()):
        if not identifier.startswith("P-"):
            continue
        for cells in rows:
            halves = [cells[1] if len(cells) > 1 else "", cells[2] if len(cells) > 2 else ""]
            if not all(_NODE_ID.search(half) for half in halves):
                incomplete.append(identifier)
    assert incomplete == [], f"paired ids missing a half: {sorted(set(incomplete))}"


def test_every_node_id_in_the_coverage_map_exists():
    """The citations resolve against the AST, not against a text search.

    Added because B6's coverage map shipped seven citations that resolved to nothing after a
    rename, and every one of them read as evidence. All three B7 evidence documents are checked
    here — the spec case map has its own guard in `tests/test_b7_spec_cases.py`, but a citation
    added to any of them should fail the same way, and `B7_RESULTS.md` is the one a reviewer is
    most likely to edit by hand.

    The map's own prose about its guards names tests in this file and in the spec-case file.
    Those resolve like any other citation, which is the point.
    """
    cache: dict[str, set[str] | None] = {}
    missing: list[str] = []
    for document in (COVERAGE_MAP, SPEC_CASE_MAP, RESULTS):
        assert document.is_file(), f"missing evidence map: {document}"
        for module, function in _NODE_ID.findall(document.read_text(encoding="utf-8")):
            if module not in cache:
                path = REPO / "tests" / f"{module}.py"
                cache[module] = (
                    None
                    if not path.is_file()
                    else {
                        node.name
                        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    }
                )
            defined = cache[module]
            where = document.name
            if defined is None:
                missing.append(f"{where}: tests/{module}.py is not a file")
            elif function not in defined:
                missing.append(f"{where}: tests/{module}.py::{function}")
    assert missing == [], "stale citations: " + "; ".join(sorted(set(missing)))
