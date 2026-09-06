#!/usr/bin/env python3
"""Phase 1's doc-vs-code reconciliation, run as a check rather than read as prose.

The recovery pass's phase 1 asks for every doc-vs-code discrepancy across ~25,000 lines of
authoritative documentation to be *recorded*, not silently patched. Reading that much prose
proves nothing twice: the reading is not reproducible, and the next session cannot tell a
claim that was verified from a claim that was skimmed. So the mechanical half of the job is
mechanised here and the semantic half is left to a human reader who now knows where to look.

What this checks is narrow on purpose. Every token a document writes in backticks that *looks
like* a reference into this repository — a path, a class member, a function call, a test node
id, an ALL_CAPS constant, a table name, a CLI flag — is resolved against the code. A token
that resolves is silent. A token that does not is reported with its file and line, because
that is the shape a documentation defect actually has: the prose around it reads fine, and
the name it names is gone.

What it deliberately does not check: whether a *sentence* is true. "The reducer is
deterministic" is not resolvable by grep, and pretending otherwise would make a green run mean
less than it does. The three review gates already resolve the four evidence maps' citations
against the cited module's AST; this covers everything else under `docs/`.

Exit code is 0 when the report's unresolved count is at or below the recorded baseline and
non-zero when it grows, so a rename that orphans a doc reference fails a run instead of
sitting unnoticed.
"""

from __future__ import annotations

import argparse
import ast
import builtins
import json
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator, Sequence

#: Run from anywhere. Same reason the review gates do this: a gate invoked from a subdirectory
#: that silently measures nothing is worse than no gate, because the instructions still say it
#: was run.
REPO_ROOT = Path(__file__).resolve().parent.parent

#: The documents whose claims are about *this repository's code*, which is the only kind of
#: claim this script can resolve. Ordered as phase 1 names them.
AUDITED_DOCS: tuple[str, ...] = (
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "docs/FOUNDATION.md",
    "docs/ARCHITECTURE.md",
    "docs/system_architecture.md",
    "docs/UI_DESIGN_SPECIFICATION.md",
    #: The UI specification's acceptance-bar index, and the sibling of the three
    #: `docs/backend/B*_SPEC_CASE_MAP.md` documents — which are audited only because they happen to
    #: match `BACKEND_GLOB`. `tests/test_ui_spec_case_map.py` already resolves every
    #: `tests/<module>.py::<function>` citation in it against the cited module's AST, which is
    #: stricter than this script is; what this script adds is the rest of the prose, where
    #: `approval_binding` and `LiveReadModelProvider` are claims about code that no test in it reads.
    "docs/UI_SPEC_CASE_MAP.md",
    "docs/development_state.md",
    "docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md",
    "docs/CONFIRM.md",
    "docs/future/ALPHAFORGE_FINAL_SYSTEM_TARGET.md",
    "docs/backend/INDEX.md",
    #: The review passes cite code more densely than any other document here — a finding is a
    #: file, a line and a measurement — so it is the document most able to rot, and it is audited
    #: for the same reason the backend documents are.
    "docs/REVIEW_PASSES.md",
)

#: Every `docs/backend/B*.md` is audited too, discovered rather than listed: the list would go
#: stale the first time a part gained a document, and a doc that is silently not audited is the
#: same failure this script exists to catch.
BACKEND_GLOB = "docs/backend/B*.md"

#: Trees excluded, each for a stated reason rather than for convenience.
EXCLUDED_REASONS: dict[str, str] = {
    # Superseded by definition: an archived plan describes code that was deliberately not
    # built, so its dangling names are the record, not a defect.
    "docs/archive/": "archived/superseded by design",
    # External platform knowledge. Its backticked tokens are WorldQuant's own column names,
    # endpoints and operator names — resolving them against this repository would report the
    # platform as a discrepancy.
    "docs/internal_details_of_worldquant/": "external platform reference",
    "docs/worldquant_knowledge/": "external platform reference",
    # Generated from `docs/agent_state.json` and the journal by `agent_coord.py`. Machine
    # state has exactly one writer and this is not it.
    "docs/agent_sync.md": "generated coordination state",
    "docs/agent_decisions.md": "generated coordination state",
    "docs/agent_log_archive.md": "generated coordination state",
    # This script's own report, in prose. Every name it quotes is a name that deliberately does
    # not resolve — that is what the document *is* — so auditing it would double every finding
    # and make the ceiling rise each time a finding was written down more carefully.
    "docs/DOC_CODE_RECONCILIATION.md": "the report of these findings; its dangling names are the subject",
}

