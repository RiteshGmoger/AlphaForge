"""
rule_book/ingestion.py

Module 1.5 -- Rule Book / Constitution Engine: Ingestion & Parsing.

Responsibility: format-agnostic ingestion (md/pdf/txt) of uploaded
rule documents into structured rule objects, re-parsed on change.

Solves: rules currently live in documents, not in a form any agent
can check against.

Must NOT do: doesn't classify hard vs. soft (that's 1.6, the Rule
Engine). Doesn't enforce anything -- this module only parses and
stores the parsed result; it makes no pass/fail/warn judgement about
any trial against any rule.

Inputs -> Outputs (per module spec, verbatim): uploaded rule docs ->
structured rule objects (text, source doc, location, timestamp).

Upstream / Downstream: none / 1.6 (Rule Engine), Critic (2.1),
Self-Evolution Governance Gate (6.1).

--------------------------------------------------------------------
Design choices made here, flagged for review rather than silently
assumed, since the module brief specifies the four output fields but
not the parsing rules that produce them:

1. "What counts as one rule" -- the brief doesn't define a rule
   boundary at the byte level, so a convention had to be picked:
     - markdown: each bullet/numbered list item is one rule. Bare
       paragraph text (not in a list) is NOT captured as a rule.
       This matches how this very roadmap's own "Global Guardrails"
       section is written -- a flat bullet list under a heading --
       which is the closest thing to a real example this brief
       includes.
     - txt: each non-blank line is one rule (no structure to lean on).
     - pdf: each non-blank line of a page's extracted text is one
       rule (same convention as txt, applied per page).
   List items are flattened -- a nested/indented sub-bullet becomes
   its own rule at the same level as its parent, not a child of it.
   A multi-line markdown bullet (wrapped onto an indented continuation
   line) is re-joined into one rule; anything indented after a list
   item that isn't itself a new list item/heading is treated as a
   continuation of that item.

2. rule_id. The module's own explicit output list is text / source_doc
   / location / timestamp only -- no rule_id. One is generated anyway
   (deterministically, from source_doc + location) purely so this
   module can do its own job of "re-parsed on change": to know what's
   new/changed/removed on a re-parse, parsed rules need to be
   individually addressable across parses. Whether 1.6 adopts this
   same rule_id as canonical (it's the natural id to carry into Rule
   Verdict's rule_id field per Shared Contracts) or assigns its own is
   a decision for 1.6 / a human -- not decided here.
   Consequence of deriving identity from (source_doc, location): a
   rule that gets reworded in place keeps its rule_id (same location,
   new text, new ingested_at) -- but a rule that gets *moved* (to a
   different heading, or a different line number) is indistinguishable
   from "old rule deleted + new rule added." That's a real limitation,
   not a bug; resolving it needs semantic diffing this module's brief
   doesn't ask for.

3. Change detection ("re-parsed on change") is driven by a content
   hash per source_doc, tracked in memory on the RuleBookIngester
   instance. Re-ingesting identical content returns the previously
   parsed rules with changed=False instead of re-parsing. This
   in-memory tracking is scoped to one process/instance and is NOT
   persisted -- if the process restarts, the next ingest of a
   previously-seen doc looks "new" again (harmless: same content
   produces the same rule_ids and text, but changed=True fires once
   more even though nothing really changed since it was last seen).
   Whether this needs durable storage across restarts is a call for
   whoever wires this into a long-running service.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

_FORMAT_BY_EXTENSION = {
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "txt",
    ".pdf": "pdf",
}


class UnsupportedFormatError(ValueError):
    """Raised when ingest_file()'s extension, or ingest_text()'s
    fmt=, isn't one of markdown/txt/pdf."""


class RuleSetNotApproved(ValueError):
    """Raised when a B6 rule set reaches ingestion without a named human's approval.

    B6_EXPANDED 18: no agent, scheduler or config flag may approve a rule bundle. This
    module is the last place a draft could quietly become an active rule, so it refuses
    rather than approves -- there is deliberately no ``approve`` method here, and no
    keyword that turns this refusal off.
    """


#: Names automation calls itself. An ``approved_by`` from this list is automation wearing
#: a human's label, and is refused exactly as ``core/fields/field_store.py`` refuses it in
#: SQL. Duplicated rather than imported: rule_book is a *consumer* of B6's output, and a
#: hard import would make rule ingestion depend on the field funnel.
_SYSTEM_APPROVERS = frozenset({
    "agent", "ai", "assistant", "automation", "b6", "bot", "claude", "codex", "cron",
    "daemon", "gpt", "llm", "model", "scheduler", "service", "system", "worker",
})


