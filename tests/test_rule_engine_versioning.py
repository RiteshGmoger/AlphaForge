"""
tests/test_rule_engine_versioning.py

Acceptance tests for module 1.6 -- Rule Book: Versioning,
Classification & Enforcement API.

The module spec's own acceptance gate: change one rule mid-history;
confirm old Trial Records still show the verdict for the rule version
active when they were made. There's no real place to persist a Rule
Verdict onto a Trial Record yet (see rule_engine.py's module
docstring, gap #4 -- 1.1 has no column for it), so this is
demonstrated directly against this module's own versioning API:
test_verdict_keeps_its_original_version_after_rule_is_edited and
test_verdict_keeps_its_original_tier_after_rule_is_reclassified below
are the acceptance gate.

Run with:
    cd generation_two
    python3 -m unittest tests.test_rule_engine_versioning -v
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone

from rule_book.ingestion import ParsedRule, RuleBookIngester
from rule_book.rule_engine import (
    InvalidTierError,
    RuleBook,
    UnknownRuleError,
)

T1 = datetime(2026, 1, 1, tzinfo=timezone.utc)
T2 = datetime(2026, 3, 1, tzinfo=timezone.utc)
T3 = datetime(2026, 6, 1, tzinfo=timezone.utc)


def _rule(rule_id="r1", text="Never submit without 2 years of backtest history.", source_doc="doc.md", location="line 1"):
    return ParsedRule(rule_id=rule_id, text=text, source_doc=source_doc, location=location, ingested_at=T1.isoformat())


class TestIngestAndClassify(unittest.TestCase):
    def setUp(self):
        self.book = RuleBook()

    def test_fresh_rule_is_unclassified_at_version_one(self):
        self.book.ingest_parsed_rules([_rule()], now=T1)
        current = self.book.current_version("r1")
        self.assertEqual(current.version, 1)
        self.assertIsNone(current.tier)
        self.assertIn("r1", [v.rule_id for v in self.book.unclassified_rules()])

    def test_reingesting_identical_text_does_not_bump_version(self):
        self.book.ingest_parsed_rules([_rule()], now=T1)
        self.book.ingest_parsed_rules([_rule()], now=T2)  # same text
        self.assertEqual(len(self.book.history("r1")), 1)

    def test_classify_bumps_version_and_moves_out_of_unclassified(self):
        self.book.ingest_parsed_rules([_rule()], now=T1)
        self.book.classify_rule("r1", "hard", now=T2)
        current = self.book.current_version("r1")
        self.assertEqual(current.version, 2)
        self.assertEqual(current.tier, "hard")
        self.assertIn("r1", [v.rule_id for v in self.book.classified_rules()])
        self.assertNotIn("r1", [v.rule_id for v in self.book.unclassified_rules()])

    def test_reclassifying_to_same_tier_is_a_no_op(self):
        self.book.ingest_parsed_rules([_rule()], now=T1)
        self.book.classify_rule("r1", "hard", now=T2)
        self.book.classify_rule("r1", "hard", now=T3)
        self.assertEqual(len(self.book.history("r1")), 2)

    def test_classify_unknown_rule_raises(self):
        with self.assertRaises(UnknownRuleError):
            self.book.classify_rule("does-not-exist", "hard")

    def test_invalid_tier_raises(self):
        self.book.ingest_parsed_rules([_rule()], now=T1)
        with self.assertRaises(InvalidTierError):
            self.book.classify_rule("r1", "medium")

    def test_attach_checker_unknown_rule_raises(self):
        with self.assertRaises(UnknownRuleError):
            self.book.attach_checker("does-not-exist", lambda c: True)


class TestCheckCandidate(unittest.TestCase):
    def setUp(self):
        self.book = RuleBook()
        self.book.ingest_parsed_rules([_rule()], now=T1)

    def test_unclassified_rule_produces_no_verdict(self):
        verdicts = self.book.check_candidate({"backtest_years": 1})
        self.assertEqual(verdicts, [])

    def test_no_checker_attached_warns_rather_than_passing_or_failing(self):
        self.book.classify_rule("r1", "hard")
        [verdict] = self.book.check_candidate({"backtest_years": 1})
        self.assertEqual(verdict.verdict, "warn")
        self.assertIn("No automated checker", verdict.reasoning)

    def test_hard_rule_violation_is_fail(self):
        self.book.classify_rule("r1", "hard")
        self.book.attach_checker("r1", lambda c: c["backtest_years"] >= 2)
        [verdict] = self.book.check_candidate({"backtest_years": 1})
        self.assertEqual(verdict.verdict, "fail")
        self.assertEqual(verdict.tier, "hard")

    def test_hard_rule_satisfied_is_pass(self):
        self.book.classify_rule("r1", "hard")
        self.book.attach_checker("r1", lambda c: c["backtest_years"] >= 2)
        [verdict] = self.book.check_candidate({"backtest_years": 3})
        self.assertEqual(verdict.verdict, "pass")

    def test_soft_rule_violation_is_warn_not_fail(self):
        self.book.classify_rule("r1", "soft")
        self.book.attach_checker("r1", lambda c: c["backtest_years"] >= 2)
        [verdict] = self.book.check_candidate({"backtest_years": 1})
        self.assertEqual(verdict.verdict, "warn")
        self.assertEqual(verdict.tier, "soft")

    def test_checker_exception_becomes_warn_not_a_crash_or_silent_pass(self):
        self.book.classify_rule("r1", "hard")
        def broken_checker(candidate):
            raise KeyError("backtest_years")
        self.book.attach_checker("r1", broken_checker)
        [verdict] = self.book.check_candidate({})
        self.assertEqual(verdict.verdict, "warn")
        self.assertIn("KeyError", verdict.reasoning)

    def test_verdict_matches_rule_verdict_shared_contract_fields(self):
        self.book.classify_rule("r1", "hard")
        self.book.attach_checker("r1", lambda c: True)
        [verdict] = self.book.check_candidate({})
        for field_name in ("rule_id", "rule_version", "tier", "verdict", "reasoning", "timestamp"):
            self.assertTrue(hasattr(verdict, field_name))


class TestVersioningIntegrityAcceptanceGate(unittest.TestCase):
    """The module spec's own acceptance test: change one rule mid-
    history; confirm old verdicts still show the version active when
    they were made."""

    def setUp(self):
        self.book = RuleBook()
        self.book.ingest_parsed_rules([_rule(text="Never submit without 2 years of backtest history.")], now=T1)
        self.book.classify_rule("r1", "hard", now=T1)
        self.book.attach_checker("r1", lambda c: c["backtest_years"] >= 2)

    def test_verdict_keeps_its_original_version_after_rule_is_edited(self):
        early_verdict = self.book.check_candidate({"backtest_years": 1}, now=T1)[0]
        version_at_check_time = early_verdict.rule_version
        self.assertEqual(self.book.get_version("r1", version_at_check_time).text,
                          "Never submit without 2 years of backtest history.")

        # rule text changes mid-history
        self.book.ingest_parsed_rules(
            [_rule(text="Never submit without 3 years of backtest history.")], now=T2
        )
        self.book.attach_checker("r1", lambda c: c["backtest_years"] >= 3)

        # the OLD verdict object is untouched -- frozen dataclass, and
        # nothing in this module mutates past verdicts in place
        self.assertEqual(early_verdict.rule_version, version_at_check_time)
        self.assertEqual(self.book.get_version("r1", version_at_check_time).text,
                          "Never submit without 2 years of backtest history.")

        # a NEW check now resolves against the CURRENT version, not the old one
        later_verdict = self.book.check_candidate({"backtest_years": 2}, now=T2)[0]
        self.assertGreater(later_verdict.rule_version, version_at_check_time)
        self.assertEqual(later_verdict.verdict, "fail")  # 2 years no longer enough
        self.assertIn("3 years", self.book.get_version("r1", later_verdict.rule_version).text)

    def test_verdict_keeps_its_original_tier_after_rule_is_reclassified(self):
        early_verdict = self.book.check_candidate({"backtest_years": 1}, now=T1)[0]
        self.assertEqual(early_verdict.tier, "hard")
        self.assertEqual(early_verdict.verdict, "fail")

        # rule is reclassified from hard to soft mid-history
        self.book.classify_rule("r1", "soft", now=T2)

        # the OLD verdict still says hard/fail -- reclassifying doesn't rewrite it
        self.assertEqual(early_verdict.tier, "hard")
        self.assertEqual(early_verdict.verdict, "fail")
        self.assertEqual(self.book.get_version("r1", early_verdict.rule_version).tier, "hard")

        # a fresh check now reflects the CURRENT (soft) classification
        later_verdict = self.book.check_candidate({"backtest_years": 1}, now=T2)[0]
        self.assertEqual(later_verdict.tier, "soft")
        self.assertEqual(later_verdict.verdict, "warn")  # soft violation warns, doesn't fail

    def test_full_history_is_still_walkable_after_multiple_changes(self):
        self.book.ingest_parsed_rules(
            [_rule(text="Never submit without 3 years of backtest history.")], now=T2
        )
        self.book.classify_rule("r1", "soft", now=T3)

        history = self.book.history("r1")
        self.assertEqual([v.version for v in history], [1, 2, 3, 4])
        self.assertIsNone(history[0].tier)                 # v1: ingested, unclassified
        self.assertEqual(history[1].tier, "hard")           # v2: classified hard
        self.assertIn("3 years", history[2].text)            # v3: text edited
        self.assertEqual(history[3].tier, "soft")             # v4: reclassified soft


class TestRealPipelineIntegrationWith15(unittest.TestCase):
    """1.6 wired to the real 1.5 -- not a mocked shape."""

    def test_ingest_result_from_real_rule_book_ingester_feeds_directly_into_rule_book(self):
        ingester = RuleBookIngester()
        sample_doc = (
            "# Constitution\n\n"
            "## Guardrails\n\n"
            "- Never submit without 2 years of backtest history.\n"
            "- Always attach a written hypothesis before simulation.\n"
            "- Reject any expression duplicating an existing kept alpha.\n"
        )
        result = ingester.ingest_text("constitution.md", sample_doc, fmt="markdown")
        self.assertGreaterEqual(len(result.rules), 3)

        book = RuleBook()
        created = book.ingest_parsed_rules(result.rules)
        self.assertEqual(len(created), len(result.rules))

        backtest_rule = next(v for v in created if "backtest" in v.text)
        book.classify_rule(backtest_rule.rule_id, "hard")
        book.attach_checker(backtest_rule.rule_id, lambda c: c.get("backtest_years", 0) >= 2)

        verdicts = book.check_candidate({"backtest_years": 1})
        matching = [v for v in verdicts if v.rule_id == backtest_rule.rule_id]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].verdict, "fail")
        self.assertEqual(matching[0].rule_version, 2)  # v1 ingested, v2 classified


if __name__ == "__main__":
    unittest.main(verbosity=2)