#: Documents whose own status line says they precede the code, so an unresolved name in one is
#: *vocabulary declared for work not yet built* rather than drift. They stay audited — the
#: findings are printed and land in the evidence JSON — and they are reported separately instead
#: of counting against the ceiling. Excluding them outright would hide the day one of them
#: acquires a real stale reference to shipped code; counting them would make the ceiling a
#: measure of how much future has been designed.
#:
#: Each key must be a document whose header states this, and the value quotes it. If a document
#: here is ever promoted to describing built code, delete its row and the ceiling rises to meet
#: it — which is the intended failure.
FORWARD_LOOKING: dict[str, str] = {
    "docs/FOUNDATION.md": "Status: SPECIFICATION. No code written yet. (2026-08-20)",
    "docs/POST_B8_LIVING_CONTROL_ARCHITECTURE.md": (
        "Status: architecture proposal for work after the current B0-B8 program is complete."
    ),
}

#: Code trees indexed. `constants/` is here because `core/runtime/proposer.py` reads its JSON
#: as the operator vocabulary, so a document naming one of those files is making a claim.
CODE_TREES: tuple[str, ...] = ("core", "gui", "scripts", "tests", "constants", "storage")

#: Modules whose **string literals** are quotations of documentation rather than definitions.
#: Their AST names are still indexed; only `literals` and `sql_literals` skip them.
#:
#: This exists because adding `tests/test_doc_code_reconciliation.py` dropped the unresolved count
#: from 127 to 113 in one commit without reconciling anything. That module pins fourteen names the
#: report calls *absent* — `COUNCIL_SEAT_TIMEOUT`, `THIN_EVIDENCE`, `WAIT_FOR_QUARTER` and the rest
#: — and it pins them by writing each one as a string, so every one of them started resolving
#: against the test that asserts nothing implements it. That is the circularity this script's own
#: docstring forbids in the other direction: documentation must not be able to satisfy a check on
#: documentation, and neither may a test whose subject is what the documentation got wrong.
#:
#: Add a module here only for that reason, and say which claim it quotes.
NON_DEFINING_MODULES: dict[str, str] = {
    "tests/test_doc_code_reconciliation.py": "quotes the names this report calls absent",
}


@dataclass
class CodeIndex:
    """Everything the resolver can prove exists, read out of the AST rather than by grep.

    Grep would resolve a name that appears only in a comment or in a string, which is exactly
    the case a stale-reference check must not accept. The one place strings *are* indexed is
    ``literals``, and it is used only for the token kinds whose definition genuinely is a
    string: a table name in a ``CREATE TABLE``, an argparse flag, an error code passed to a
    constructor.
    """

    #: Every name bound at module level or as a class member, anywhere in the code trees.
    names: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    #: Class name -> its member names, unioned across every class of that name.
    class_members: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    #: Module dotted path -> file, for `core.runtime.intake`-shaped claims.
    modules: dict[str, str] = field(default_factory=dict)
    #: Every string literal in the code. See the docstring for why this is separate.
    literals: set[str] = field(default_factory=set)
    #: The subset of ``literals`` that is SQL. A table name lives inside a multi-line DDL string
    #: rather than on its own, so it can only be resolved by looking inside one — and looking
    #: inside *every* literal would resolve any name a docstring happens to mention, which is
    #: the opposite of what a stale-reference check is for.
    sql_literals: list[str] = field(default_factory=list)
    #: File path -> the test/function names defined in it, for `tests/x.py::test_y` claims.
    functions_by_file: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    #: Basename -> every repo-relative path with that name, for prose that drops the directory.
    basenames: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    #: Every repo-relative path, for the suffix match a partial path needs.
    paths: list[str] = field(default_factory=list)
    #: Files that failed to parse, reported rather than swallowed.
    unparsed: list[str] = field(default_factory=list)

    def path_suffix_match(self, fragment: str) -> bool:
        """Does any file in the repository end with this path fragment?

        Documents routinely write a path relative to a directory the surrounding sentence
        already named — `compliance/automation_rules.md` two lines under a heading about
        `docs/worldquant_knowledge/`, or `runtime/status.py` in a paragraph about `core/`. Those
        are real references to real files, and reporting them as missing would fill the report
        with noise and teach the next reader to skip it.
        """
        needle = "/" + fragment.lstrip("/")
        return any(path.endswith(needle) for path in self.paths)


