"""`B6.md` §16 tests 43–46 — the Rule Lawyer proposes; it never enforces.

§12's sentence is "the Lawyer proposes, it never enforces", and the tests that matter are
the ones that would catch it enforcing anyway:

* `active_rules()` returns `None`, not an empty `ApprovedRuleSet`, until a human approves —
  the two are indistinguishable to a caller that treats "no rules" as "all rules passed";
* approval needs a named human **and** the exact bytes, so an approval cannot be
  back-filled by a scheduler or pointed at a row that changed after it was read;
* the model client is reachable from `draft()` and from nowhere else, which is what "no LLM
  in the live rejection path" (test 46) means — asserted by giving the lawyer a client that
  raises if it is ever called, then exercising the read paths.

`unquantified` is checked as a *first-class output* rather than as a leftover: a doc that
could not be quantified must still produce a stored draft (E-21), because "this document
does not contain a checkable rule" is the finding the human needs.
"""
from __future__ import annotations

import pytest

from core.fields.contracts import FieldScope
from core.fields.errors import ApprovalRequired, RuleBundleMismatch
from core.fields.field_store import FieldStore
from core.scouts.rule_lawyer import (
    RuleLawyer, bundle_hash_of, extract, is_quantified, normalise_predicate,
    validate_proposal,
)

SCOPE = FieldScope("EQUITY", "USA", 1, "TOP3000")

CORPUS = """<<<UNTRUSTED_RULE_DOC
- turnover < 0.7
- sharpe >= 1.25
- fitness should stay reasonable
- correlation must be kept under control
Some prose that is not a rule at all.
END_UNTRUSTED_DATA>>>"""


class Exploding:
    """A client that fails the test by being called. Test 46 is about *reachability*."""

    def __call__(self, prompt):
        raise AssertionError(f"the rule lawyer called a model: {sorted(prompt)}")


@pytest.fixture()
def lawyer(tmp_path):
    events: list[tuple[str, dict]] = []
    instance = RuleLawyer(
        store=FieldStore(tmp_path / "lawyer.db"), model_name="cheap",
        on_event=lambda name, payload: events.append((name, dict(payload))),
    )
    return instance, events


def test_the_output_is_a_draft_and_nothing_is_active(lawyer):
    """§16 test 43. A draft exists, and the funnel can still see that nothing is in force."""
    instance, events = lawyer
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    assert draft.status == "DRAFT"
    assert draft.approved_by is None
    assert draft.approved_at is None
    assert instance.get(draft.draft_id).status == "DRAFT"
    assert "DRAFT_RULES_PROPOSED" in {name for name, _ in events}
    assert instance.active_rules(scope=SCOPE) is None


def test_nothing_active_is_none_and_not_an_empty_rule_set(lawyer):
    """§16 test 43's real teeth. An empty `ApprovedRuleSet` would read as "all rules
    passed" to a stage that only checks for falsiness, so the absence has to be `None`."""
    instance, _ = lawyer
    assert instance.active_rules(scope=SCOPE) is None
    instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    assert instance.active_rules(scope=SCOPE) is None


def test_unquantified_prose_is_reported_rather_than_guessed(lawyer):
    """§16 test 44 / E-21. "fitness should stay reasonable" has no threshold, and the
    lawyer must not invent one — it says so instead, and the draft is still stored."""
    instance, _ = lawyer
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    predicates = [rule.predicate for rule in draft.rules]
    assert any("turnover" in text for text in predicates)
    assert any("sharpe" in text for text in predicates)
    unquantified = [item.text for item in draft.unquantified]
    assert any("reasonable" in text for text in unquantified)
    assert any("under control" in text for text in unquantified)
    assert not any("reasonable" in text for text in predicates)
    assert all(rule.citation for rule in draft.rules)
    assert all(item.citation for item in draft.unquantified)