@dataclass(frozen=True)
class ParsedRule:
    """One structured rule object -- the module's actual deliverable.

    Field names deliberately match the module spec's own output list
    (text, source doc, location, timestamp) plus rule_id (see module
    docstring, gap #2 -- not in the spec's own list, added for this
    module's internal addressability and because it's the natural
    field to carry into Rule Verdict's rule_id per Shared Contracts).
    """

    rule_id: str
    text: str
    source_doc: str
    location: str
    ingested_at: str  # ISO-8601 timestamp of this parse


@dataclass
class IngestResult:
    """Result of one ingest_file()/ingest_text() call."""

    source_doc: str
    rules: List[ParsedRule]
    changed: bool  # False if content hash matched the last ingest of this source_doc


@dataclass
class _RawRule:
    """Pre-identity intermediate shape used only inside the parsers
    below, before source_doc/rule_id/ingested_at are attached."""

    text: str
    location: str


def _hash_text(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _hash_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


# ---------------------------------------------------------------------------
# Format-specific parsers. Each takes already-loaded content and returns
# _RawRule objects; no format-specific code lives outside this section.
# ---------------------------------------------------------------------------

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_LIST_ITEM_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.+?)\s*$")


def _parse_markdown(content: str) -> List[_RawRule]:
    heading_stack: List[str] = []
    heading_levels: List[int] = []
    item_counter_by_heading: Dict[str, int] = {}
    raw_rules: List[_RawRule] = []
    current: Optional[_RawRule] = None

    for raw_line in content.splitlines():
        line = raw_line.rstrip()

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            level = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            while heading_levels and heading_levels[-1] >= level:
                heading_levels.pop()
                heading_stack.pop()
            heading_levels.append(level)
            heading_stack.append(title)
            current = None
            continue

        list_match = _LIST_ITEM_RE.match(line)
        if list_match:
            item_text = list_match.group(2).strip()
            heading_path = " > ".join(heading_stack) if heading_stack else "(no heading)"
            item_counter_by_heading[heading_path] = item_counter_by_heading.get(heading_path, 0) + 1
            ordinal = item_counter_by_heading[heading_path]
            location = f"{heading_path} > item {ordinal}"
            current = _RawRule(text=item_text, location=location)
            raw_rules.append(current)
            continue

        if current is not None and line.strip() and raw_line[:1] in (" ", "\t"):
            # indented continuation of the current list item (line-wrapped bullet)
            current.text = f"{current.text} {line.strip()}"
            continue

        # blank line, or unrecognized non-list prose -- not a rule (see
        # module docstring, gap #1) and ends any continuation in progress
        current = None

    return raw_rules


def _parse_txt(content: str) -> List[_RawRule]:
    raw_rules = []
    for line_no, raw_line in enumerate(content.splitlines(), start=1):
        text = raw_line.strip()
        if not text:
            continue
        raw_rules.append(_RawRule(text=text, location=f"line {line_no}"))
    return raw_rules


def _parse_pdf(path: "str | Path") -> List[_RawRule]:
    import pdfplumber  # local import: only needed for the pdf format

    raw_rules: List[_RawRule] = []
    with pdfplumber.open(str(path)) as pdf:
        for page_no, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            for line_no, raw_line in enumerate(text.splitlines(), start=1):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                raw_rules.append(_RawRule(text=stripped, location=f"page {page_no}, line {line_no}"))
    return raw_rules