#: Directories never walked. `.git` is protected state and the rest are build artefacts whose
#: contents would resolve names that no source file defines.
SKIP_DIRS: frozenset[str] = frozenset(
    {".git", "__pycache__", "node_modules", ".venv", "venv", ".mypy_cache", ".pytest_cache"}
)

#: What makes a string literal SQL. Deliberately verb-anchored: a docstring that says "the
#: `gov_prereg` table" contains no verb and so cannot resolve a table name, which is the whole
#: point — documentation must not be able to satisfy a check on documentation.
_SQL_VERB = re.compile(
    r"\b(CREATE\s+TABLE|CREATE\s+INDEX|CREATE\s+TRIGGER|CREATE\s+VIEW|INSERT\s+INTO|"
    r"UPDATE\s+\w+\s+SET|DELETE\s+FROM|SELECT\s+.+\s+FROM|ALTER\s+TABLE|DROP\s+TABLE)",
    re.IGNORECASE | re.DOTALL,
)


def _index_basenames(index: CodeIndex) -> None:
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if SKIP_DIRS & set(path.parts):
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        index.basenames[path.name].append(relative)
        index.paths.append(relative)


def _iter_code_files() -> Iterator[Path]:
    for tree in CODE_TREES:
        base = REPO_ROOT / tree
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            yield path
    for path in sorted(REPO_ROOT.glob("*.py")):
        yield path


def _member_names(node: ast.ClassDef) -> Iterator[str]:
    for item in node.body:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield item.name
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            # Dataclass fields and typed class attributes. Documents cite these constantly
            # (`WiringReport.unhandled`, `Intake.repeated`) and they are not functions.
            yield item.target.id
        elif isinstance(item, ast.Assign):
            for target in item.targets:
                if isinstance(target, ast.Name):
                    yield target.id


def build_index() -> CodeIndex:
    index = CodeIndex()
    _index_basenames(index)
    for path in _iter_code_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        except (SyntaxError, UnicodeDecodeError) as error:
            index.unparsed.append(f"{rel}: {type(error).__name__}")
            continue
        dotted = rel[:-3].replace("/", ".")
        if dotted.endswith(".__init__"):
            dotted = dotted[: -len(".__init__")]
        index.modules[dotted] = rel
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                index.names[node.name].add(rel)
                index.functions_by_file[rel].add(node.name)
            elif isinstance(node, ast.ClassDef):
                index.names[node.name].add(rel)
                index.functions_by_file[rel].add(node.name)
                for member in _member_names(node):
                    index.class_members[node.name].add(member)
                    index.names[member].add(rel)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                index.names[node.target.id].add(rel)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        index.names[target.id].add(rel)
                    elif isinstance(target, ast.Attribute):
                        # `self.foo = ...` and `value.foo = ...` both *define* a member named
                        # `foo`. `TrialCount` subclasses `int` and assigns its whole surface in
                        # `__new__` this way, so without this branch every field a document
                        # cites on such a class reads as missing.
                        index.names[target.attr].add(rel)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if rel in NON_DEFINING_MODULES:
                    continue
                index.literals.add(node.value)
                if _SQL_VERB.search(node.value):
                    index.sql_literals.append(node.value)
    return index


#: Inline code spans. Documents in this repository put every code reference in backticks, so
#: this is the whole extraction surface for symbol-shaped claims. Paths are also picked up from
#: fenced blocks, because that is where the commands live.
_INLINE_CODE = re.compile(r"`([^`\n]{1,200})`")

