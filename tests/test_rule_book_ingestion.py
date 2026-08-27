"""
tests/test_rule_book_ingestion.py

Acceptance tests for module 1.5 -- Rule Book / Constitution Engine:
Ingestion & Parsing.

The module spec's own acceptance gate: ingest one sample doc per
format with 5+ rules; confirm all captured with correct source
attribution. That's covered per-format below (test_markdown_*,
test_txt_*, test_pdf_*); the rest of the file exercises "re-parsed on
change" and the format-agnostic surface (all_rules/get_rules,
unsupported formats).

Run with:
    cd generation_two
    python3 -m unittest tests.test_rule_book_ingestion -v
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from rule_book.ingestion import RuleBookIngester, RuleSetNotApproved, UnsupportedFormatError

SAMPLE_MARKDOWN = """\
# Sample Constitution

## Global Guardrails

- Touch only the files/directories named in that module's brief.
- Never rename, remove, or change the signature of a public function.
- Never redesign anything in Shared Contracts above.
- Build against the documented interface, not against "is it really
  done yet".

## Data Handling

1. Never hard-delete a Trial Record.
2. Always log a loser the same way a winner is logged.
"""

SAMPLE_TXT = """\
Never submit an alpha with fewer than 2 years of backtest history.
Always attach a written hypothesis before requesting a simulation.
Reject any expression that duplicates an existing kept alpha.
Flag any trial with turnover above 3.0 for manual review.
Region and universe must both be set before a trial can be submitted.
"""

PDF_RULES = [
    "Every trial must be logged, winner or loser alike.",
    "No expression may reference a delisted instrument.",
    "Critic verdicts must include written reasoning, not just pass/fail.",
    "Defender PBO threshold is fixed by policy, not by the caller.",
    "Archived trials remain queryable; they are never deleted.",
]


def _write_sample_pdf(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=letter)
    width, height = letter
    y = height - 100
    for rule_text in PDF_RULES:
        c.drawString(72, y, rule_text)
        y -= 20
    c.save()


class TestRuleBookIngestionMarkdown(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sample_rules.md"
        self.path.write_text(SAMPLE_MARKDOWN, encoding="utf-8")
        self.ingester = RuleBookIngester()

    def tearDown(self):
        self.tmp.cleanup()

    def test_captures_five_plus_rules_with_source_attribution(self):
        result = self.ingester.ingest_file(self.path)
        self.assertTrue(result.changed)
        self.assertGreaterEqual(len(result.rules), 5)
        for rule in result.rules:
            self.assertEqual(rule.source_doc, "sample_rules.md")
            self.assertTrue(rule.text)
            self.assertTrue(rule.location)
            self.assertTrue(rule.ingested_at)

    def test_wrapped_bullet_is_rejoined_into_one_rule(self):
        result = self.ingester.ingest_file(self.path)
        wrapped = [r for r in result.rules if "documented interface" in r.text]
        self.assertEqual(len(wrapped), 1)
        self.assertIn('"is it really', wrapped[0].text)

    def test_heading_path_shows_up_in_location(self):
        result = self.ingester.ingest_file(self.path)
        guardrail_rules = [r for r in result.rules if "Global Guardrails" in r.location]
        data_rules = [r for r in result.rules if "Data Handling" in r.location]
        self.assertEqual(len(guardrail_rules), 4)
        self.assertEqual(len(data_rules), 2)

    def test_bare_paragraph_text_is_not_captured_as_a_rule(self):
        result = self.ingester.ingest_file(self.path)
        for rule in result.rules:
            self.assertNotIn("Sample Constitution", rule.text)


class TestRuleBookIngestionTxt(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sample_rules.txt"
        self.path.write_text(SAMPLE_TXT, encoding="utf-8")
        self.ingester = RuleBookIngester()

    def tearDown(self):
        self.tmp.cleanup()

    def test_captures_five_plus_rules_with_source_attribution(self):
        result = self.ingester.ingest_file(self.path)
        self.assertTrue(result.changed)
        self.assertGreaterEqual(len(result.rules), 5)
        for rule in result.rules:
            self.assertEqual(rule.source_doc, "sample_rules.txt")
            self.assertTrue(rule.text)
            self.assertRegex(rule.location, r"^line \d+$")

    def test_line_numbers_match_source_positions(self):
        result = self.ingester.ingest_file(self.path)
        first = next(r for r in result.rules if r.text.startswith("Never submit"))
        self.assertEqual(first.location, "line 1")


class TestRuleBookIngestionPdf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sample_rules.pdf"
        _write_sample_pdf(self.path)
        self.ingester = RuleBookIngester()

    def tearDown(self):
        self.tmp.cleanup()

    def test_captures_five_plus_rules_with_source_attribution(self):
        result = self.ingester.ingest_file(self.path)
        self.assertTrue(result.changed)
        self.assertGreaterEqual(len(result.rules), 5)
        captured_text = {r.text for r in result.rules}
        for expected in PDF_RULES:
            self.assertIn(expected, captured_text)
        for rule in result.rules:
            self.assertEqual(rule.source_doc, "sample_rules.pdf")
            self.assertRegex(rule.location, r"^page \d+, line \d+$")


class TestRuleBookIngestionChangeDetection(unittest.TestCase):
    def setUp(self):
        self.ingester = RuleBookIngester()

    def test_reingesting_identical_content_does_not_reparse(self):
        first = self.ingester.ingest_text("doc.txt", SAMPLE_TXT, fmt="txt")
        second = self.ingester.ingest_text("doc.txt", SAMPLE_TXT, fmt="txt")
        self.assertTrue(first.changed)
        self.assertFalse(second.changed)
        self.assertEqual(
            [r.rule_id for r in first.rules],
            [r.rule_id for r in second.rules],
        )

    def test_editing_one_rule_reparses_and_preserves_unrelated_rule_ids(self):
        first = self.ingester.ingest_text("doc.txt", SAMPLE_TXT, fmt="txt")
        edited = SAMPLE_TXT.replace(
            "Reject any expression that duplicates an existing kept alpha.",
            "Reject any expression that duplicates an existing kept OR submitted alpha.",
        )
        second = self.ingester.ingest_text("doc.txt", edited, fmt="txt")

        self.assertTrue(second.changed)
        # the untouched lines keep the same rule_id (location-derived identity)
        first_by_location = {r.location: r.rule_id for r in first.rules}
        second_by_location = {r.location: r.rule_id for r in second.rules}
        self.assertEqual(first_by_location["line 1"], second_by_location["line 1"])
        self.assertEqual(first_by_location["line 4"], second_by_location["line 4"])
        # the edited line has new text under the same rule_id (same location)
        edited_rule = next(r for r in second.rules if r.location == "line 3")
        self.assertIn("OR submitted", edited_rule.text)

    def test_get_rules_and_all_rules(self):
        self.ingester.ingest_text("a.txt", "rule one\nrule two\n", fmt="txt")
        self.ingester.ingest_text("b.txt", "rule three\nrule four\n", fmt="txt")

        self.assertEqual(len(self.ingester.get_rules("a.txt")), 2)
        self.assertEqual(len(self.ingester.get_rules("nonexistent.txt")), 0)
        self.assertEqual(len(self.ingester.all_rules()), 4)

    def test_unsupported_extension_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rules.docx"
            path.write_text("not really a docx", encoding="utf-8")
            with self.assertRaises(UnsupportedFormatError):
                self.ingester.ingest_file(path)

    def test_ingest_text_rejects_pdf_format(self):
        with self.assertRaises(UnsupportedFormatError):
            self.ingester.ingest_text("doc.pdf", "binary content isn't real here", fmt="pdf")


class IngestB6RuleSetTests(unittest.TestCase):
    """The B6 seam: an approved rule set may be ingested, a draft may not.

    B6's rule lawyer parses the same documents this module parses and quantifies what it
    can (B6.md 9.7). Accepting its output saves a second parse; the only danger is that a
    draft is one attribute away from looking approved, so every refusal below is a
    separate way that could happen.
    """

    def setUp(self):
        self.ingester = RuleBookIngester()

    @staticmethod
    def rule_set(**overrides):
        fields = {
            "draft_id": "draft-1",
            "status": "APPROVED",
            "approved_by": "ratan",
            "approved_at": "2026-08-26T00:00:00+00:00",
            "bundle_hash": "b" * 64,
            "rules": (
                SimpleNamespace(predicate="turnover < 0.7", citation="labs.md:12",
                                confidence=0.9),
                SimpleNamespace(predicate="coverage >= 0.5", citation="labs.md:12",
                                confidence=0.8),
            ),
        }
        fields.update(overrides)
        return SimpleNamespace(**fields)

    def test_approved_set_becomes_parsed_rules(self):
        result = self.ingester.ingest_rule_set(self.rule_set())
        self.assertTrue(result.changed)
        self.assertEqual([rule.text for rule in result.rules],
                         ["turnover < 0.7", "coverage >= 0.5"])
        self.assertEqual(result.source_doc, "rule-lawyer::" + "b" * 12)
        # Two rules citing the same line still get distinct ids.
        self.assertEqual(len({rule.rule_id for rule in result.rules}), 2)
        self.assertIn("labs.md:12", result.rules[0].location)
        self.assertEqual(len(self.ingester.get_rules(result.source_doc)), 2)

    def test_reingesting_the_same_bundle_changes_nothing(self):
        first = self.ingester.ingest_rule_set(self.rule_set())
        second = self.ingester.ingest_rule_set(self.rule_set())
        self.assertTrue(first.changed)
        self.assertFalse(second.changed)
        self.assertEqual(len(self.ingester.all_rules()), 2)

    def test_a_draft_is_refused(self):
        with self.assertRaises(RuleSetNotApproved):
            self.ingester.ingest_rule_set(self.rule_set(status="DRAFT"))
        with self.assertRaises(RuleSetNotApproved):
            self.ingester.ingest_rule_set(self.rule_set(status="REJECTED"))
        self.assertEqual(self.ingester.all_rules(), [])

    def test_automation_may_not_be_the_approver(self):
        for name in ("automation", "scheduler", "claude", "SYSTEM", "", "   "):
            with self.assertRaises(RuleSetNotApproved):
                self.ingester.ingest_rule_set(self.rule_set(approved_by=name))

    def test_an_approval_must_carry_a_timestamp_and_a_bundle_hash(self):
        with self.assertRaises(RuleSetNotApproved):
            self.ingester.ingest_rule_set(self.rule_set(approved_at=""))
        with self.assertRaises(RuleSetNotApproved):
            self.ingester.ingest_rule_set(self.rule_set(bundle_hash="   "))

    def test_there_is_no_approve_path_on_the_ingester(self):
        # The refusal above is only meaningful if nothing here can flip the status.
        for name in dir(self.ingester):
            self.assertNotIn("approve", name.lower())

    def test_the_real_approved_rule_set_type_is_accepted_on_its_type(self):
        # ApprovedRuleSet has no ``status`` attribute at all: it cannot be constructed
        # from a draft without going through a named human's approval.
        from core.fields.contracts import ApprovedRuleSet, DraftRule

        approved = ApprovedRuleSet(
            draft_id="draft-1", bundle_hash="c" * 64,
            rules=(DraftRule(predicate="turnover < 0.7", citation="labs.md:12",
                             confidence=0.9),),
            unquantified=(), approved_by="ratan",
            approved_at="2026-08-26T00:00:00+00:00",
        )
        self.assertFalse(hasattr(approved, "status"))
        result = self.ingester.ingest_rule_set(approved)
        self.assertEqual([rule.text for rule in result.rules], ["turnover < 0.7"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