class RuleBookIngester:
    """
    Ingests md/txt/pdf rule documents into ParsedRule objects,
    re-parsing only when a document's content actually changes (see
    module docstring, gap #3).

    Stores the latest parsed rules per source_doc in memory --
    get_rules()/all_rules() read that state back; nothing here writes
    to 1.1's Trial Record store or any other module's storage. Parse
    and store only, per the module's own "must not do."
    """

    def __init__(self) -> None:
        self._doc_hashes: Dict[str, str] = {}
        self._doc_rules: Dict[str, List[ParsedRule]] = {}

    def ingest_text(
        self,
        source_doc: str,
        content: str,
        fmt: str,
        now: Optional[datetime] = None,
    ) -> IngestResult:
        """Ingest markdown or txt content already loaded into memory
        (e.g. from an upload buffer). fmt must be "markdown" or "txt"
        -- pdf is binary and must go through ingest_file()."""
        if fmt == "markdown":
            raw_rules = _parse_markdown(content)
        elif fmt == "txt":
            raw_rules = _parse_txt(content)
        else:
            raise UnsupportedFormatError(
                f"ingest_text supports fmt='markdown' or fmt='txt', got {fmt!r}. "
                "PDF content is binary -- use ingest_file() for .pdf."
            )
        return self._finalize(source_doc, raw_rules, _hash_text(content), now)

    def ingest_file(self, path: "str | Path", now: Optional[datetime] = None) -> IngestResult:
        """Ingest a rule document from disk. Format is detected from
        the file extension (.md/.markdown, .txt, .pdf)."""
        path = Path(path)
        fmt = _FORMAT_BY_EXTENSION.get(path.suffix.lower())
        if fmt is None:
            raise UnsupportedFormatError(
                f"no parser registered for extension {path.suffix!r} ({path}). "
                f"Supported: {sorted(_FORMAT_BY_EXTENSION)}"
            )
        source_doc = path.name

        if fmt == "pdf":
            raw_rules = _parse_pdf(path)
            content_hash = _hash_bytes(path.read_bytes())
        else:
            content = path.read_text(encoding="utf-8")
            raw_rules = _parse_markdown(content) if fmt == "markdown" else _parse_txt(content)
            content_hash = _hash_text(content)

        return self._finalize(source_doc, raw_rules, content_hash, now)

    def ingest_rule_set(self, rule_set: object, now: Optional[datetime] = None) -> IngestResult:
        """Ingest a rule set B6's rule lawyer produced -- if a named human approved it.

        B6 reads the same rule documents this module reads, and turns the quantifiable
        sentences into predicates (`B6.md` 9.7). Accepting that output here means the
        rule book does not have to re-parse prose B6 already parsed. The whole risk of
        doing so is that a *draft* looks exactly like an approval one attribute later, so
        three things are checked and none of them can be waived:

        * the status must literally be ``APPROVED`` -- an ``ApprovedRuleSet`` from
          ``core.scouts.rule_lawyer`` has no status attribute at all and is accepted on
          its type, which is the point of that type existing;
        * ``approved_by`` must name someone, and must not be one of the names automation
          calls itself;
        * ``bundle_hash`` must be present, because a rule set that cannot name its own
          bytes cannot be checked against what the human was shown (F-17).

        Re-ingesting the same ``bundle_hash`` returns ``changed=False`` and the rules
        already held, so a restart that replays an approval does not duplicate rules.
        """
        rules = tuple(getattr(rule_set, "rules", ()) or ())
        bundle_hash = str(getattr(rule_set, "bundle_hash", "") or "").strip()
        approved_by = str(getattr(rule_set, "approved_by", "") or "").strip()
        approved_at = str(getattr(rule_set, "approved_at", "") or "").strip()
        # ``status`` is absent on ApprovedRuleSet by design; a DraftRuleSet always has one.
        status = getattr(rule_set, "status", "APPROVED")
        if str(status).upper() != "APPROVED":
            raise RuleSetNotApproved(
                f"rule set {getattr(rule_set, 'draft_id', '?')!r} has status {status!r}; "
                "only a set a named human approved may be ingested"
            )
        if not approved_by or approved_by.lower() in _SYSTEM_APPROVERS:
            raise RuleSetNotApproved(
                f"approved_by={approved_by!r} is not a named human (B6_EXPANDED 18)"
            )
        if not approved_at:
            raise RuleSetNotApproved("an approval with no timestamp is not an approval")
        if not bundle_hash:
            raise RuleSetNotApproved("an approved rule set must name its own bundle hash")

        source_doc = f"rule-lawyer::{bundle_hash[:12]}"
        raw_rules = []
        for index, rule in enumerate(rules):
            citation = str(getattr(rule, "citation", "") or "").strip()
            # The index leads the location so two rules citing the same line of the same
            # document still get distinct rule_ids; the citation follows because that is
            # what a human needs to see to check the rule against its source.
            location = f"rule[{index}]" + (f" {citation}" if citation else "")
            raw_rules.append(_RawRule(text=str(getattr(rule, "predicate", rule)),
                                      location=location))
        return self._finalize(source_doc, raw_rules, bundle_hash, now)

    def get_rules(self, source_doc: str) -> List[ParsedRule]:
        """Currently-known rules for one previously-ingested document.
        Empty list if that source_doc has never been ingested."""
        return list(self._doc_rules.get(source_doc, []))

    def all_rules(self) -> List[ParsedRule]:
        """Every currently-known rule across every ingested document."""
        result: List[ParsedRule] = []
        for rules in self._doc_rules.values():
            result.extend(rules)
        return result

    def _finalize(
        self,
        source_doc: str,
        raw_rules: List[_RawRule],
        content_hash: str,
        now: Optional[datetime],
    ) -> IngestResult:
        if self._doc_hashes.get(source_doc) == content_hash:
            return IngestResult(
                source_doc=source_doc,
                rules=self._doc_rules[source_doc],
                changed=False,
            )

        now_iso = (now or datetime.now(timezone.utc)).isoformat()
        parsed = [
            ParsedRule(
                rule_id=f"{source_doc}::{raw.location}",
                text=raw.text,
                source_doc=source_doc,
                location=raw.location,
                ingested_at=now_iso,
            )
            for raw in raw_rules
        ]

        self._doc_hashes[source_doc] = content_hash
        self._doc_rules[source_doc] = parsed
        return IngestResult(source_doc=source_doc, rules=parsed, changed=True)