_SUFFIXES = "py|json|md|ndjson|db|txt|toml|cfg|ini|sql|yaml|yml|env"
_PATH = re.compile(rf"^(?:generation_two/)?((?:[\w.\-]+/)*[\w.\-]+\.(?:{_SUFFIXES}))$")
_PATH_GLOB = re.compile(r"^(?:generation_two/)?((?:[\w.\-]+/)+)(?:\*\*?/?)?$")
_TEST_ID = re.compile(r"^(tests/[\w./\-]+\.py)::([\w]+)(?:\[[^\]]*\])?$")
_CLASS_MEMBER = re.compile(r"^([A-Z][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)(?:\(\))?$")
_CALL = re.compile(r"^([a-z_][A-Za-z0-9_]{2,})\(\)$")
_DOTTED_CALL = re.compile(r"^([a-z_][\w.]*)\.([a-z_][A-Za-z0-9_]{2,})\(\)$")
_CONSTANT = re.compile(r"^([A-Z][A-Z0-9_]{3,})$")
_TABLE = re.compile(r"^((?:gov|qm|sn|b8|sim|fld|ev|job|ent|pf|rm|trial|prov)_[a-z0-9_]{2,})$")
_FLAG = re.compile(r"^(--[a-z][a-z0-9\-]{1,40})$")
_MODULE = re.compile(r"^((?:core|gui|scripts|tests|constants|storage)(?:\.[a-z_][\w]*)+)$")

#: Tokens that look like references into this repository and are not. Each carries the reason,
#: because an unexplained ignore list is how a real discrepancy gets hidden in one.
IGNORED: dict[str, str] = {
    "requirements.txt": "dependency manifest, not a code claim",
    "credential.txt": "local credential file; never read by this script",
    "generation_two/.env": "local secrets file; existence is not asserted here",
    ".env": "local secrets file; existence is not asserted here",
    "docs/agent_state.json": "coordination state, one writer, excluded above",
    "pyproject.toml": "packaging manifest",
    "generation_two/": "the repository root itself, seen from its parent",
    "tests/file.py::function": "the citation *format*, written out in B8_SPEC_CASE_MAP's header",
    "_RESULTS.md": "INDEX.md's filename *pattern*, not a file: `B<n>_RESULTS.md` elided",
    "docs/agent_events.archive.ndjson": (
        "written by the first `agent_coord.py compact`; absence is the pre-compaction state"
    ),
}

#: Names the standard library owns. A document writing `Path.expanduser()` or `uuid4()` is not
#: claiming this repository defines one, and reporting it would be reporting Python.
STDLIB_NAMES: frozenset[str] = frozenset(
    {
        "Path",
        "str",
        "dict",
        "list",
        "set",
        "tuple",
        "bytes",
        "Decimal",
        "Enum",
        "uuid4",
        "uuid5",
        "datetime",
        "timezone",
        "timedelta",
        "sha256",
        "dumps",
        "loads",
        "monotonic",
        "sleep",
        "expanduser",
        "resolve",
        "iterdir",
        "rglob",
        "unlink",
        "fromisoformat",
        "isoformat",
        "hexdigest",
        "getenv",
        "environ",
        "executemany",
        "commit",
        "rollback",
    }
)

#: SQL and trigger vocabulary. These arrive here because they are ALL_CAPS inside a backtick in
#: a DDL fragment, not because a document is naming an identifier.
SQL_WORDS: frozenset[str] = frozenset(
    {
        "CHECK",
        "UNIQUE",
        "PRAGMA",
        "NORMAL",
        "GROUP",
        "OLD",
        "NEW",
        "RESUME",
        "VACUUM",
        "ROLLBACK",
        "COMMIT",
        "CONFLICT",
        "REPLACE",
        "IGNORE",
        "ABORT",
        "CASCADE",
        "RESTRICT",
        "TRIGGER",
        "VIEW",
        "PRIMARY",
        "FOREIGN",
        "REFERENCES",
        "DEFAULT",
        "AUTOINCREMENT",
        "COLLATE",
        "EXPLAIN",
        "ANALYZE",
        "ATTACH",
        "DETACH",
        "TRUNCATE",
        "FULL",
        "DELETE_ONLY",
    }
)

#: Prefixes whose ALL_CAPS tokens are the platform's vocabulary or SQL, not ours.
IGNORED_CONSTANT_PREFIXES: tuple[str, ...] = (
    "HTTP_",
    "SQL_",
)

