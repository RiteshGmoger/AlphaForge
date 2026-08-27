"""
rule_book/rule_engine.py

Module 1.6 -- Rule Book: Versioning, Classification & Enforcement API.

Responsibility: classify rules hard (auto-block) vs. soft (warn-and-
ask), version every change, expose a "check this candidate" API
returning Rule Verdicts.

Solves: a rule change must not silently invalidate history for past
decisions -- a Rule Verdict issued while a rule read one way must go
on saying that, even after the rule is later reworded or reclassified.

Must NOT do: doesn't parse raw documents (1.5's job -- this module
only accepts already-parsed ParsedRule objects). Doesn't decide what
to do with a soft-rule warning -- it reports "warn," and whether that
means paging a human, blocking anyway, or something else is entirely
the caller's call.

Inputs -> Outputs (per module spec): structured rule objects from 1.5,
a candidate -> Rule Verdict + versioned rule history.

WIRED DIRECTLY TO THE REAL 1.5 (rule_book/ingestion.py -- ParsedRule),
already built and tested in this session -- ingest_parsed_rules()
below takes ParsedRule objects exactly as RuleBookIngester produces
them; there's nothing to mock.

--------------------------------------------------------------------
Design choices made here, flagged for review -- the module brief
specifies the responsibility and the acceptance test, but not the
mechanics, and several of those mechanics have no single obviously
correct answer:

1. What "check this candidate" actually checks against. Rules from
   1.5 are free-text natural language ("Never submit an alpha with
   fewer than 2 years of backtest history."). This module has no way
   to mechanically interpret that text, and inventing an NLP rule
   interpreter is well outside a versioning/classification module's
   job. So: a rule can optionally have a *checker* attached --
   `Callable[[Any], bool]`, caller-supplied via attach_checker(), the
   same escape-hatch shape as 1.4's RetentionRule.extra_predicate.
   `candidate` itself is deliberately typed as `Any` -- no Shared
   Contract defines its shape, and this module doesn't need to know
   it; interpreting a candidate is entirely the checker's job. A rule
   with no checker attached still gets checked -- it can't be silently
   dropped from enforcement just because nobody's wired up code for it
   yet -- but comes back "warn" with reasoning saying no automated
   check exists, never a silent "pass" (which would defeat a hard
   rule's whole purpose) and never a silent "fail" (which would be
   this module inventing a judgement it has no grounds for).
   A checker that raises is treated the same way: caught, turned into
   "warn" with the exception in the reasoning, not propagated and not
   coerced into pass/fail.

2. What counts as a new version. Per Shared Contracts, a Rule Verdict
   carries a rule_version -- so "version" has to mean whatever state
   actually determines a verdict's outcome, which is (text, tier)
   together, not text alone. A new RuleVersion is created whenever
   either changes: re-ingesting a rule with edited text, OR
   classify_rule() changing its tier (including a rule's very first
   classification, unclassified -> hard/soft). Versions are
   append-only and never mutated in place -- history(rule_id) /
   get_version(rule_id, n) always return exactly what was true at that
   version, regardless of what's happened since. This is the property
   the module's acceptance test exercises directly.

3. Classification is caller-supplied, not inferred. Like 1.4 declining
   to invent retention thresholds, this module doesn't decide hard vs.
   soft from the rule's wording -- classify_rule() is an explicit
   action a human or upstream process takes. A freshly-ingested rule
   sits with tier=None (visible via unclassified_rules()) and does not
   participate in check_candidate() until classified.

4. Where verdicts get persisted is NOT this module's problem, and
   there's a real gap worth flagging: the real 1.1
   (storage/trial_record_storage.py) has dedicated columns for
   critic_verdict and defender_verdict, but none for rule verdicts at
   all -- Shared Contracts describes Rule Verdict as its own shape
   without saying where on a Trial Record it lives, and 1.1 as shipped
   has nowhere to put it. This module only returns RuleVerdict objects
   to the caller; it does not attempt to write them anywhere. Because
   of that gap, this module's own acceptance test demonstrates the
   "old verdicts keep their version" property directly against this
   module's own history()/get_version() API rather than by reading it
   back off a persisted Trial Record -- there's nowhere real to persist
   it yet. Flagged for a human decision (most likely: 1.1 gains a
   rule_verdicts column/table, which is a change to 1.1, not something
   this module can make on its own).

Upstream / Downstream (per roadmap): 1.5 / Critic (2.1), Self-
Evolution Governance Gate (6.1), Planner (2.14).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

try:
    from rule_book.ingestion import ParsedRule
except ImportError:
    from .ingestion import ParsedRule

VALID_TIERS = ("hard", "soft")


class UnknownRuleError(KeyError):
    """Raised by classify_rule()/attach_checker() when rule_id has
    never been ingested via ingest_parsed_rules()."""


class InvalidTierError(ValueError):
    """Raised when classify_rule() is given a tier outside VALID_TIERS."""


@dataclass(frozen=True)
class RuleVersion:
    """One immutable, versioned snapshot of a rule's (text, tier).

    Appended to, never edited -- see module docstring, gap #2. version
    starts at 1 on first ingest and increments on any text or tier
    change from the previous version.
    """

    rule_id: str
    version: int
    text: str
    tier: Optional[str]  # "hard" | "soft" | None (ingested but not yet classified)
    source_doc: str
    location: str
    effective_at: str  # ISO-8601 -- when this version became current


@dataclass(frozen=True)
class RuleVerdict:
    """Field-for-field match to the "Rule Verdict" Shared Contract:
    rule_id, rule_version, tier, pass/fail/warn, reasoning, timestamp."""

    rule_id: str
    rule_version: int
    tier: str  # "hard" | "soft" -- only classified rules are ever checked
    verdict: str  # "pass" | "fail" | "warn"
    reasoning: str
    timestamp: str


class RuleBook:
    """
    Owns every rule's classification and version history, and exposes
    the check-candidate enforcement API.

    Nothing here parses documents (1.5's job) or decides what a caller
    does with a "warn" (the caller's job) -- this module versions,
    classifies, and reports.
    """

    def __init__(self) -> None:
        self._versions: Dict[str, List[RuleVersion]] = {}
        self._checkers: Dict[str, Callable[[Any], bool]] = {}

    # -- ingestion from 1.5 ----------------------------------------------

    def ingest_parsed_rules(
        self,
        parsed_rules: List[ParsedRule],
        now: Optional[datetime] = None,
    ) -> List[RuleVersion]:
        """Feed in ParsedRule objects from 1.5 -- typically an
        IngestResult.rules, or RuleBookIngester.all_rules(). Safe to
        call with a subset (e.g. one document's rules at a time): only
        the rule_ids actually present are touched, so this can be
        called per-document or with the full corpus, repeatedly, as
        1.5 re-parses on change.

        Returns the RuleVersions actually created (empty if nothing in
        the batch had new or changed text).
        """
        now_iso = (now or datetime.now(timezone.utc)).isoformat()
        created: List[RuleVersion] = []

        for pr in parsed_rules:
            current = self._current(pr.rule_id)
            if current is None:
                new_version = RuleVersion(
                    rule_id=pr.rule_id,
                    version=1,
                    text=pr.text,
                    tier=None,
                    source_doc=pr.source_doc,
                    location=pr.location,
                    effective_at=now_iso,
                )
                self._versions[pr.rule_id] = [new_version]
                created.append(new_version)
            elif current.text != pr.text:
                new_version = replace(
                    current,
                    version=current.version + 1,
                    text=pr.text,
                    source_doc=pr.source_doc,
                    location=pr.location,
                    effective_at=now_iso,
                )
                self._versions[pr.rule_id].append(new_version)
                created.append(new_version)
            # else: text unchanged -- no-op, matches 1.5's own
            # re-parsed-on-change philosophy of not doing needless work

        return created

    # -- classification ----------------------------------------------------

    def classify_rule(
        self,
        rule_id: str,
        tier: str,
        now: Optional[datetime] = None,
    ) -> RuleVersion:
        """Set a rule's tier. Creates a new version if the tier is
        actually changing (including the first classification, from
        tier=None); a no-op re-classification to the same tier returns
        the current version unchanged. Raises UnknownRuleError if
        rule_id was never ingested."""
        if tier not in VALID_TIERS:
            raise InvalidTierError(f"tier must be one of {VALID_TIERS}, got {tier!r}")
        current = self._current(rule_id)
        if current is None:
            raise UnknownRuleError(f"classify_rule({rule_id!r}, ...) -- no such rule has been ingested")
        if current.tier == tier:
            return current

        now_iso = (now or datetime.now(timezone.utc)).isoformat()
        new_version = replace(current, version=current.version + 1, tier=tier, effective_at=now_iso)
        self._versions[rule_id].append(new_version)
        return new_version

    def attach_checker(self, rule_id: str, checker: Callable[[Any], bool]) -> None:
        """Attach a mechanical check for this rule -- see module
        docstring, gap #1. Raises UnknownRuleError if rule_id was
        never ingested. Attaching a checker doesn't create a new
        version -- it's code, not part of the rule's own text/tier
        identity."""
        if self._current(rule_id) is None:
            raise UnknownRuleError(f"attach_checker({rule_id!r}, ...) -- no such rule has been ingested")
        self._checkers[rule_id] = checker

    # -- enforcement ---------------------------------------------------------

    def check_candidate(self, candidate: Any, now: Optional[datetime] = None) -> List[RuleVerdict]:
        """Check `candidate` against every currently classified rule.
        Unclassified rules (tier still None) are skipped entirely --
        see module docstring, gap #3. Returns one RuleVerdict per
        classified rule, always referencing that rule's CURRENT
        version -- once returned, a RuleVerdict is a frozen snapshot
        that later ingest_parsed_rules()/classify_rule() calls cannot
        alter."""
        now_iso = (now or datetime.now(timezone.utc)).isoformat()
        verdicts: List[RuleVerdict] = []

        for rule_id, versions in self._versions.items():
            current = versions[-1]
            if current.tier is None:
                continue

            checker = self._checkers.get(rule_id)
            if checker is None:
                verdict, reasoning = "warn", "No automated checker attached to this rule; manual review required."
            else:
                try:
                    satisfied = checker(candidate)
                except Exception as exc:  # noqa: BLE001 -- deliberately broad, see module docstring gap #1
                    verdict = "warn"
                    reasoning = (
                        f"Checker raised {type(exc).__name__}: {exc}. "
                        "Treated as unresolved, not a pass."
                    )
                else:
                    if satisfied:
                        verdict, reasoning = "pass", f"Candidate satisfies: {current.text}"
                    else:
                        verdict = "fail" if current.tier == "hard" else "warn"
                        reasoning = f"Candidate violates: {current.text}"

            verdicts.append(
                RuleVerdict(
                    rule_id=rule_id,
                    rule_version=current.version,
                    tier=current.tier,
                    verdict=verdict,
                    reasoning=reasoning,
                    timestamp=now_iso,
                )
            )

        return verdicts

    # -- versioned rule history ------------------------------------------------

    def history(self, rule_id: str) -> List[RuleVersion]:
        """Every version of one rule, oldest first. Empty if rule_id
        has never been ingested."""
        return list(self._versions.get(rule_id, []))

    def get_version(self, rule_id: str, version: int) -> Optional[RuleVersion]:
        """The exact RuleVersion for one (rule_id, version) pair --
        the lookup an old Rule Verdict's rule_version should resolve
        against, regardless of what the rule looks like now. None if
        no such rule_id/version exists (a query, not a command -- see
        classify_rule()/attach_checker() for the command-side
        UnknownRuleError convention)."""
        for v in self._versions.get(rule_id, []):
            if v.version == version:
                return v
        return None

    def current_version(self, rule_id: str) -> Optional[RuleVersion]:
        return self._current(rule_id)

    def unclassified_rules(self) -> List[RuleVersion]:
        """Current versions still awaiting classify_rule()."""
        return [v for rid in self._versions if (v := self._current(rid)).tier is None]

    def classified_rules(self) -> List[RuleVersion]:
        """Current versions that participate in check_candidate()."""
        return [v for rid in self._versions if (v := self._current(rid)).tier is not None]

    def _current(self, rule_id: str) -> Optional[RuleVersion]:
        versions = self._versions.get(rule_id)
        return versions[-1] if versions else None