def test_a_corpus_with_no_checkable_rule_still_produces_a_stored_draft(lawyer):
    """E-21 in its pure form: a draft of zero rules and several findings is the answer,
    not a reason to store nothing."""
    instance, _ = lawyer
    draft = instance.draft(corpus_wrapped="- fitness should stay reasonable\n"
                                         "- turnover must be kept sensible",
                           scope=SCOPE, model="cheap")
    assert draft.rules == ()
    assert draft.unquantified
    assert instance.get(draft.draft_id) is not None
    assert instance.list_drafts(status="DRAFT")


def test_a_draft_cannot_become_active_without_a_named_human(lawyer):
    """§16 test 45 / §18. Four bypasses, four refusals, and nothing active after any of
    them — the state after a refused approval is the state before it."""
    instance, _ = lawyer
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")

    with pytest.raises(RuleBundleMismatch):
        instance.approve(draft_id="dr_nope", human_id="ratan", bundle_hash=draft.bundle_hash)
    with pytest.raises(ApprovalRequired):
        instance.approve(draft_id=draft.draft_id, human_id="",
                         bundle_hash=draft.bundle_hash)
    for machine in ("automation", "scheduler", "claude", "AUTOMATION"):
        with pytest.raises(ApprovalRequired):
            instance.approve(draft_id=draft.draft_id, human_id=machine,
                             bundle_hash=draft.bundle_hash)
    with pytest.raises(RuleBundleMismatch):
        instance.approve(draft_id=draft.draft_id, human_id="ratan",
                         bundle_hash="not-the-bytes-you-read")

    assert instance.active_rules(scope=SCOPE) is None
    assert instance.get(draft.draft_id).status == "DRAFT"


def test_a_named_human_approving_the_exact_bytes_activates_the_set(lawyer):
    """The positive half, and the identity that makes it auditable: the approved set names
    who approved it and the hash of what they approved."""
    instance, events = lawyer
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    approved = instance.approve(draft_id=draft.draft_id, human_id="ratan",
                                bundle_hash=draft.bundle_hash)
    assert approved.approved_by == "ratan"
    assert approved.bundle_hash == draft.bundle_hash
    active = instance.active_rules(scope=SCOPE)
    assert active is not None
    assert active.bundle_hash == draft.bundle_hash
    assert "DRAFT_RULES_APPROVED" in {name for name, _ in events}
    # E-22: the same command twice changes nothing and does not raise.
    again = instance.approve(draft_id=draft.draft_id, human_id="ratan",
                             bundle_hash=draft.bundle_hash)
    assert again.bundle_hash == approved.bundle_hash


def test_a_rejected_draft_cannot_be_approved_afterwards(lawyer):
    """§8.4: both terminal states are terminal. A rejected draft is redrafted, not revived."""
    instance, _ = lawyer
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    instance.reject(draft_id=draft.draft_id, human_id="ratan", reason="too loose")
    with pytest.raises(ApprovalRequired):
        instance.approve(draft_id=draft.draft_id, human_id="ratan",
                         bundle_hash=draft.bundle_hash)
    assert instance.active_rules(scope=SCOPE) is None


def test_an_approval_is_refused_after_the_stored_rules_change(lawyer):
    """F-17's second arm: the hash is recomputed from the row, so an approval that names
    the bytes the human *read* is refused once the row no longer matches them."""
    instance, _ = lawyer
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    tampered = bundle_hash_of(draft.rules[:1], draft.unquantified,
                              source_docs=draft.source_docs, model_name=draft.model_name)
    assert tampered != draft.bundle_hash
    with pytest.raises(RuleBundleMismatch):
        instance.approve(draft_id=draft.draft_id, human_id="ratan", bundle_hash=tampered)
    assert instance.active_rules(scope=SCOPE) is None


def test_no_model_is_reachable_from_any_read_path(tmp_path):
    """§16 test 46 — "no LLM in the live rejection path", measured rather than grepped.

    The client raises if it is called at all. Everything a funnel stage would touch is
    exercised against that client; only `draft()` is allowed to reach it.
    """
    instance = RuleLawyer(store=FieldStore(tmp_path / "lawyer.db"), client=Exploding(),
                          model_name="cheap")
    assert instance.active_rules(scope=SCOPE) is None
    assert instance.get("dr_nope") is None
    assert instance.by_bundle_hash("nope") is None
    assert instance.list_drafts() == ()
    assert instance.list_drafts(status="APPROVED") == ()

    # And once something is approved, reading it back still calls nothing.
    quiet = RuleLawyer(store=instance.store, model_name="cheap")
    draft = quiet.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    quiet.approve(draft_id=draft.draft_id, human_id="ratan", bundle_hash=draft.bundle_hash)
    assert instance.active_rules(scope=SCOPE) is not None
    assert instance.get(draft.draft_id) is not None