#: ALL_CAPS words that are English or SQL rather than identifiers. Extracted by shape, so a
#: document writing `SELECT` or `WARNING` in backticks lands here and must be named.
IGNORED_CONSTANTS: frozenset[str] = frozenset(
    {
        "BEGIN",
        "IMMEDIATE",
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "CREATE",
        "TABLE",
        "INDEX",
        "WHERE",
        "NULL",
        "TRUE",
        "FALSE",
        "AND",
        "NOT",
        "JSON",
        "SQLITE",
        "WAL",
        "NONE",
        "TODO",
        "NOTE",
        "READ",
        "WRITE",
        "GET",
        "POST",
        "HEAD",
        "PATCH",
        "OPTIONS",
        "PASS",
        "FAIL",
        "PASSED",
        "FAILED",
        "SKIPPED",
        "ERROR",
        "WARNING",
        "INFO",
        "DEBUG",
        "HUMAN",
        "AGENT",
        "CLAUDE",
        "CODEX",
        "SOLO",
        "COLLAB",
        "BEGIN_HUMAN",
        "HUMAN_BEGIN",
        "HUMAN_END",
        # Verdict words in the RESULTS documents' own review tables — `| 3 | FIXED | ... |`.
        # They are the status of a row, not a name the code defines.
        "FIXED",
        "DEFERRED",
        # Column legends in the two SPEC_CASE_MAP headers: `CITE` marks a case whose evidence
        # is a citation, `HAND` one a human performs.
        "CITE",
        "HAND",
        # SQLite's own error name, quoted when a document explains a retry.
        "SQLITE_BUSY",
        # CPython's hash-randomisation switch. Named in test comments that explain why a
        # dict ordering is not relied on; the interpreter defines it, not this repository.
        "PYTHONHASHSEED",
    }
)


#: Python's own names. A document writing `bool()` or `len()` is not claiming this repository
#: defines one, and reporting it would be reporting the language.
_BUILTINS: frozenset[str] = frozenset(dir(builtins))


@dataclass(frozen=True)
class Claim:
    """One backticked token, where it was written, and what shape it has."""

    doc: str
    line: int
    token: str
    kind: str


@dataclass(frozen=True)
class Finding:
    doc: str
    line: int
    token: str
    kind: str
    detail: str


def _audited_paths() -> list[Path]:
    seen: dict[str, Path] = {}
    for name in AUDITED_DOCS:
        path = REPO_ROOT / name
        if path.is_file():
            seen[name] = path
    for path in sorted(REPO_ROOT.glob(BACKEND_GLOB)):
        seen[path.relative_to(REPO_ROOT).as_posix()] = path
    for excluded in EXCLUDED_REASONS:
        for name in list(seen):
            if name.startswith(excluded) or name == excluded:
                del seen[name]
    return [seen[name] for name in sorted(seen)]


def classify(token: str) -> str | None:
    """The shape of one token, or ``None`` when it makes no resolvable claim.

    Order matters: a test node id also matches nothing else, a path also matches nothing else,
    but `Foo.bar` and `core.runtime.intake` would both match a dotted pattern, so the more
    specific one is tried first.
    """
    token = token.strip()
    if not token or token in IGNORED:
        return None
    if _TEST_ID.match(token):
        return "test_id"
    if _PATH.match(token):
        return "path"
    if _PATH_GLOB.match(token):
        return "dir"
    if _MODULE.match(token):
        return "module"
    if _CLASS_MEMBER.match(token):
        return "class_member"
    if _DOTTED_CALL.match(token):
        return "dotted_call"
    if _CALL.match(token):
        return "call"
    if _FLAG.match(token):
        return "flag"
    if _TABLE.match(token):
        return "table"
    match = _CONSTANT.match(token)
    if match:
        name = match.group(1)
        if name in IGNORED_CONSTANTS or name in SQL_WORDS:
            return None
        if name.startswith(IGNORED_CONSTANT_PREFIXES):
            return None
        return "constant"
    return None


def extract(path: Path) -> list[Claim]:
    doc = path.relative_to(REPO_ROOT).as_posix()
    claims: list[Claim] = []
    seen: set[tuple[str, str]] = set()
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        for token in _INLINE_CODE.findall(line):
            kind = classify(token)
            if kind is None:
                continue
            # One report per (token, kind) per document. A name written forty times is one
            # discrepancy to fix, and forty rows would bury the other thirty-nine findings.
            key = (token.strip(), kind)
            if key in seen:
                continue
            seen.add(key)
            claims.append(Claim(doc=doc, line=number, token=token.strip(), kind=kind))
    return claims


def _strip_prefix(token: str) -> str:
    """Filesystem form of a path claim.

    Documents write `generation_two/core/x.py` when they are addressing a reader standing in
    the repository's parent and `core/x.py` when they are not; both name the same file. The
    capture groups already exclude the prefix, so callers that use a group need no strip and
    only a whole-token lookup does.
    """
    return token[len("generation_two/") :] if token.startswith("generation_two/") else token


def resolve(claim: Claim, index: CodeIndex) -> str | None:
    """``None`` when the claim resolves, else why it does not.

    Every branch errs toward resolving. A check that reports a name as missing because the
    resolver was too strict trains the next reader to ignore the report, which costs more than
    the check earns.
    """
    token = claim.token
    if claim.kind == "path":
        relative = _PATH.match(token).group(1)
        if (REPO_ROOT / relative).exists():
            return None
        # A path with an elided middle (`gui/.../step5_simulation.py`) or a bare basename is how
        # prose refers to a file whose directory the sentence already established. Both are real
        # references, so resolve by basename, and resolve a partial path by suffix.
        if "/" not in relative or "..." in token:
            if index.basenames.get(relative.rsplit("/", 1)[-1]):
                return None
        if index.path_suffix_match(relative):
            return None
        return "no such file"
    if claim.kind == "dir":
        fragment = _PATH_GLOB.match(token).group(1).rstrip("/")
        if (REPO_ROOT / fragment).is_dir():
            return None
        # `explainer/**` in a paragraph about `core/`. Same rule as a partial file path: any
        # directory in the repository whose path ends with this fragment resolves it.
        if any(
            path.startswith(f"{fragment}/") or f"/{fragment}/" in path for path in index.paths
        ):
            return None
        return "no such directory"
    if claim.kind == "module":
        name = _MODULE.match(token).group(1)
        if name in index.modules:
            return None
        # `core.runtime.intake.admit` is a module claim with a member on the end; accept when
        # the parent is a module and the tail is a name defined anywhere in it.
        parent, _, tail = name.rpartition(".")
        if parent in index.modules and tail in index.functions_by_file.get(
            index.modules[parent], set()
        ):
            return None
        if parent in index.modules and tail in index.names:
            return None
        return "no such module"
    if claim.kind == "test_id":
        match = _TEST_ID.match(token)
        rel, func = match.group(1), match.group(2)
        if not (REPO_ROOT / rel).is_file():
            return "no such test module"
        if func in index.functions_by_file.get(rel, set()):
            return None
        return f"{rel} defines no {func}"
    if claim.kind == "class_member":
        match = _CLASS_MEMBER.match(token)
        holder, member = match.group(1), match.group(2)
        if holder in STDLIB_NAMES or member in STDLIB_NAMES:
            return None
        if holder in SQL_WORDS:
            # `OLD.status` / `NEW.status` inside a trigger body.
            return None
        if holder not in index.class_members and holder not in index.names:
            return f"no class or name {holder}"
        if member in index.class_members.get(holder, set()):
            return None
        # An enum member, a module-level constant read off a namespace, or a member added by a
        # decorator. Accept when the name exists anywhere: the holder is proven, and a
        # false "missing member" on a dynamic attribute is the expensive mistake here.
        if member in index.names or member in index.literals:
            return None
        return f"{holder} has no {member}"
    if claim.kind in {"call", "dotted_call"}:
        pattern = _CALL if claim.kind == "call" else _DOTTED_CALL
        match = pattern.match(token)
        name = match.group(1) if claim.kind == "call" else match.group(2)
        holder = "" if claim.kind == "call" else match.group(1)
        if name in index.names or name in _BUILTINS or name in STDLIB_NAMES:
            return None
        if holder and holder.rsplit(".", 1)[-1] in STDLIB_NAMES:
            return None
        return "no such function"
    if claim.kind == "flag":
        return None if token in index.literals else "no such CLI flag"
    if claim.kind in {"table", "constant"}:
        if token in index.literals or token in index.names:
            return None
        # `LICENSE`, `NOTICE`, `MEMORY.md`-shaped names: ALL_CAPS by convention and files by
        # nature, so a file of that name is the thing the document is pointing at.
        if index.basenames.get(token):
            return None
        # A per-region cache is named `data_fields_cache_ASI_1_MINVOL1M.json` and the document
        # cites the discriminating fragment. The file is the definition.
        if any(token in name for name in index.basenames):
            return None
        if claim.kind == "table" and any(token in sql for sql in index.sql_literals):
            return None
        return "not defined and not a string literal in the code"
    return None