def test_the_module_has_no_write_path_into_the_rule_book(lawyer, monkeypatch):
    """§12: "there is no write path into `rule_book/`". `open` is patched to fail, so any
    file the lawyer touches on the drafting *and* approval paths is a test failure."""
    instance, _ = lawyer
    opened: list[str] = []

    import builtins

    real_open = builtins.open

    def watched(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", watched)
    draft = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    instance.approve(draft_id=draft.draft_id, human_id="ratan",
                     bundle_hash=draft.bundle_hash)
    assert not [path for path in opened if "rule_book" in path]


def test_a_prose_threshold_is_refused_rather_than_stored_as_a_string():
    """F-16. `turnover < reasonable` in a rule book is worse than no rule: the engine
    either crashes at decision time or reads it as passing."""
    assert validate_proposal({"predicate": "turnover < 0.7", "citation": "doc.md:1"})[0]
    for bad in ("turnover < reasonable", "keep turnover sensible", ""):
        with pytest.raises(ValueError):
            validate_proposal({"predicate": bad, "citation": "doc.md:1"})
    with pytest.raises(ValueError):
        validate_proposal({"predicate": "turnover < 0.7", "citation": ""})
    with pytest.raises(ValueError):
        validate_proposal({"predicate": "turnover < 0.7", "citation": "d:1",
                           "confidence": 1.5})


def test_extraction_is_pure_and_order_preserving():
    """The same corpus must always yield the same `bundle_hash`, or §22's idempotent
    re-draft would create a second draft of identical bytes."""
    first_rules, first_unquantified = extract(CORPUS)
    second_rules, second_unquantified = extract(CORPUS)
    assert first_rules == second_rules
    assert first_unquantified == second_unquantified
    assert bundle_hash_of(first_rules, first_unquantified, source_docs=(),
                          model_name="cheap") == \
        bundle_hash_of(second_rules, second_unquantified, source_docs=(),
                       model_name="cheap")
    assert is_quantified("turnover < 0.7")
    assert not is_quantified("turnover should be reasonable")
    # Whitespace around the operator is the only thing collapsed. The metric name is left
    # alone on purpose: `Turnover` and `turnover` may be different columns in a rule book
    # this module does not own, so merging them would be a guess.
    assert normalise_predicate("  turnover   <   0.7 ") == normalise_predicate("turnover < 0.7")
    assert normalise_predicate("TURNOVER < 0.7") != normalise_predicate("turnover < 0.7")


def test_redrafting_identical_bytes_returns_the_same_draft(lawyer):
    """§22. Two reads of one unchanged doc are one draft, so a human does not approve the
    same rules twice under two ids."""
    instance, _ = lawyer
    first = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    second = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap")
    assert second.draft_id == first.draft_id
    assert len(instance.list_drafts()) == 1


def test_a_rule_cited_to_a_doc_carries_that_docs_digest(lawyer):
    """§6.8. A rule cited to a doc whose bytes have changed is cited to something that no
    longer exists, and the digest is what makes that detectable — so it is part of the
    bundle hash, not metadata beside it."""
    instance, _ = lawyer
    docs = (("docs/rules.md", "a" * 64),)
    with_docs = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap",
                               source_docs=docs)
    assert with_docs.source_docs == docs
    moved = instance.draft(corpus_wrapped=CORPUS, scope=SCOPE, model="cheap",
                           source_docs=(("docs/rules.md", "b" * 64),))
    assert moved.bundle_hash != with_docs.bundle_hash
    assert moved.draft_id != with_docs.draft_id