def audit() -> tuple[list[Finding], dict[str, int], CodeIndex]:
    index = build_index()
    findings: list[Finding] = []
    counts: dict[str, int] = defaultdict(int)
    for path in _audited_paths():
        for claim in extract(path):
            counts[claim.kind] += 1
            counts["claims"] += 1
            detail = resolve(claim, index)
            if detail is not None:
                findings.append(
                    Finding(
                        doc=claim.doc,
                        line=claim.line,
                        token=claim.token,
                        kind=claim.kind,
                        detail=detail,
                    )
                )
    findings.sort(key=lambda item: (item.doc, item.line, item.token))
    return findings, dict(counts), index


#: The recorded number of unresolved references. This is a **ceiling that only comes down**: it
#: is the same discipline as `min_passed` in the three review gates, inverted because the number
#: being measured is a defect count rather than a proof count. Lower it when references are
#: reconciled; never raise it to make a run go green.
#:
#: 127 is the triaged baseline, and every one of them is classified in
#: `docs/DOC_CODE_RECONCILIATION.md` — six of the eight classes there are "record it and change
#: nothing", which is why the number is not zero and why zeroing it would mean editing documents
#: to match code rather than the other way round. Raising this constant requires the same thing
#: lowering a `min_passed` does: a reason written down, and it will not be a good one.
MAX_UNRESOLVED = 127


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Resolve every repository reference in the authoritative docs against the code."
    )
    parser.add_argument(
        "--json-out",
        default="docs/backend/doc_code_audit_last_run.json",
        help="Where to write machine-readable evidence.",
    )
    parser.add_argument(
        "--max-unresolved",
        type=int,
        default=MAX_UNRESOLVED,
        help="Ceiling on unresolved references. Only ever lower this.",
    )
    parser.add_argument(
        "--show-counts",
        action="store_true",
        help="Print how many claims of each shape were resolved.",
    )
    args = parser.parse_args(argv)

    all_findings, counts, index = audit()
    findings = [item for item in all_findings if item.doc not in FORWARD_LOOKING]
    deferred = [item for item in all_findings if item.doc in FORWARD_LOOKING]

    documents = [path.relative_to(REPO_ROOT).as_posix() for path in _audited_paths()]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "documents": documents,
        "excluded": EXCLUDED_REASONS,
        "forward_looking": FORWARD_LOOKING,
        "counts": counts,
        "max_unresolved": args.max_unresolved,
        "unresolved": [asdict(item) for item in findings],
        "forward_looking_unresolved": [asdict(item) for item in deferred],
        "unparsed": index.unparsed,
        "ok": len(findings) <= args.max_unresolved and not index.unparsed,
    }
    out = Path(args.json_out)
    if not out.is_absolute():
        out = REPO_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    # Evidence is written *before* anything is printed. The report is hundreds of lines long
    # and the first thing anyone does with it is pipe it through `head`, which closes the pipe
    # and takes the process down before a trailing write would have happened.
    print("\nDOC/CODE RECONCILIATION")
    print("=" * 78)
    print(f"documents audited : {len(documents)}")
    print(f"claims resolved   : {counts.get('claims', 0)}")
    print(f"unresolved        : {len(findings)} (ceiling {args.max_unresolved})")
    print(f"forward-looking   : {len(deferred)} (not counted; see FORWARD_LOOKING)")
    if index.unparsed:
        print(f"unparsed modules  : {len(index.unparsed)}")
        for item in index.unparsed:
            print(f"    {item}")
    if args.show_counts:
        print("-" * 78)
        for kind, total in sorted(counts.items()):
            if kind != "claims":
                print(f"  {kind:14s} {total:5d}")
    if findings:
        print("-" * 78)
        current = ""
        for item in findings:
            if item.doc != current:
                current = item.doc
                print(f"\n{item.doc}")
            print(f"  L{item.line:<5d} {item.kind:13s} {item.token}")
            print(f"         -> {item.detail}")

    print("-" * 78)
    print(f"evidence_json: {out}")
    print("RESULT: " + ("PASS" if payload["ok"] else "FAIL"))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
